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
OUT_MD = r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标\bear_22_24_lianban_top30.md"

def main():
    t0 = time.time()
    conn = sqlite3.connect(DB_PATH)
    stocks = pd.read_sql_query("""
        SELECT symbol, code, name, list_date FROM stocks
        WHERE active_status='active' AND market IN ('sh','sz')
          AND board!='BSE' AND name NOT LIKE '%ST%' AND name NOT LIKE '%退%'
    """, conn)
    vp = ('600','601','603','605','688','000','001','002','003','300','301')
    stocks = stocks[stocks['code'].str.startswith(vp)].reset_index(drop=True)
    vs = set(stocks['symbol'])
    info_map = {r['symbol']: (r['code'], r['name'], int(r['list_date'] or 0)) for _, r in stocks.iterrows()}

    # 1. 扫描 2022-01-01 ~ 2024-09-23 期间全市场非新股连板高度 Top 30
    df = pd.read_sql_query("""
        SELECT symbol, date, high_qfq, close_qfq, low_qfq
        FROM daily_prices
        WHERE date>=20220101 AND date<=20240923
        ORDER BY symbol, date
    """, conn)
    df = df[df['symbol'].isin(vs)]

    # 向量化识别涨停（主板>=9.7%, 20cm>=19.5%, 且收盘=最高价, 剔除上市前40天）
    records = []
    for sym, g in df.groupby('symbol', sort=False):
        code, name, ldate = info_map[sym]
        is_20cm = code.startswith(('300', '301', '688'))
        th = 1.195 if is_20cm else 1.097
        d = g['date'].values
        c = g['close_qfq'].values.astype(np.float64)
        h = g['high_qfq'].values.astype(np.float64)
        l = g['low_qfq'].values.astype(np.float64)
        if len(c) < 10:
            continue
        pc = np.empty_like(c); pc[0] = np.nan; pc[1:] = c[:-1]
        with np.errstate(divide='ignore', invalid='ignore'):
            zt = (pc > 0) & (c >= pc * th) & (np.abs(c - h) < 1e-6)
        # 剔除上市前 40 天（避免次新股一字连板）
        if ldate > 20211101:
            # 简单排除上市日后40个交易日内
            after_list = np.arange(len(d)) >= 40
            zt = zt & after_list
        # 统计最长连续涨停段
        max_run, cur_run, best_start, best_end = 0, 0, 0, 0
        run_start = 0
        for i in range(len(zt)):
            if zt[i]:
                if cur_run == 0:
                    run_start = i
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
                    best_start = run_start
                    best_end = i
            else:
                cur_run = 0
        # 剔除纯全程一字板无换手（如重组复牌一字板），要求连板期间至少有 2 天非一字板(L < H)
        if max_run >= 6:
            non_yizi = int(np.sum(l[best_start:best_end + 1] < h[best_start:best_end + 1]))
            if non_yizi >= 2:
                # 计算连板前一日到连板结束的涨幅
                base_p = pc[best_start] if pc[best_start] > 0 else c[best_start]
                gain = (c[best_end] / base_p - 1.0) * 100.0
                records.append({
                    "symbol": sym, "code": code, "name": name,
                    "boards": max_run, "start_date": int(d[best_start]), "end_date": int(d[best_end]),
                    "gain": gain, "non_yizi": non_yizi,
                })

    records.sort(key=lambda x: (-x["boards"], -x["gain"]))
    top30 = records[:30]
    print(f"筛选出 2022~2024.09 熊市连板高度 Top 30（最低 {top30[-1]['boards']} 连板，最高 {top30[0]['boards']} 连板，耗时 {time.time()-t0:.1f}s）")

    # 2. 拉取这 30 只股票的完整 2021-08-01 ~ 2024-09-23 前复权日线，跑 7 个胜出指标
    t_syms = [r["symbol"] for r in top30]
    ph = ",".join(["?"] * len(t_syms))
    df30 = pd.read_sql_query(f"""
        SELECT symbol, date,
               open_qfq/100.0 open, high_qfq/100.0 high, low_qfq/100.0 low, close_qfq/100.0 close,
               volume_shares/100.0 vol, amount_yuan amount
        FROM daily_prices
        WHERE symbol IN ({ph}) AND date>=20210801 AND date<=20240923
        ORDER BY date, symbol
    """, conn, params=t_syms)
    sc = pd.read_sql_query(f"""
        SELECT symbol, CASE WHEN float_a_shares>0 THEN float_a_shares ELSE total_shares END shares
        FROM share_capital WHERE symbol IN ({ph}) AND (symbol,date) IN (
            SELECT symbol,MAX(date) FROM share_capital WHERE symbol IN ({ph}) GROUP BY symbol)
    """, conn, params=t_syms + t_syms)
    conn.close()

    cap_map = dict(zip(sc['symbol'], sc['shares'] / 100.0))
    dates = np.sort(df30['date'].unique())
    sym_to_j = {s: j for j, s in enumerate(t_syms)}
    T, S = len(dates), len(t_syms)
    shape = (T, S)
    di = df30['date'].map({d: i for i, d in enumerate(dates)}).values
    sj = df30['symbol'].map(sym_to_j).values
    def mat(col):
        m = np.full(shape, np.nan, dtype=np.float64)
        m[di, sj] = df30[col].values
        return m
    O, H, L, C, V, AMT = mat('open'), mat('high'), mat('low'), mat('close'), mat('vol'), mat('amount')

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
    cap = b(np.array([cap_map.get(s, np.nan) for s in t_syms])[None, :])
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
    funcs = bt.build_func_table(shape, [r["code"] for r in top30], [r["name"] for r in top30], bc)

    master = json.load(open(MASTER_JSON, encoding="utf-8"))
    def find_code(substr):
        return next(r["formula_code"] for r in master if r["backtestable_daily"] and substr in r["title"])

    sig_defs = [
        ("A1_Ai机构量化突破(第20篇)", find_code("Ai机构量化突破")),
        ("A2_游资主力进场(第155篇)", find_code("游资主力进场拉升抓短线")),
        ("A3_通达信主力擒龙", next(r["formula_code"] for r in master if r["title"] == "股票技术指标之：通达信主力擒龙")),
        ("B1_启动加速(第72篇)", "Z3:=(C-MA(C,6))/MA(C,6)*100;Z4:=(C-MA(C,24))/MA(C,24)*100;Z5:=(C-MA(C,32))/MA(C,32)*100;Z6:=(Z3+Z4+Z5)/3;Z8:=IF(Z6<=-20,10,0);Z9:=HHV(Z8,10);XG:Z9>0 AND CROSS(MA(C,3),MA(C,5));"),
        ("B2_三花聚鼎(迅速出击)", "ZYG2:=MA((C-MA(C,13))/MA(C,13),3)*100;ZYG3:=MA((C-MA(C,34))/MA(C,34),3)*100;XG:CROSS(ZYG2,0) AND SUM(IF(ZYG3<-15,10,0),8)>10;"),
        ("B3_神眼★抓底部(前6行)", "BIAS13_NEG:=((CLOSE-MA(CLOSE,13))/MA(CLOSE,13))*-100;RSV13:=((CLOSE-LLV(LOW,13))/(HHV(HIGH,13)-LLV(LOW,13)))*100;K1:=SMA(RSV13,3,2);K2:=SMA(K1,3,2);D2:=SMA(K2,5,1);XG:REF(BIAS13_NEG,1)>=16 AND (REF(BIAS13_NEG,1)/BIAS13_NEG)>=1.23 AND CROSS(K2,D2);"),
        ("B4_21日慢KDJ优化版(组合E)", "VAR1:=(CLOSE-LLV(LOW,21))/(HHV(HIGH,21)-LLV(LOW,21))*100;VAR2:=SMA(VAR1,3,1);VAR3:=SMA(VAR2,3,1);VAR4:=SMA(VAR3,3,1);RAW_SIG:=FILTER(CROSS(VAR3,VAR4) AND VAR3<20,10);SIG_DEEP:=RAW_SIG AND CLOSE<HHV(CLOSE,60)*0.80;CONFIRM_5D:=REF(SIG_DEEP,5) AND LLV(LOW,5)>=REF(LOW,5) AND CLOSE>REF(CLOSE,5);XG:CONFIRM_5D AND VOL<MA(VOL,20)*0.70 AND AMOUNT>=30000000;"),
    ]

    # 对 30 只股票提取每个公式的信号矩阵（严格锁定与全市场回测一致的同名主信号）
    def eval_30(code, target_sig_name=None):
        clean = bt.re.sub(r"\{[^}]*\}", " ", code)
        stmts = [s.strip() for s in clean.split(";") if s.strip()]
        e = dict(env); cands = []
        for st_s in stmts:
            st_c = bt.STYLE_TOKENS_RE.sub("", bt.re.sub(r",?\s*RGB\s*\([^)]*\)", "", st_s, flags=bt.re.IGNORECASE)).strip().rstrip(", ")
            if not st_c: continue
            st_u = st_c.upper()
            m_d = bt.re.match(r"^(DRAWTEXT|DRAWICON)\s*\((.*)\)\s*$", st_c, bt.re.IGNORECASE | bt.re.DOTALL)
            if m_d:
                parts = bt.split_top_level_commas(m_d.group(2))
                if len(parts) >= 2 and not bt.SELL_NAME_RE.search(parts[2] if len(parts) >= 3 else ""):
                    try:
                        val = bt.TDXParser(bt.tokenize(parts[0]), e, funcs, shape).parse()
                        if isinstance(val, np.ndarray):
                            lbl = parts[2] if len(parts) >= 3 else m_d.group(1)
                            cands.append((2 if bt.BUY_NAME_RE.search(lbl) else 3, -len(cands), f"{m_d.group(1).upper()}:{lbl}", np.nan_to_num(val) != 0))
                    except Exception: pass
                continue
            if bt.re.match(r"^(STICKLINE|DRAWLINE|DRAWBAND|DRAWKLINE|DRAWNUMBER|DRAWGBK|DRAWRECTREL|DRAWSL|POLYLINE|HORILINE|VERTLINE|DRAWTEXT_FIX|NOTEXT)\b", st_u): continue
            m_a = bt.re.match(r"^([A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*)\s*:=\s*(.+)$", st_c, bt.re.DOTALL)
            m_o = bt.re.match(r"^([A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*)\s*:\s*(.+)$", st_c, bt.re.DOTALL) if not m_a else None
            vn, expr, is_o = (m_a.group(1).upper(), m_a.group(2).strip(), False) if m_a else ((m_o.group(1).upper(), m_o.group(2).strip(), True) if m_o else (None, st_c, True))
            expr = expr.rstrip(", ")
            if not expr: continue
            val = bt.TDXParser(bt.tokenize(expr), e, funcs, shape).parse()
            if vn: e[vn] = val
            if isinstance(val, np.ndarray):
                vf = val[np.isfinite(val)]
                if len(vf) and len(np.unique(vf)) <= 3 and np.all((np.unique(vf) == 0) | (np.unique(vf) == 1)):
                    nm2 = vn or "OUTPUT"
                    if not bt.SELL_NAME_RE.search(nm2):
                        cands.append((1 if (is_o and bt.BUY_NAME_RE.search(nm2)) else (2 if is_o else 4), -len(cands), nm2, np.nan_to_num(val) != 0))
        if target_sig_name:
            for _, _, nm2, b in reversed(cands):
                if target_sig_name in nm2:
                    return b
        cands.sort(key=lambda x: (x[0], x[1]))
        return cands[0][3]

    date_to_i = {int(d): i for i, d in enumerate(dates)}
    target_names = {
        "A1_Ai机构量化突破(第20篇)": "共振",
        "A2_游资主力进场(第155篇)": "主力进场",
        "A3_通达信主力擒龙": "OUTPUT",
    }
    sig_mats = {nm: eval_30(code, target_names.get(nm)) for nm, code in sig_defs}

    # 汇总每个指标对 Top 30 的捕获率
    print("\n=== 一、7 个胜出指标对 2022~2024.09 熊市连板高度 Top30 捕获统计 ===")
    print(f"{'指标':<26} | {'首板前20日潜伏':>14} | {'首/二板起爆':>12} | {'合计覆盖(前20日~二板)':>20}")
    print("-" * 82)
    sum_rows = []
    for nm, sg in sig_mats.items():
        pre_cnt, zt_cnt, tot_cnt = 0, 0, 0
        for j, r in enumerate(top30):
            si = date_to_i[r["start_date"]]
            lo = max(0, si - 20)
            has_pre = sg[lo:si, j].any()
            has_zt = sg[si:min(T, si + 2), j].any()
            if has_pre: pre_cnt += 1
            if has_zt: zt_cnt += 1
            if has_pre or has_zt: tot_cnt += 1
        print(f"{nm:<26} | {pre_cnt:>2d}/30 ({pre_cnt/30*100:4.1f}%) | {zt_cnt:>2d}/30 ({zt_cnt/30*100:4.1f}%) | {tot_cnt:>2d}/30 ({tot_cnt/30*100:4.1f}%)")
        sum_rows.append((nm, pre_cnt, zt_cnt, tot_cnt))

    # 逐只打印 Top 30 明细
    print("\n=== 二、2022~2024.09 熊市连板高度 Top 30 逐只命中明细（首板前20日 ~ 二板）===")
    md = [
        "# 2022～2024.09 熊市连板高度 Top30：7 个胜出指标反推检验",
        "",
        "> 数据源：`D:\\stockdata\\a_share_prices.db`（2022-01-01 至 2024-09-23，剔除新股上市前 40 日及全程一字重组股）",
        "",
        "## 一、各指标对熊市连板高度 Top30 捕获率汇总",
        "",
        "| 指标 | 首板前20日潜伏 | 首/二板起爆 | 合计覆盖（前20日～二板） |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for nm, p, z, t in sum_rows:
        md.append(f"| {nm} | {p}/30 ({p/30*100:.1f}%) | {z}/30 ({z/30*100:.1f}%) | **{t}/30 ({t/30*100:.1f}%)** |")

    md += [
        "",
        "## 二、Top 30 连板总龙头逐只命中明细",
        "",
        "| 排名 | 代码 | 名称 | 连板数 | 首板日 | 连板涨幅 | 命中指标(相对首板天数，负=提前潜伏) |",
        "| ---: | :--- | :--- | ---: | :--- | ---: | :--- |",
    ]
    any_hit_30 = 0
    for j, r in enumerate(top30):
        si = date_to_i[r["start_date"]]
        lo = max(0, si - 20)
        hi = min(T, si + 2)
        hits = []
        for nm, sg in sig_mats.items():
            ts = np.where(sg[lo:hi, j])[0]
            if len(ts) > 0:
                lead = int((lo + ts[-1]) - si)  # 负=首板前，0=首板当天，+1=二板
                hits.append(f"{nm.split('_')[0]}({lead:+d}d)")
        if hits:
            any_hit_30 += 1
        h_str = ", ".join(hits) if hits else "无命中"
        if j < 20:
            print(f"{j+1:2d}. {r['code']} {r['name']:<6} {r['boards']:2d}连板 首板:{r['start_date']} (+{r['gain']:5.0f}%) | {h_str}")
        md.append(f"| {j+1} | {r['code']} | {r['name']} | {r['boards']}板 | {r['start_date']} | +{r['gain']:.0f}% | {h_str} |")

    print(f"\n7 个指标合集总覆盖: {any_hit_30}/30 ({any_hit_30/30*100:.1f}%)")
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(md))

if __name__ == "__main__":
    main()
