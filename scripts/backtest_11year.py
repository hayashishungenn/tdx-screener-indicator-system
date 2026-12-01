import json
import sqlite3
import sys
import time
import numpy as np
import pandas as pd

sys.path.insert(0, r"C:\Users\Hayas\.gemini\antigravity\brain\4677f1e7-5774-4a79-ab79-8f597b95e20b\scratch")
import batch_backtest_239 as bt

DB_PATH = r"D:\stockdata\a_share_prices.db"
MASTER_JSON = r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标\dedup_master_formulas.json"
OUT_MD = r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标\winning7_11year_2016_2026.md"

PREV_BULL_LEADERS = [
    ("sh600519", "贵州茅台", "白酒"),
    ("sz000858", "五粮液", "白酒"),
    ("sz000568", "泸州老窖", "白酒"),
    ("sh600809", "山西汾酒", "白酒"),
    ("sh603259", "药明康德", "医药"),
    ("sh600436", "片仔癀", "医药"),
    ("sz300015", "爱尔眼科", "医药"),
    ("sz300750", "宁德时代", "电池"),
    ("sz002594", "比亚迪", "电池"),
    ("sz300274", "阳光电源", "电池/光伏"),
    ("sz300390", "天华新能", "锂矿"),
    ("sz002460", "赣锋锂业", "锂矿"),
    ("sz002466", "天齐锂业", "锂矿"),
]

def main():
    t0 = time.time()
    conn = sqlite3.connect(DB_PATH)
    stocks = pd.read_sql_query("""
        SELECT symbol, code, name FROM stocks
        WHERE active_status='active' AND market IN ('sh','sz')
          AND board!='BSE' AND name NOT LIKE '%ST%' AND name NOT LIKE '%退%'
    """, conn)
    vp = ('600','601','603','605','688','000','001','002','003','300','301')
    stocks = stocks[stocks['code'].str.startswith(vp)].sort_values('symbol').reset_index(drop=True)
    vs = set(stocks['symbol'])

    # 拉取 2015-08-01 至 2026-11-27（覆盖 2016~2026 完整 11 年 + 半年预热期）
    df = pd.read_sql_query("""
        SELECT symbol, date,
               open_qfq/100.0 open, high_qfq/100.0 high, low_qfq/100.0 low, close_qfq/100.0 close,
               volume_shares/100.0 vol, amount_yuan amount
        FROM daily_prices
        WHERE date>=20150801 AND date<=20261127
        ORDER BY date, symbol
    """, conn)
    sc = pd.read_sql_query("""
        SELECT symbol, CASE WHEN float_a_shares>0 THEN float_a_shares ELSE total_shares END shares
        FROM share_capital WHERE (symbol,date) IN (SELECT symbol,MAX(date) FROM share_capital GROUP BY symbol)
    """, conn)
    conn.close()

    cap_map = dict(zip(sc['symbol'], sc['shares'] / 100.0))
    df = df[df['symbol'].isin(vs)]
    dates = np.sort(df['date'].unique())
    syms = stocks['symbol'].values
    codes = stocks['code'].values
    names = stocks['name'].values
    sym_to_j = {s: j for j, s in enumerate(syms)}
    T, S = len(dates), len(syms)
    shape = (T, S)
    di = df['date'].map({d: i for i, d in enumerate(dates)}).values
    sj = df['symbol'].map(sym_to_j).values

    def mat(col):
        m = np.full(shape, np.nan, dtype=np.float32)
        m[di, sj] = df[col].values.astype(np.float32)
        return m

    O, H, L, C, V, AMT = mat('open'), mat('high'), mat('low'), mat('close'), mat('vol'), mat('amount')
    del df
    print(f"11年行情矩阵加载完成: T={T} x S={S} ({time.time()-t0:.1f}s)", flush=True)

    # 计算未来 20日、60日收益
    R20 = np.full(shape, np.nan, dtype=np.float32)
    R60 = np.full(shape, np.nan, dtype=np.float32)
    R20[:-20] = C[20:] / C[:-20] - 1.0
    R60[:-60] = C[60:] / C[:-60] - 1.0

    vt = np.isfinite(C) & np.isfinite(R20) & (V > 0)
    years = list(range(2016, 2027))
    ymasks = {y: vt & ((dates >= y * 10000 + 101) & (dates <= y * 10000 + 1231))[:, None] for y in years}
    ymasks["11年合计"] = vt & (dates >= 20160101)[:, None]
    ymasks["16-21上轮牛市"] = vt & ((dates >= 20160101) & (dates <= 20211231))[:, None]
    ymasks["22-26近五年"] = vt & (dates >= 20220101)[:, None]

    # 构造环境（bt 函数内部会自动转 float64，保持精确）
    C64 = C.astype(np.float64); O64 = O.astype(np.float64); H64 = H.astype(np.float64); L64 = L.astype(np.float64)
    V64 = V.astype(np.float64); AMT64 = AMT.astype(np.float64)
    dif = bt.fn_ema(C64, 12) - bt.fn_ema(C64, 26); dea = bt.fn_ema(dif, 9); macd = (dif - dea) * 2
    ll9 = bt.fn_llv(L64, 9); hh9 = bt.fn_hhv(H64, 9)
    with np.errstate(all='ignore'):
        rsv9 = np.where((hh9 - ll9) > 1e-9, (C64 - ll9) / (hh9 - ll9) * 100, 50.0)
    k9 = bt.fn_sma(rsv9, 3, 1); d9 = bt.fn_sma(k9, 3, 1); j9 = 3 * k9 - 2 * d9
    bm = bt.fn_ma(C64, 20); bs = bt.fn_std(C64, 20)
    bc = np.cumsum(np.isfinite(C64).astype(float), axis=0)
    lc = bt.fn_ref(C64, 1)
    def rsi(n):
        with np.errstate(all='ignore'):
            return bt.fn_sma(np.maximum(C64 - lc, 0), n, 1) / np.maximum(bt.fn_sma(np.abs(C64 - lc), n, 1), 1e-9) * 100
    b = lambda a: np.broadcast_to(a, shape).copy()
    cap = b(np.array([cap_map.get(s, np.nan) for s in syms])[None, :])
    ic = b(np.nanmean(C64, axis=1, keepdims=True)); iv = b(np.nanmean(V64, axis=1, keepdims=True))
    isl = np.zeros(shape); isl[-1, :] = 1
    env = {
        "C": C64, "CLOSE": C64, "O": O64, "OPEN": O64, "H": H64, "HIGH": H64, "L": L64, "LOW": L64,
        "V": V64, "VOL": V64, "AMOUNT": AMT64, "AMO": AMT64, "CAPITAL": cap,
        "DATE": b((dates - 19000000.0)[:, None]), "YEAR": b((dates // 10000).astype(float)[:, None]),
        "MONTH": b(((dates // 100) % 100).astype(float)[:, None]), "DAY": b((dates % 100).astype(float)[:, None]),
        "ISLASTBAR": isl, "PERIOD": 5.0, "WEEKDAY": 3.0,
        "CURRBARSCOUNT": b(np.arange(T, 0, -1, dtype=float)[:, None]), "TOTALBARSCOUNT": float(T),
        "INDEXC": ic, "INDEXO": ic, "INDEXH": ic, "INDEXL": ic, "INDEXV": iv, "INDEXA": iv * ic,
        "HYBLOCK": "", "GNBLOCK": "", "DYBLOCK": "", "FGBLOCK": "", "ZDBLOCK": "",
        "DRAWNULL": np.full(shape, np.nan),
        "MACD.DIF": dif, "MACD.DEA": dea, "MACD.MACD": macd, "MACD": macd,
        "KDJ.K": k9, "KDJ.D": d9, "KDJ.J": j9,
        "BOLL.BOLL": bm, "BOLL.UB": bm + 2 * bs, "BOLL.LB": bm - 2 * bs,
        "RSI.RSI1": rsi(6), "RSI.RSI2": rsi(12), "RSI.RSI3": rsi(24),
        "BBI": (bt.fn_ma(C64, 3) + bt.fn_ma(C64, 6) + bt.fn_ma(C64, 12) + bt.fn_ma(C64, 24)) / 4.0,
    }
    funcs = bt.build_func_table(shape, codes, names, bc)

    master = json.load(open(MASTER_JSON, encoding="utf-8"))
    def find_code(substr):
        return next(r["formula_code"] for r in master if r["backtestable_daily"] and substr in r["title"])

    sig_defs = [
        ("A1_Ai机构量化突破(第20篇)", find_code("Ai机构量化突破")),
        ("A2_游资主力进场(第155篇)", find_code("游资主力进场拉升抓短线")),
        ("A3_通达信主力擒龙", next(r["formula_code"] for r in master if r["title"] == "股票技术指标之：通达信主力擒龙")),
        ("B1_启动加速(第72篇)", """
Z3:=(C-MA(C,6))/MA(C,6)*100;Z4:=(C-MA(C,24))/MA(C,24)*100;Z5:=(C-MA(C,32))/MA(C,32)*100;
Z6:=(Z3+Z4+Z5)/3;Z8:=IF(Z6<=-20,10,0);Z9:=HHV(Z8,10);
XG:Z9>0 AND CROSS(MA(C,3),MA(C,5));
"""),
        ("B2_三花聚鼎(迅速出击)", """
ZYG2:=MA((C-MA(C,13))/MA(C,13),3)*100;
ZYG3:=MA((C-MA(C,34))/MA(C,34),3)*100;
XG:CROSS(ZYG2,0) AND SUM(IF(ZYG3<-15,10,0),8)>10;
"""),
        ("B3_神眼★抓底部(前6行)", """
BIAS13_NEG:=((CLOSE-MA(CLOSE,13))/MA(CLOSE,13))*-100;
RSV13:=((CLOSE-LLV(LOW,13))/(HHV(HIGH,13)-LLV(LOW,13)))*100;
K1:=SMA(RSV13,3,2);K2:=SMA(K1,3,2);D2:=SMA(K2,5,1);
XG:REF(BIAS13_NEG,1)>=16 AND (REF(BIAS13_NEG,1)/BIAS13_NEG)>=1.23 AND CROSS(K2,D2);
"""),
        ("B4_21日慢KDJ优化版(组合E)", """
VAR1:=(CLOSE-LLV(LOW,21))/(HHV(HIGH,21)-LLV(LOW,21))*100;
VAR2:=SMA(VAR1,3,1);VAR3:=SMA(VAR2,3,1);VAR4:=SMA(VAR3,3,1);
RAW_SIG:=FILTER(CROSS(VAR3,VAR4) AND VAR3<20,10);
SIG_DEEP:=RAW_SIG AND CLOSE<HHV(CLOSE,60)*0.80;
CONFIRM_5D:=REF(SIG_DEEP,5) AND LLV(LOW,5)>=REF(LOW,5) AND CLOSE>REF(CLOSE,5);
XG:CONFIRM_5D AND VOL<MA(VOL,20)*0.70 AND AMOUNT>=30000000;
"""),
    ]

    def stats(mk):
        n = int(mk.sum())
        if n == 0:
            return dict(n=0, m20=0.0, med=0.0, win=0.0, m60=0.0)
        r20 = R20[mk]
        r60 = R60[mk]
        return dict(
            n=n,
            m20=float(np.nanmean(r20) * 100),
            med=float(np.nanmedian(r20) * 100),
            win=float(np.nanmean(r20 > 0) * 100),
            m60=float(np.nanmean(r60) * 100) if np.isfinite(r60).any() else 0.0,
        )

    all_keys = years + ["16-21上轮牛市", "22-26近五年", "11年合计"]
    base = {k: stats(ymasks[k]) for k in all_keys}
    all_rows = {"00_基准(全市场任意日)": base}
    sig_mats = {}

    for nm, code in sig_defs:
        res, st = bt.eval_formula_and_get_signal(code, env, funcs, shape, ymasks[2026])
        if res is None:
            print(f"跳过 {nm}: {st}")
            continue
        sg = res[1] & vt
        sig_mats[nm] = sg
        all_rows[nm] = {k: stats(sg & ymasks[k]) for k in all_keys}

    # 打印 11 年总览
    print(f"\n=== 一、11年(2016~2026)全市场穿越周期总览（收盘价买入，未扣费）===")
    print(f"{'策略':<26} | {'11年n':>7} | {'11年20均':>8} | {'11年胜率':>7} | {'16-21均(胜率)':>15} | {'22-26均(胜率)':>15} | {'胜基准年':>6}")
    print("-" * 108)
    for nm, d in all_rows.items():
        s = d["11年合计"]; s1 = d["16-21上轮牛市"]; s2 = d["22-26近五年"]
        by = sum(1 for y in years if d[y]["m20"] > base[y]["m20"]) if nm != "00_基准(全市场任意日)" else 0
        by_s = f"{by}/11" if nm != "00_基准(全市场任意日)" else "-"
        print(f"{nm:<26} | {s['n']:>7d} | {s['m20']:>+7.2f}% | {s['win']:>6.1f}% | {s1['m20']:>+6.2f}%({s1['win']:4.1f}%) | {s2['m20']:>+6.2f}%({s2['win']:4.1f}%) | {by_s:>6}")

    # 打印 2016~2021 逐年明细
    print(f"\n=== 二、上一轮牛熊(2016~2021)逐年 20日均值(胜率) 明细 ===")
    print(f"{'策略':<26} | {'2016':>12} | {'2017':>12} | {'2018(熊)':>12} | {'2019':>12} | {'2020':>12} | {'2021':>12}")
    print("-" * 116)
    for nm, d in all_rows.items():
        cols = [f"{d[y]['m20']:+5.2f}%({d[y]['win']:4.0f}%)" for y in range(2016, 2022)]
        print(f"{nm:<26} | " + " | ".join(f"{c:>12}" for c in cols))

    # 三、上一轮牛市 13 只核心大牛股/成长股（2016~2021）精准捕获反推
    m_1621 = (dates >= 20160101) & (dates <= 20211231)
    leader_cols = [(sym_to_j[s], s, nm, sec) for s, nm, sec in PREV_BULL_LEADERS if s in sym_to_j]
    print(f"\n=== 三、上一轮牛市 13 只白马/医药/电池/锂矿大牛股捕获明细 (2016~2021) ===")
    # 先打印每只股 16~21 最大涨幅区间
    leader_info = {}
    for j, s, lnm, sec in leader_cols:
        idx_v = np.where(m_1621 & np.isfinite(C[:, j]))[0]
        if len(idx_v) == 0:
            continue
        best_g, bi, bj = -1.0, idx_v[0], idx_v[0]
        mv, mi = C[idx_v[0], j], idx_v[0]
        for t in idx_v:
            if C[t, j] < mv:
                mv, mi = C[t, j], t
            g = C[t, j] / mv - 1.0
            if g > best_g:
                best_g, bi, bj = g, mi, t
        leader_info[j] = (lnm, sec, int(dates[bi]), int(dates[bj]), float(best_g * 100), bi, bj, float(C[bj, j]))

    # 统计每个指标在 13 只牛股【主升前半程：收盘价 <= 峰值*0.60 且在 [bi-20, bj-20]】的捕获情况
    print(f"{'指标':<26} | {'覆盖牛股':>8} | {'主升前半程买点数':>14} | {'买后20日均':>9} | {'买后60日均':>9} | {'60日胜率':>7} | {'捕获分类(酒/药/电/锂)'}")
    print("-" * 120)
    leader_summary = []
    for nm, sg in sig_mats.items():
        hit_stocks = []
        r20_all = []
        r60_all = []
        sec_hits = {"白酒": 0, "医药": 0, "电池": 0, "锂矿": 0}
        per_stock_dates = {}
        for j, s, lnm, sec in leader_cols:
            if j not in leader_info:
                continue
            _, _, d_st, d_pk, g_max, bi, bj, pk_p = leader_info[j]
            lo_t = max(0, bi - 20)
            hi_t = max(lo_t + 1, bj - 20)
            # 在主升前半程（价格<=峰值60%）触发的买点
            sub_t = np.where(sg[lo_t:hi_t, j] & (C[lo_t:hi_t, j] <= pk_p * 0.60))[0] + lo_t
            if len(sub_t) > 0:
                hit_stocks.append(lnm)
                sk = "电池" if "电池" in sec else sec
                sec_hits[sk] += 1
                r20_all.extend(R20[sub_t, j].tolist())
                r60_all.extend(R60[sub_t, j].tolist())
                per_stock_dates[lnm] = [int(dates[t]) for t in sub_t[:3]]
        m20_l = float(np.nanmean(r20_all) * 100) if r20_all else 0.0
        m60_l = float(np.nanmean(r60_all) * 100) if r60_all else 0.0
        w60_l = float(np.nanmean(np.array(r60_all) > 0) * 100) if r60_all else 0.0
        sec_str = f"酒{sec_hits['白酒']}/4 药{sec_hits['医药']}/3 电{sec_hits['电池']}/3 锂{sec_hits['锂矿']}/3"
        print(f"{nm:<26} | {len(hit_stocks):>2d}/13    | {len(r20_all):>14d} | {m20_l:>+8.2f}% | {m60_l:>+8.2f}% | {w60_l:>6.1f}% | {sec_str}")
        leader_summary.append((nm, len(hit_stocks), len(r20_all), m20_l, m60_l, w60_l, sec_str, per_stock_dates))

    # 打印关键代表（A2、B1、B2、B3）在 13 只牛股上的具体最早买点日期
    print("\n--- 关键指标在 13 只上轮牛股上的具体低位买点示例（前3次触发日期）---")
    for nm, cnt_s, _, _, _, _, _, pmap in leader_summary:
        if any(k in nm for k in ("A1_", "A2_", "B1_", "B2_", "B3_")):
            print(f"  [{nm}] ({cnt_s}/13): " + " | ".join(f"{k}:{v[0]}" for k, v in pmap.items()))

    # 写出完整 Markdown 报告
    md = [
        "# 7 个胜出通达信公式：11 年（2016～2026）全市场穿越周期与上轮牛股反推报告",
        "",
        "> 回测日期：2026-12-01｜数据源：`D:\\stockdata\\a_share_prices.db`（5028 只沪深 A 股前复权日线，2016-01-01 至 2026-11-27，收盘价买入、未扣手续费）",
        "",
        "## 一、11 年全周期总览（2016～2026）",
        "",
        "| 策略 | 11年总信号 | 11年20日均 | 11年胜率 | 16-21均(胜率) | 22-26均(胜率) | 跑赢基准年数 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for nm, d in all_rows.items():
        s = d["11年合计"]; s1 = d["16-21上轮牛市"]; s2 = d["22-26近五年"]
        by = sum(1 for y in years if d[y]["m20"] > base[y]["m20"]) if nm != "00_基准(全市场任意日)" else 0
        by_s = f"{by}/11" if nm != "00_基准(全市场任意日)" else "-"
        md.append(f"| {nm} | {s['n']:,} | {s['m20']:+.2f}% | {s['win']:.1f}% | {s1['m20']:+.2f}% ({s1['win']:.1f}%) | {s2['m20']:+.2f}% ({s2['win']:.1f}%) | {by_s} |")

    md += [
        "",
        "## 二、2016～2021 逐年 20日均值（胜率）明细",
        "",
        "| 策略 | 2016 | 2017 | 2018(熊) | 2019 | 2020 | 2021 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for nm, d in all_rows.items():
        cols = [f"{d[y]['m20']:+.2f}% ({d[y]['win']:.0f}%)" for y in range(2016, 2022)]
        md.append(f"| {nm} | " + " | ".join(cols) + " |")

    md += [
        "",
        "## 三、上一轮牛市 13 只白马/医药/电池/锂矿大牛股捕获明细（主升前半程，价格 ≤ 峰值 60%）",
        "",
        "| 指标 | 覆盖牛股 | 主升前半程买点数 | 买后20日均 | 买后60日均 | 60日胜率 | 分类覆盖(酒/药/电/锂) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | :--- |",
    ]
    for nm, cnt_s, n_pts, m20_l, m60_l, w60_l, sec_str, _ in leader_summary:
        md.append(f"| {nm} | {cnt_s}/13 | {n_pts} | {m20_l:+.2f}% | {m60_l:+.2f}% | {w60_l:.1f}% | {sec_str} |")

    open(OUT_MD, "w", encoding="utf-8").write("\n".join(md))
    print(f"\n完成，耗时 {time.time()-t0:.1f}s，报告已保存至 {OUT_MD}")

if __name__ == "__main__":
    main()
