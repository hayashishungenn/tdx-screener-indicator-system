import json
import sqlite3
import sys
import time
from collections import Counter
import numpy as np
import pandas as pd

sys.path.insert(0, r"C:\Users\Hayas\.gemini\antigravity\brain\4677f1e7-5774-4a79-ab79-8f597b95e20b\scratch")
import batch_backtest_239 as bt

DB_PATH = r"D:\stockdata\a_share_prices.db"
MASTER_JSON = r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标\dedup_master_formulas.json"
MAIN_CSV = r"d:\BaiduSyncdisk\投资\盯盘与跟踪\tdx_sel\本轮牛市主线_光模块PCB电缆及上游半导体设备材料_主板非ST前100_20261129.csv"
NONMAIN_CSV = r"d:\BaiduSyncdisk\投资\盯盘与跟踪\tdx_sel\本轮牛市非主线_主板非ST前100_20261129.csv"
OUT_MD = r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标\winning6_mainline_scan_20261127.md"

def main():
    t0 = time.time()
    main_df = pd.read_csv(MAIN_CSV, dtype={"code": str})
    nonmain_df = pd.read_csv(NONMAIN_CSV, dtype={"code": str})
    main_codes = set(main_df["code"].str.zfill(6))
    nonmain_codes = set(nonmain_df["code"].str.zfill(6))
    dd_map = dict(zip(main_df["code"].str.zfill(6), main_df["dd_now"]))
    dd_map.update(dict(zip(nonmain_df["code"].str.zfill(6), nonmain_df["dd_now"])))

    # 加载 5028 只沪深 A 股与行业
    conn = sqlite3.connect(DB_PATH)
    stocks = pd.read_sql_query("""
        SELECT s.symbol, s.code, s.name,
               COALESCE(i.csrc_l2_name, i.tdx_name, '') AS ind
        FROM stocks s
        LEFT JOIN stock_industry i ON s.symbol = i.symbol
        WHERE s.active_status='active' AND s.market IN ('sh','sz')
          AND s.board!='BSE' AND s.name NOT LIKE '%ST%' AND s.name NOT LIKE '%退%'
    """, conn)
    vp = ('600','601','603','605','688','000','001','002','003','300','301')
    stocks = stocks[stocks['code'].str.startswith(vp)].sort_values('symbol').reset_index(drop=True)
    vs = set(stocks['symbol'])

    df = pd.read_sql_query("""
        SELECT symbol, date,
               open_qfq/100.0 open, high_qfq/100.0 high, low_qfq/100.0 low, close_qfq/100.0 close,
               volume_shares/100.0 vol, amount_yuan amount
        FROM daily_prices
        WHERE date>=20240701 AND date<=20261127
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
    inds = stocks['ind'].values
    T, S = len(dates), len(syms)
    shape = (T, S)
    di = df['date'].map({d: i for i, d in enumerate(dates)}).values
    sj = df['symbol'].map({s: j for j, s in enumerate(syms)}).values

    def mat(col):
        m = np.full(shape, np.nan, dtype=np.float64)
        m[di, sj] = df[col].values
        return m

    O, H, L, C, V, AMT = mat('open'), mat('high'), mat('low'), mat('close'), mat('vol'), mat('amount')
    del df

    R20 = np.full(shape, np.nan)
    R20[:-20] = C[20:] / C[:-20] - 1.0
    vt = np.isfinite(C) & (V > 0)
    m_hist = vt & np.isfinite(R20) & (dates >= 20240924)[:, None]
    m_26 = vt & np.isfinite(R20) & (dates >= 20260101)[:, None]

    # 主线/非主线列掩码
    col_main = np.array([c in main_codes for c in codes], dtype=bool)
    col_non = np.array([c in nonmain_codes for c in codes], dtype=bool)

    # 构造环境
    dif = bt.fn_ema(C, 12) - bt.fn_ema(C, 26); dea = bt.fn_ema(dif, 9); macd = (dif - dea) * 2
    ll9 = bt.fn_llv(L, 9); hh9 = bt.fn_hhv(H, 9)
    with np.errstate(all='ignore'):
        rsv9 = np.where((hh9 - ll9) > 1e-9, (C - ll9) / (hh9 - ll9) * 100, 50.0)
    k9 = bt.fn_sma(rsv9, 3, 1); d9 = bt.fn_sma(k9, 3, 1); j9 = 3 * k9 - 2 * d9
    bm = bt.fn_ma(C, 20); bs = bt.fn_std(C, 20)
    bc = np.cumsum(np.isfinite(C).astype(float), axis=0)
    lc = bt.fn_ref(C, 1)
    def rsi(n):
        with np.errstate(all='ignore'):
            return bt.fn_sma(np.maximum(C - lc, 0), n, 1) / np.maximum(bt.fn_sma(np.abs(C - lc), n, 1), 1e-9) * 100
    b = lambda a: np.broadcast_to(a, shape).copy()
    cap = b(np.array([cap_map.get(s, np.nan) for s in syms])[None, :])
    ic = b(np.nanmean(C, axis=1, keepdims=True)); iv = b(np.nanmean(V, axis=1, keepdims=True))
    isl = np.zeros(shape); isl[-1, :] = 1
    env = {
        "C": C, "CLOSE": C, "O": O, "OPEN": O, "H": H, "HIGH": H, "L": L, "LOW": L,
        "V": V, "VOL": V, "AMOUNT": AMT, "AMO": AMT, "CAPITAL": cap,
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
        "BBI": (bt.fn_ma(C, 3) + bt.fn_ma(C, 6) + bt.fn_ma(C, 12) + bt.fn_ma(C, 24)) / 4.0,
    }
    funcs = bt.build_func_table(shape, codes, names, bc)

    # 读取赛道 A 3 个公式源码
    master = json.load(open(MASTER_JSON, encoding="utf-8"))
    def find_code(substr):
        for r in master:
            if r["backtestable_daily"] and substr in r["title"]:
                return r["formula_code"]
        return None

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
    ]

    sig_mats = {}
    for nm, code in sig_defs:
        res, st = bt.eval_formula_and_get_signal(code, env, funcs, shape, m_26)
        if res is not None:
            sig_mats[nm] = res[1] & vt

    print(f"加载与计算完成({time.time()-t0:.1f}s), 最新交易日: {int(dates[-1])}, 近5日: {[int(d) for d in dates[-5:]]}", flush=True)

    # 1. 历史主线 Top100 vs 非主线 Top100 契合度对比 (2024-09-24 ~ 2026-11-27)
    print("\n=== 一、6 个胜出指标在【主线 Top100】vs【非主线 Top100】上的历史表现 (24.09.24~26.11.27) ===")
    print(f"{'指标':<24} | {'主线覆盖':>8} {'主线20均':>8} {'主线胜率':>7} | {'非主线覆盖':>9} {'非主线20均':>9} {'非主线胜率':>8}")
    print("-" * 92)
    hist_lines = []
    for nm, sg in sig_mats.items():
        sm = sg & m_hist & col_main[None, :]
        sn = sg & m_hist & col_non[None, :]
        cov_m = int(sm.any(axis=0).sum())
        cov_n = int(sn.any(axis=0).sum())
        rm = R20[sm]; rn = R20[sn]
        mm = float(np.nanmean(rm) * 100) if len(rm) else 0.0
        wm = float(np.nanmean(rm > 0) * 100) if len(rm) else 0.0
        mn = float(np.nanmean(rn) * 100) if len(rn) else 0.0
        wn = float(np.nanmean(rn > 0) * 100) if len(rn) else 0.0
        print(f"{nm:<24} | {cov_m:3d}/100  {mm:+7.2f}%  {wm:5.1f}% | {cov_n:3d}/100   {mn:+8.2f}%   {wn:5.1f}%")
        hist_lines.append((nm, cov_m, mm, wm, cov_n, mn, wn))

    # 2. 最新交易日 (2026-11-27) 与 近 5 个交易日 (2026-11-23 ~ 11-27) 实时选股扫描
    last5_hits = {}  # j -> list of (nm, date)
    today_cnt = {}
    last5_cnt = {}
    today_ind = Counter()
    last5_ind = Counter()

    for nm, sg in sig_mats.items():
        t_idx = np.where(sg[-1])[0]
        today_cnt[nm] = len(t_idx)
        for j in t_idx:
            today_ind[inds[j] or "其他"] += 1

        sub5 = sg[-5:]
        cols5 = np.where(sub5.any(axis=0))[0]
        last5_cnt[nm] = len(cols5)
        for j in cols5:
            hit_days = [int(dates[-5 + k]) for k in range(5) if sub5[k, j]]
            last5_hits.setdefault(j, []).append((nm, hit_days[-1]))
            last5_ind[inds[j] or "其他"] += 1

    print(f"\n=== 二、最新交易日({int(dates[-1])})及近5日全市场选股数量 ===")
    for nm in sig_mats:
        print(f"  {nm:<24} | 当日({int(dates[-1])}): {today_cnt[nm]:3d} 只 | 近5日: {last5_cnt[nm]:3d} 只")

    print("\n近5日触发标的行业分布 Top 10:")
    for ind_nm, c_cnt in last5_ind.most_common(10):
        print(f"  {ind_nm:<16}: {c_cnt} 次")

    # 分类整理近 5 日命中的：主线 Top100 标的、非主线 Top100 标的、全市场多指标共振(>=2个)标的
    def fmt_stock(j):
        c_now = C[-1, j]
        r5_past = (C[-1, j] / C[-6, j] - 1.0) * 100 if np.isfinite(C[-6, j]) else 0.0
        r20_past = (C[-1, j] / C[-21, j] - 1.0) * 100 if np.isfinite(C[-21, j]) else 0.0
        pool_tag = "主线100" if col_main[j] else ("非主线100" if col_non[j] else "其他")
        sigs_str = ", ".join(f"{nm.split('_')[0]}({d%10000})" for nm, d in last5_hits[j])
        return dict(
            code=codes[j], name=names[j], ind=inds[j] or "-", pool=pool_tag,
            close=float(c_now), r5=float(r5_past), r20=float(r20_past),
            dd_now=dd_map.get(codes[j], None), n_sigs=len(last5_hits[j]), sigs=sigs_str,
            has_b=any(nm.startswith("B") for nm, _ in last5_hits[j]),
            is_today=any(d == int(dates[-1]) for _, d in last5_hits[j]),
        )

    all_recs = [fmt_stock(j) for j in last5_hits]
    main_picks = sorted([r for r in all_recs if r["pool"] == "主线100"], key=lambda x: (-x["n_sigs"], -x["is_today"], x["r20"]))
    non_picks = sorted([r for r in all_recs if r["pool"] == "非主线100"], key=lambda x: (-x["n_sigs"], -x["is_today"], x["r20"]))
    res_picks = sorted([r for r in all_recs if r["n_sigs"] >= 2], key=lambda x: (-x["n_sigs"], -int(x["has_b"]), x["r20"]))
    b_picks = sorted([r for r in all_recs if r["has_b"]], key=lambda x: (-x["n_sigs"], -x["is_today"], x["r20"]))

    print(f"\n=== 三、近5日命中【主线 Top100】标的 ({len(main_picks)} 只) ===")
    for r in main_picks[:20]:
        print(f"  {r['code']} {r['name']:<6} [{r['ind']:<8}] 收:{r['close']:6.2f} 近20日:{r['r20']:+5.1f}% 峰值回撤:{r['dd_now']}% | {r['sigs']}")

    print(f"\n=== 四、近5日命中【非主线 Top100】标的 ({len(non_picks)} 只) ===")
    for r in non_picks[:20]:
        print(f"  {r['code']} {r['name']:<6} [{r['ind']:<8}] 收:{r['close']:6.2f} 近20日:{r['r20']:+5.1f}% 峰值回撤:{r['dd_now']}% | {r['sigs']}")

    print(f"\n=== 五、近5日全市场【多指标共振 >=2个】标的 (共 {len(res_picks)} 只，前20只) ===")
    for r in res_picks[:20]:
        print(f"  {r['code']} {r['name']:<6} [{r['pool']:<5}|{r['ind']:<8}] 收:{r['close']:6.2f} 近20日:{r['r20']:+5.1f}% | {r['sigs']}")

    print(f"\n=== 六、近5日全市场命中【赛道B 高胜率超跌池】标的 (共 {len(b_picks)} 只，前15只) ===")
    for r in b_picks[:15]:
        print(f"  {r['code']} {r['name']:<6} [{r['pool']:<5}|{r['ind']:<8}] 收:{r['close']:6.2f} 近20日:{r['r20']:+5.1f}% | {r['sigs']}")

    # 写出完整 Markdown 报告
    md = [
        f"# 6 个胜出指标：主线/非主线契合度回测与最新扫描（截至 {int(dates[-1])}）",
        "",
        f"> 数据源：`D:\\stockdata\\a_share_prices.db`（5028 只沪深 A 股前复权日线）+ 主线/非主线 Top100 名单（2026-11-29）",
        "",
        "## 一、历史主线 Top100 vs 非主线 Top100 契合度（2024-09-24 ～ 2026-11-27）",
        "",
        "| 指标 | 主线覆盖 | 主线20日均 | 主线胜率 | 非主线覆盖 | 非主线20日均 | 非主线胜率 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for nm, cm, mm, wm, cn, mn, wn in hist_lines:
        md.append(f"| {nm} | {cm}/100 | {mm:+.2f}% | {wm:.1f}% | {cn}/100 | {mn:+.2f}% | {wn:.1f}% |")

    md += ["", f"## 二、近 5 日命中【主线 Top100】明细（共 {len(main_picks)} 只）", "",
           "| 代码 | 名称 | 行业 | 收盘价 | 近20日涨跌 | 距峰值回撤 | 触发指标(日期) |",
           "| :--- | :--- | :--- | ---: | ---: | ---: | :--- |"]
    for r in main_picks:
        md.append(f"| {r['code']} | {r['name']} | {r['ind']} | {r['close']:.2f} | {r['r20']:+.1f}% | {r['dd_now']}% | {r['sigs']} |")

    md += ["", f"## 三、近 5 日命中【非主线 Top100】明细（共 {len(non_picks)} 只）", "",
           "| 代码 | 名称 | 行业 | 收盘价 | 近20日涨跌 | 距峰值回撤 | 触发指标(日期) |",
           "| :--- | :--- | :--- | ---: | ---: | ---: | :--- |"]
    for r in non_picks:
        md.append(f"| {r['code']} | {r['name']} | {r['ind']} | {r['close']:.2f} | {r['r20']:+.1f}% | {r['dd_now']}% | {r['sigs']} |")

    md += ["", f"## 四、近 5 日全市场【多指标共振 ≥2 个】明细（共 {len(res_picks)} 只）", "",
           "| 代码 | 名称 | 池归属 | 行业 | 收盘价 | 近20日涨跌 | 触发指标(日期) |",
           "| :--- | :--- | :--- | :--- | ---: | ---: | :--- |"]
    for r in res_picks[:50]:
        md.append(f"| {r['code']} | {r['name']} | {r['pool']} | {r['ind']} | {r['close']:.2f} | {r['r20']:+.1f}% | {r['sigs']} |")

    open(OUT_MD, "w", encoding="utf-8").write("\n".join(md))

if __name__ == "__main__":
    main()
