"""
四阶段周期监测 × 行业轮动 × 成长股财报 × V2.0 K线 × 机构研报终审 一键扫描器
用法：
    python monitor_4stage_growth.py               # 默认扫描数据库最新交易日 + Top 20 研报终审
    python monitor_4stage_growth.py 20261130      # 指定日期扫描 + Top 20 研报终审
    python monitor_4stage_growth.py --no-report   # 纯离线极速扫描（不拉取在线研报）
"""
import json
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tdx_engine as bt

REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = r"D:\stockdata\a_share_prices.db"
FORMULA_TXT = REPO_ROOT / "formulas" / "04_穿越牛熊选股套装.txt"
OUT_MD = REPO_ROOT / "reports" / "latest_4stage_growth_scan.md"

STAGE_ADVICE = {
    1: ("阶段1·熊初（杀估值破位）", "严控仓位 ≤ 2成；禁用 XG3 右侧追涨；仅极轻仓关注【成长财报+XG1】超跌反抽"),
    2: ("阶段2·熊末（深跌筑底）", "黄金左侧潜伏期（5~7成）；重拳布局【XG1/XG2 + 成长财报】，120日胜率与弹性最高"),
    3: ("阶段3·牛初（底部反转启动）", "积极加仓期（7~8成）；聚焦【XG1/XG3 + 成长财报】，优先看率先走出底部的领涨行业"),
    4: ("阶段4·牛中洗盘（主升回踩）", "全场最肥洗盘低吸期（7~9成）；全力扫货【XG1/XG2/XG3 + 成长财报 + 强势主线板块】"),
    5: ("阶段5·牛中主升（强势运行）", "持股为主、切忌追高（维持底仓）；新开仓仅限【强势主线板块 + 成长财报 + XG3低位启动】"),
}

def fetch_report_audit(code6: str, as_of_date: int) -> dict:
    """轻量拉取东财近 90 天个股研报终审信息（覆盖家数、明年一致预期EPS增速、最新研报标题）"""
    try:
        dt_end = datetime.strptime(str(as_of_date), "%Y%m%d")
    except Exception:
        dt_end = datetime.now()
    dt_begin = dt_end - timedelta(days=90)
    params = urllib.parse.urlencode({
        "industryCode": "*", "pageSize": "30", "industry": "*",
        "rating": "*", "ratingChange": "*",
        "beginTime": dt_begin.strftime("%Y-%m-%d"),
        "endTime": dt_end.strftime("%Y-%m-%d"),
        "pageNo": "1", "fields": "", "qType": "0",
        "orgCode": "", "code": code6, "rcode": "",
    })
    url = f"https://reportapi.eastmoney.com/report/list?{params}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://data.eastmoney.com/",
    })
    try:
        raw = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", errors="ignore")
        rows = (json.loads(raw).get("data") or [])
    except Exception:
        return {"n_reports": -1, "n_orgs": 0, "next_eps_g": None, "latest": "接口超时"}
    if not rows:
        return {"n_reports": 0, "n_orgs": 0, "next_eps_g": None, "latest": "近90日无研报"}
    orgs = set(r.get("orgSName") or "" for r in rows if r.get("orgSName"))
    eps_gs = []
    for r in rows:
        try:
            e0 = float(r.get("predictThisYearEps"))
            e1 = float(r.get("predictNextYearEps"))
            if e0 > 0.05 and e1 > 0:
                eps_gs.append((e1 / e0 - 1.0) * 100.0)
        except Exception:
            pass
    med_g = float(np.median(eps_gs)) if eps_gs else None
    top = rows[0]
    pub = (top.get("publishDate") or "")[:10]
    org = top.get("orgSName") or ""
    ttl = (top.get("title") or "").replace("|", " ").strip()[:32]
    return {
        "n_reports": len(rows),
        "n_orgs": len(orgs),
        "next_eps_g": med_g,
        "latest": f"{pub} {org}《{ttl}》",
    }

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    no_report = "--no-report" in sys.argv[1:]
    conn = sqlite3.connect(DB_PATH)
    max_date = int(args[0]) if args else conn.execute("SELECT MAX(date) FROM daily_prices").fetchone()[0]
    start_date = max_date - 20000  # ~2 years window for fast scan & 250-day warmup

    # 1. Diagnose 4-stage market regime on sh880003 & sh000300
    idx_df = pd.read_sql_query(f"""
        SELECT date, close_raw/100.0 close FROM index_daily
        WHERE symbol='sh880003' AND date>={start_date} AND date<={max_date}
        ORDER BY date
    """, conn)
    hs300_df = pd.read_sql_query(f"""
        SELECT date, close_raw/100.0 close FROM index_daily
        WHERE symbol='sh000300' AND date>={start_date} AND date<={max_date}
        ORDER BY date
    """, conn)

    ic = idx_df['close'].values.astype(np.float64)
    s_ic = pd.Series(ic)
    ima10 = s_ic.rolling(10).mean().iloc[-1]
    ima60 = s_ic.rolling(60).mean().iloc[-1]
    ima60_10 = s_ic.rolling(60).mean().shift(10).iloc[-1]
    ima250 = s_ic.rolling(250).mean().iloc[-1]
    ihh20 = s_ic.rolling(20).max().iloc[-1]
    ihh250 = s_ic.rolling(250).max().iloc[-1]
    cur_ic = ic[-1]

    if ima60 > ima250 * 1.05:
        st_id = 4 if (cur_ic < ima10 or cur_ic < ihh20 * 0.96) else 5
    elif cur_ic >= ima60:
        st_id = 3
    else:
        st_id = 1 if (ima60 < ima60_10 and cur_ic > ihh250 * 0.80) else 2
    st_label, st_advice = STAGE_ADVICE[st_id]

    # 2. Load active stocks + industry + latest financials (avail_date <= max_date)
    stocks = pd.read_sql_query("""
        SELECT symbol, code, name FROM stocks
        WHERE active_status='active' AND market IN ('sh','sz')
          AND board!='BSE' AND name NOT LIKE '%ST%' AND name NOT LIKE '%退%'
    """, conn)
    vp = ('600','601','603','605','688','000','001','002','003','300','301')
    stocks = stocks[stocks['code'].str.startswith(vp)].sort_values('symbol').reset_index(drop=True)
    vs = set(stocks['symbol'])

    ind_df = pd.read_sql_query("SELECT symbol, tdx_l1_name, tdx_l2_name FROM stock_industry", conn)
    ind_l1 = dict(zip(ind_df['symbol'], ind_df['tdx_l1_name']))

    fin_df = pd.read_sql_query(f"""
        SELECT symbol, report_date, avail_date, f183, f184, f191, f197, f202, f210, f223
        FROM financials
        WHERE avail_date>0 AND avail_date<={max_date} AND report_date>=20240101
        ORDER BY symbol, avail_date DESC, report_date DESC
    """, conn)
    fin_latest = fin_df.drop_duplicates(subset=['symbol'], keep='first').set_index('symbol')

    df = pd.read_sql_query(f"""
        SELECT symbol, date,
               open_qfq/100.0 open, high_qfq/100.0 high, low_qfq/100.0 low, close_qfq/100.0 close,
               volume_shares/100.0 vol, amount_yuan amount
        FROM daily_prices
        WHERE date>={max_date - 10000} AND date<={max_date}
    """, conn)
    conn.close()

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
        m = np.full(shape, np.nan, dtype=np.float64)
        m[di, sj] = df[col].values.astype(np.float64)
        return m

    O, H, L, C, V, AMT = mat('open'), mat('high'), mat('low'), mat('close'), mat('vol'), mat('amount')
    del df

    # 3. Sector 20-day rotation ranking
    with np.errstate(all="ignore"):
        ret20 = C[-1] / C[-21] - 1.0
    ind_stats = []
    stock_ind_arr = np.array([ind_l1.get(s, "") or "" for s in syms])
    for iname in sorted(set(stock_ind_arr)):
        if not iname:
            continue
        cols = np.where(stock_ind_arr == iname)[0]
        if len(cols) < 5:
            continue
        vals = ret20[cols]
        vals = vals[np.isfinite(vals)]
        if len(vals) >= 5:
            ind_stats.append((iname, float(np.mean(vals) * 100.0), len(vals)))
    ind_stats.sort(key=lambda x: x[1], reverse=True)
    top35_n = max(1, int(len(ind_stats) * 0.35))
    hot_set = set(x[0] for x in ind_stats[:top35_n])
    ind_rank_map = {x[0]: (rk + 1, x[1]) for rk, x in enumerate(ind_stats)}

    # 4. Run V2.0 formulas via AST
    text = FORMULA_TXT.read_text(encoding="utf-8")
    blocks = re.split(r"\{-{10,}[\s\S]*?-{10,}\}", text)
    formulas = [b.strip() for b in blocks[1:] if b.strip()]
    barscount_arr = np.cumsum(np.isfinite(C).astype(np.float64), axis=0)
    currbars_arr = np.broadcast_to((T - np.arange(T, dtype=np.float64))[:, None], shape).copy()
    base_env = {
        "C": C, "CLOSE": C, "O": O, "OPEN": O, "H": H, "HIGH": H, "L": L, "LOW": L,
        "V": V, "VOL": V, "AMOUNT": AMT, "AMO": AMT,
        "CURRBARSCOUNT": currbars_arr, "TOTALBARSCOUNT": np.full(shape, float(T), dtype=np.float64),
        "BARSCOUNT_C": barscount_arr,
    }
    funcs = bt.build_func_table(shape, codes, names, barscount_arr)
    mask_eval = np.isfinite(C) & (V > 0)

    sig_results = {}
    for code in formulas:
        res_sig, _ = bt.eval_formula_and_get_signal(code, base_env, funcs, shape, mask_eval)
        if res_sig:
            sig_results[res_sig[0]] = res_sig[1]

    # 5. Collect candidates in latest 3 trading days that pass Growth Filter
    picks = []
    scan_idx = [T - 1, T - 2, T - 3]
    for j, sym in enumerate(syms):
        if sym not in fin_latest.index:
            continue
        frow = fin_latest.loc[sym]
        rev_g = frow['f183']; kf_g = frow['f191']; gm = frow['f202']; debt = frow['f210']; roe = frow['f197']
        if not (pd.notna(rev_g) and pd.notna(kf_g) and pd.notna(gm) and pd.notna(debt) and pd.notna(roe)):
            continue
        mm = (int(frow['report_date']) % 10000) // 100
        mult = 4.0 if mm == 3 else (2.0 if mm == 6 else (4.0 / 3.0 if mm == 9 else 1.0))
        roe_ann = float(roe) * mult
        if not (rev_g >= 15.0 and kf_g >= 20.0 and gm >= 20.0 and debt <= 65.0 and roe_ann >= 8.0):
            continue
        hits = []
        for sname, sarr in sig_results.items():
            for d_i in scan_idx:
                if sarr[d_i, j]:
                    hits.append(f"{sname}({int(dates[d_i])})")
                    break
        if not hits:
            continue
        iname = ind_l1.get(sym, "未知")
        irk, iret = ind_rank_map.get(iname, (99, 0.0))
        picks.append({
            "code": codes[j], "name": names[j], "industry": iname,
            "ind_rank": irk, "ind_ret20": iret, "is_hot": iname in hot_set,
            "close": C[-1, j], "amt_m": AMT[-1, j] / 1e8,
            "rev_g": float(rev_g), "kf_g": float(kf_g), "gm": float(gm), "roe_ann": roe_ann,
            "report_date": int(frow['report_date']),
            "signals": " / ".join(hits),
            "priority": (0 if "XG1" in " ".join(hits) else (1 if "XG2" in " ".join(hits) else 2), 0 if iname in hot_set else 1, -kf_g),
        })

    picks.sort(key=lambda x: x["priority"])

    # 6. Lightweight report audit for Top 20 picks
    latest_d = int(dates[-1])
    if not no_report and picks:
        print(f"正在对前 {min(20, len(picks))} 只候选标的拉取东财近 90 天机构研报终审...", flush=True)
        for p in picks[:20]:
            p["report"] = fetch_report_audit(p["code"], latest_d)
            time.sleep(0.25)

    # Output summary
    print(f"=== 四阶段成长股轮动监测报告（截至 {latest_d}）===")
    print(f"当前市场阶段: {st_label}")
    print(f"  全A等权(sh880003): 收={cur_ic:.2f} | MA10={ima10:.2f} | MA60={ima60:.2f} | MA250={ima250:.2f}")
    print(f"  沪深300(sh000300): 收={hs300_df['close'].iloc[-1]:.2f}")
    print(f"操作建议: {st_advice}")
    print(f"\n近20日最强轮动行业 Top 10 (共{len(ind_stats)}个行业):")
    for rk, (inm, r20, cnt) in enumerate(ind_stats[:10], 1):
        print(f"  {rk:2d}. {inm:<8} {r20:+6.2f}% ({cnt}只)")
    print(f"\n近3日触发【V2.0 K线 + 确定性成长财报】标的共 {len(picks)} 只（按槽位优先级+强势板块排序，预览前 15 只）:")
    for p in picks[:15]:
        hot_tag = "★主线" if p["is_hot"] else "非主线"
        rp = p.get("report")
        if rp and rp["n_reports"] >= 0:
            eg_s = f"明年预期{rp['next_eps_g']:+.1f}%" if rp["next_eps_g"] is not None else "无EPS预期"
            rp_s = f" | 研报90天:{rp['n_reports']}篇({rp['n_orgs']}家) {eg_s}"
        else:
            rp_s = ""
        print(
            f"  {p['code']} {p['name']:<6} | {p['industry']:<6}(#{p['ind_rank']:2d},{hot_tag}) | "
            f"营收{p['rev_g']:+5.1f}% 扣非{p['kf_g']:+6.1f}% 毛利{p['gm']:4.1f}% ROE{p['roe_ann']:4.1f}%{rp_s} | {p['signals']}"
        )

    # Save Markdown
    md = [
        f"# 四阶段周期 × 行业轮动 × 成长股财报 × V2.0 K线 × 研报终审（{latest_d}）",
        "",
        f"- **当前市场周期**：**{st_label}**",
        f"- **全A等权（sh880003）**：收盘 `{cur_ic:.2f}`｜MA10 `{ima10:.2f}`｜MA60 `{ima60:.2f}`｜MA250 `{ima250:.2f}`",
        f"- **阶段操作指引**：{st_advice}",
        "",
        "## 一、近 20 日最强轮动行业 Top 10",
        "",
        "| 排名 | 一级行业 | 近20日等权涨幅 | 成分股数 |",
        "| ---: | :--- | ---: | ---: |",
    ]
    for rk, (inm, r20, cnt) in enumerate(ind_stats[:10], 1):
        md.append(f"| {rk} | **{inm}** | {r20:+.2f}% | {cnt} |")

    md += [
        "",
        f"## 二、近 3 日触发【V2.0 K线 + 确定性成长财报 + 研报终审】标的（共 {len(picks)} 只，展示前 20 只含研报终审）",
        "",
        "| 代码 | 名称 | 行业(排名) | 主线 | 营收同比 | 扣非同比 | 毛利 | 年化ROE | 近90日研报 | 明年EPS预期 | 最新研报摘要 | 触发 V2.0 信号 |",
        "| :--- | :--- | :--- | :---: | ---: | ---: | ---: | ---: | :---: | ---: | :--- | :--- |",
    ]
    for p in picks[:20]:
        rp = p.get("report")
        if rp and rp["n_reports"] >= 0:
            rp_cnt = f"{rp['n_reports']}篇/{rp['n_orgs']}家"
            rp_eg = f"**{rp['next_eps_g']:+.1f}%**" if rp["next_eps_g"] is not None else "—"
            rp_lat = rp["latest"]
        else:
            rp_cnt, rp_eg, rp_lat = "—", "—", "未拉取"
        md.append(
            f"| `{p['code']}` | **{p['name']}** | {p['industry']}(#{p['ind_rank']}) | {'★' if p['is_hot'] else '—'} | {p['rev_g']:+.1f}% | **{p['kf_g']:+.1f}%** | {p['gm']:.1f}% | {p['roe_ann']:.1f}% | {rp_cnt} | {rp_eg} | {rp_lat} | `{p['signals']}` |"
        )
    OUT_MD.write_text("\n".join(md), encoding="utf-8")
    print(f"\nSaved scan report -> {OUT_MD}")

if __name__ == "__main__":
    main()
