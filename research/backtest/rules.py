"""Historical trading-rule registry for R5 (Research Only / HOLD).

Every limit, stamp-duty and transfer-fee lookup is keyed by
``(exchange, board, date, known status)``.  Rules that are not supported by a
public, dated source are kept with ``status='unknown'``; callers must use the
bounded conservative/optimistic path and never backfill current ST names or
today's 5% limit into unrelated history.

Sources fetched on 2026-12-28 into ``research/backtest/fixtures/public_sources/`` (public
pages only; no private data was sent):
* SSE notice 2026-04-24 (effective 2026-07-06): main-board risk-warning share
  price limit changed from 5% to 10%.
* SZSE Trading Rules (2026 revision) notice 2026-04-24 (effective
  2026-07-06), rule 3.3.13: main board 10%, ChiNext 20%; risk-warning section
  4.5 no longer sets a separate 5% main-board limit.
* SZSE Trading Rules (2020 revision, published 2020-03-13) 3.3.15: ST/*ST 5%,
  others 10%; 4.4.2 ex-rights reference price formula.
* SZSE investor education 2018-10-17: ex-rights reference price formula
  (same formula; SZSE 2020/2026 rule text unchanged in 4.4.2).
* MOF/STA Announcement 2023 No.39: stamp duty halved from 2023-08-28; Stamp
  Duty Law: 1‰ on seller only -> effective 0.05%.
* CSDC transfer-fee changes: 2015-08-01 0.02‰ both sides (SH+SZ); 2022-04-29
  reduced by 50% to 0.01‰ both sides.
"""
from datetime import datetime

import numpy as np

# ---------------------------------------------------------------------------
# Price-limit rules.  `optimistic` uses the upper bound when the historical
# ST status is unknown; `conservative` uses the lower bound.
# ---------------------------------------------------------------------------
LIMIT_SEGMENTS = {
    "SH_MAIN": [
        dict(rule_id="SSE_MAIN_RISK_5PCT", start=20160101, end=20260705,
             normal=0.10, risk_warning=0.05, rule_status="known", st_status="unknown",
             source="SSE 2026-04-24 notice (上证发〔2026〕41号): main-board risk-warning limit raised 5%->10% effective 2026-07-06; prior 5% confirmed by notice and 2023 revision cited in notice"),
        dict(rule_id="SSE_MAIN_RISK_10PCT", start=20260706, end=99999999,
             normal=0.10, risk_warning=0.10, rule_status="known", st_status="collapsed",
             source="SSE Trading Rules (2026 revision) effective 2026-07-06; main-board risk-warning 10%"),
    ],
    "SZ_MAIN": [
        dict(rule_id="SZSE_MAIN_UNKNOWN_PRE2020", start=20160101, end=20200312,
             normal=0.10, risk_warning=0.05, rule_status="unknown", st_status="unknown",
             source="Pre-2020-03-13 SZSE rule text not separately fetched; generic main-board bounds [5%,10%] used"),
        dict(rule_id="SZSE_MAIN_2020_RISK_5PCT", start=20200313, end=20260705,
             normal=0.10, risk_warning=0.05, rule_status="known", st_status="unknown",
             source="SZSE Trading Rules (2020 revision) 3.3.15: ST/*ST 5%, others 10%; 2023 revision full text not separately extracted, superseded 2026-07-06"),
        dict(rule_id="SZSE_MAIN_2026_RISK_10PCT", start=20260706, end=99999999,
             normal=0.10, risk_warning=0.10, rule_status="known", st_status="collapsed",
             source="SZSE Trading Rules (2026 revision) effective 2026-07-06; notice 2026-04-24; 3.3.13 main board 10%"),
    ],
    "CHINEXT": [
        dict(rule_id="SZSE_CHINEXT_UNKNOWN_PRE2020", start=20160101, end=20200312,
             normal=0.10, risk_warning=0.05, rule_status="unknown", st_status="unknown",
             source="Pre-2020-03-13 ChiNext rule text not separately fetched; bounds [5%,10%]"),
        dict(rule_id="SZSE_CHINEXT_PRE2020_RISK_5PCT", start=20200313, end=20200823,
             normal=0.10, risk_warning=0.05, rule_status="known", st_status="unknown",
             source="SZSE Trading Rules (2020 revision) 3.3.15"),
        dict(rule_id="SZSE_CHINEXT_20PCT", start=20200824, end=99999999,
             normal=0.20, risk_warning=0.20, rule_status="known", st_status="collapsed",
             source="ChiNext registration reform 2020-08-24: 20% for all including risk-warning; CSRC Shanghai 2026 article"),
    ],
    "STAR": [
        dict(rule_id="SSE_STAR_20PCT", start=20160101, end=99999999,
             normal=0.20, risk_warning=0.20, rule_status="known", st_status="collapsed",
             source="STAR Market launched 2019-07-22 with 20% limit; risk-warning also 20%; CSRC Shanghai 2026 article"),
    ],
    "BSE": [
        dict(rule_id="BSE_30PCT", start=20160101, end=99999999,
             normal=0.30, risk_warning=0.30, rule_status="known", st_status="collapsed",
             source="BSE risk-warning and ordinary shares 30%; CSRC Shanghai 2026 article; BSE opened 2021-11-15"),
    ],
}

BOARD_TO_EXCHANGE = {"SH_MAIN": "SSE", "STAR": "SSE", "SZ_MAIN": "SZSE",
                     "CHINEXT": "SZSE", "BSE": "BSE"}

# Unknown-rule fallbacks: board -> (conservative lower bound, optimistic upper bound)
UNKNOWN_RULE_BOUNDS = {
    "SH_MAIN": (0.05, 0.10),
    "SZ_MAIN": (0.05, 0.10),
    "CHINEXT": (0.05, 0.20),
    "STAR": (0.20, 0.20),
    "BSE": (0.30, 0.30),
}


def _board_meta(board):
    if isinstance(board, dict):
        return str(board.get("board") or "")
    return str(board or "")


def _segment_for(board, day):
    day = int(day)
    for seg in LIMIT_SEGMENTS.get(board, ()):
        if int(seg["start"]) <= day <= int(seg["end"]):
            return seg
    return None


def limit_policy(board, day, mode="optimistic", known_st_dates=None):
    """Resolve the effective price-limit percentage and its rule status.

    ``known_st_dates`` is an explicit PIT set of dates on which the security is
    known to be under risk warning; it is never derived from current names.
    """
    board_name = _board_meta(board)
    exchange = BOARD_TO_EXCHANGE.get(board_name, "")
    day = int(day)
    mode = "conservative" if str(mode).lower().startswith("conserv") else "optimistic"
    known_st = bool(known_st_dates and day in {int(x) for x in known_st_dates})
    seg = _segment_for(board_name, day)
    if seg is None:
        lo, hi = UNKNOWN_RULE_BOUNDS.get(board_name, (0.05, 0.10))
        pct = lo if mode == "conservative" else hi
        return dict(board=board_name, exchange=exchange, date=day, mode=mode,
                    limit_pct=float(pct), lower_pct=float(lo), upper_pct=float(hi),
                    rule_id="UNKNOWN_SEGMENT", rule_status="unknown",
                    st_status="known_st" if known_st else "unknown",
                    source="no verified limit-rule segment", known_st_dates_applied=known_st)
    normal = float(seg["normal"])
    risk = float(seg["risk_warning"])
    lo, hi = min(normal, risk), max(normal, risk)
    if known_st:
        pct = risk
        st_status = "known_st"
        rule_status = seg["rule_status"]
    elif lo == hi:
        pct = lo
        st_status = "not_needed_collapsed"
        rule_status = seg["rule_status"]
    else:
        pct = lo if mode == "conservative" else hi
        st_status = "unknown"
        rule_status = seg["rule_status"]
    return dict(board=board_name, exchange=exchange, date=day, mode=mode,
                limit_pct=float(pct), lower_pct=float(lo), upper_pct=float(hi),
                rule_id=seg["rule_id"], rule_status=rule_status,
                st_status=st_status, source=seg["source"],
                known_st_dates_applied=known_st)


def limit_pct_array(dates, board, known_st_dates=None, mode="optimistic"):
    """Vectorised effective limit percentages for one board over ``dates``."""
    board_name = _board_meta(board)
    d = np.asarray(dates, dtype=np.int64)
    out = np.full(len(d), 0.10, dtype=np.float64)
    segs = LIMIT_SEGMENTS.get(board_name)
    mode = "conservative" if str(mode).lower().startswith("conserv") else "optimistic"
    if not segs:
        lo, hi = UNKNOWN_RULE_BOUNDS.get(board_name, (0.05, 0.10))
        out[:] = lo if mode == "conservative" else hi
    else:
        for seg in segs:
            mask = (d >= int(seg["start"])) & (d <= int(seg["end"]))
            if not mask.any():
                continue
            normal = float(seg["normal"])
            risk = float(seg["risk_warning"])
            lo, hi = min(normal, risk), max(normal, risk)
            val = lo if mode == "conservative" else hi
            if lo == hi:
                val = lo
            out[mask] = val
    if known_st_dates and board_name in ("SH_MAIN", "SZ_MAIN", "CHINEXT") and segs:
        st_set = {int(x) for x in known_st_dates}
        if st_set:
            st_mask = np.fromiter((int(x) in st_set for x in d), dtype=bool, count=len(d))
            # Use the risk-warning rate of the rule segment in force on each
            # date (5% pre-2026-07-06 main board, 10% after; ChiNext 5% before
            # 2020-08-24, 20% after), never a hard-coded 5% everywhere.
            for seg in segs:
                mask = st_mask & (d >= int(seg["start"])) & (d <= int(seg["end"]))
                if mask.any():
                    out[mask] = float(seg["risk_warning"])
    return out.astype(np.float32)


# ---------------------------------------------------------------------------
# Fee rule versions
# ---------------------------------------------------------------------------
STAMP_DUTY_VERSIONS = [
    dict(rule_id="STAMP_20230828_HALF", start=20230828, end=99999999,
         buy_rate=0.0, sell_rate=0.0005, status="verified",
         source="财政部 税务总局公告2023年第39号: 2023-08-28起证券交易印花税减半征收; 印花税法1‰、出让方单边征收"),
    dict(rule_id="STAMP_20080919_SELLER_1PERMIL", start=20080919, end=20230827,
         buy_rate=0.0, sell_rate=0.001, status="verified",
         source="2008-09-19起证券交易印花税单边征收、出让方按1‰缴纳（本窗口2016-2023-08-27沿用）"),
    dict(rule_id="STAMP_PRE20080919_UNKNOWN", start=0, end=20080918,
         buy_rate=0.001, sell_rate=0.001, status="unknown",
         source="2008-09-19前为双边征收，需历史凭证核实；缺失期按保守双边上限处理"),
]

TRANSFER_FEE_VERSIONS = [
    dict(rule_id="TRANSFER_20220429_HALF", start=20220429, end=99999999,
         rate=0.00001, status="verified",
         source="中国结算通知：2022-04-29起股票交易过户费总体下调50%，沪深A股按成交金额0.01‰双向收取"),
    dict(rule_id="TRANSFER_20150801_UNIFIED", start=20150801, end=20220428,
         rate=0.00002, status="verified",
         source="中国结算2015-08-01起沪深A股统一按成交金额0.02‰向买卖双方分别收取（新浪财经引中国结算通知；上交所/深交所答问）"),
    dict(rule_id="TRANSFER_PRE20150801_UNKNOWN", start=0, end=20150731,
         rate=0.0003, status="unknown",
         source="2015-08-01前沪市按成交面值0.3‰、深市按成交金额0.0255‰；口径不同且缺面值数据，按成交额0.03%保守上限估计"),
]


def _version_for(versions, day):
    day = int(day)
    for row in versions:
        if int(row["start"]) <= day <= int(row["end"]):
            return row
    return None


def fee_rule(day):
    """Return stamp-duty / transfer-fee rule rows for a trade date."""
    try:
        day_int = int(day)
    except (TypeError, ValueError):
        day_int = 99999999  # None -> latest verified version for slip/rate prechecks
    stamp = _version_for(STAMP_DUTY_VERSIONS, day_int)
    transfer = _version_for(TRANSFER_FEE_VERSIONS, day_int)
    status = "verified" if (stamp and stamp["status"] == "verified"
                            and transfer and transfer["status"] == "verified") else "unknown"
    return dict(
        date=day_int,
        stamp_rule_id=stamp["rule_id"] if stamp else None,
        stamp_buy_rate=float(stamp["buy_rate"]) if stamp else 0.001,
        stamp_sell_rate=float(stamp["sell_rate"]) if stamp else 0.001,
        stamp_status=stamp["status"] if stamp else "unknown",
        stamp_source=stamp["source"] if stamp else "",
        transfer_rule_id=transfer["rule_id"] if transfer else None,
        transfer_rate=float(transfer["rate"]) if transfer else 0.0003,
        transfer_status=transfer["status"] if transfer else "unknown",
        transfer_source=transfer["source"] if transfer else "",
        rule_status=status,
    )


# ---------------------------------------------------------------------------
# Ex-rights reference price rule versions (registry / disclosure only; the
# causal adjustment implementation is unchanged and shared by all modules).
# ---------------------------------------------------------------------------
EXRIGHTS_RULES = [
    dict(rule_id="SZSE_EXRIGHTS_2026", market="SZSE", start=20260706, end=99999999,
         formula="[(前收盘价-现金红利)+配股价格×股份变动比例]/(1+股份变动比例)",
         status="verified", source="SZSE Trading Rules (2026 revision) 4.4.2, effective 2026-07-06"),
    dict(rule_id="SZSE_EXRIGHTS_2020_2023", market="SZSE", start=20200313, end=20260705,
         formula="[(前收盘价-现金红利)+配股价格×股份变动比例]/(1+股份变动比例)",
         status="verified", source="SZSE Trading Rules (2020 revision) 4.4.2; investor education 2018-10-17 same formula; 2026 revision 4.4.2 unchanged"),
    dict(rule_id="SZSE_EXRIGHTS_PRE2020_UNKNOWN", market="SZSE", start=0, end=20200312,
         formula="[(前收盘价-现金红利)+配股价格×股份变动比例]/(1+股份变动比例)",
         status="unknown", source="2018-10-17 investor page shows same formula, but pre-2020 revision text not fetched; flagged unknown"),
    dict(rule_id="SSE_EXRIGHTS_2026_DISCLOSED", market="SSE", start=20260706, end=99999999,
         formula="(前收盘价-现金红利+配股价格×股份变动比例)/(1+股份变动比例) (A-share standard)",
         status="verified_disclosure_only", source="SSE Trading Rules (2026 revision) page 2026-04-24; R5 does not alter causal_adjust"),
    dict(rule_id="SSE_EXRIGHTS_PRE2026_UNKNOWN", market="SSE", start=0, end=20260705,
         formula="A-share standard (handled by causal_adjust)",
         status="unknown", source="SSE 2023 revision full text not fetched in R5; causal_adjust kept byte-identical"),
]


def exrights_rule(day, market="SZSE"):
    day = int(day)
    for row in EXRIGHTS_RULES:
        if row["market"] == market and int(row["start"]) <= day <= int(row["end"]):
            return dict(row)
    return dict(rule_id="UNKNOWN", market=market, date=day, status="unknown",
                formula=None, source="no rule segment")


def build_rule_registry():
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "Research Only / HOLD",
        "policy": ("limit_pct / stamp_duty / transfer_fee are queried by "
                   "(exchange, board, date, known status). Historical daily ST "
                   "status is unknown/unavailable (coverage 0.0), so pre-collapse "
                   "main-board/ChiNext limits are bounded: optimistic=upper, "
                   "conservative=lower; post-2026-07-06 main-board and post-"
                   "2020-08-24 ChiNext collapse to one value. Current ST names "
                   "are never used to filter historical samples."),
        "limit_segments": LIMIT_SEGMENTS,
        "unknown_rule_bounds": UNKNOWN_RULE_BOUNDS,
        "stamp_duty_versions": STAMP_DUTY_VERSIONS,
        "transfer_fee_versions": TRANSFER_FEE_VERSIONS,
        "exrights_rules": EXRIGHTS_RULES,
        "public_sources": [
            {"url": "https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml",
             "title": "上海证券交易所交易规则（2026年修订）发布通知", "date": "2026-04-24", "effective": "2026-07-06",
             "local_evidence": "research/backtest/fixtures/public_sources/raw_c_20260424_10816482.shtml.md"},
            {"url": "https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html",
             "title": "关于发布《深圳证券交易所交易规则（2026年修订）》的通知", "date": "2026-04-24", "effective": "2026-07-06",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_rule_2026_notice.md"},
            {"url": "https://docs.static.szse.cn/www/lawrules/rule/trade/current/W020260424690713155663.pdf",
             "title": "深圳证券交易所交易规则（2026年修订）全文", "date": "2026-04-24", "effective": "2026-07-06",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_trade_rules_2026.txt"},
            {"url": "https://cs.com.cn/tj/03/03/202003/P020200313662839077446.pdf",
             "title": "深圳证券交易所交易规则（2020年修订）", "date": "2020-03-13",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_trade_rules_2020.txt"},
            {"url": "https://www.szse.cn/www/investor/knowledge/t20230306_599093.html",
             "title": "深交所投教问答（2023年第2期）：主板风险警示股票涨跌幅5%（检索摘要，未单独拉取正文）",
             "date": "2023-03-06", "local_evidence": "web search snippet only; not used as primary text"},
            {"url": "https://github.com/microsoft/qlib",
             "title": "microsoft/qlib main latest commit (gh api)", "date": "2026-12-07",
             "local_evidence": "research/backtest/fixtures/public_sources/github_qlib.json"},
            {"url": "https://github.com/stefan-jansen/alphalens-reloaded/releases",
             "title": "alphalens-reloaded releases (gh api)", "date": "2026-10-26",
             "local_evidence": "research/backtest/fixtures/public_sources/github_alphalens_releases.json"},
            {"url": "https://github.com/stefan-jansen/alphalens-reloaded",
             "title": "alphalens-reloaded main latest commit (gh api)", "date": "2026-12-21",
             "local_evidence": "research/backtest/fixtures/public_sources/github_alphalens_commit.json"},
            {"url": "https://investor.szse.cn/knowledge/stock/other/t20181017_555756.html",
             "title": "如何计算除权（除息）价？", "date": "2018-10-17",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_exrights_investor.md"},
            {"url": "https://www.szse.cn/aboutus/trends/news/t20250627_614643.html",
             "title": "深交所就调整主板风险警示股票价格涨跌幅限制比例公开征求意见", "date": "2025-06-27",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_news_2025.md"},
            {"url": "https://www.szse.cn/lawrules/service/member/t20260630_621404.html",
             "title": "风险警示板交易事项指南（2026年修订）", "date": "2026-06-30", "effective": "2026-07-06",
             "local_evidence": "research/backtest/fixtures/public_sources/szse_guide_2026.md"},
            {"url": "https://www.csrc.gov.cn/shanghai/c105566/c7643909/content.shtml",
             "title": "A股交易新规7月6日起施行", "date": "2026-07",
             "local_evidence": "research/backtest/fixtures/public_sources/csrc_sh_2026.md"},
            {"url": "https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm",
             "title": "财政部 税务总局关于减半征收证券交易印花税的公告（2023年第39号）", "date": "2023-08-27", "effective": "2023-08-28",
             "local_evidence": "research/backtest/fixtures/public_sources/mof_2023_stamp.md"},
            {"url": "https://jrj.sh.gov.cn/SCDT197/20220429/f715759a877b4158812eb6df70ccb49e.html",
             "title": "中国结算：4月29日起股票交易过户费下调50%", "date": "2022-04-29",
             "local_evidence": "research/backtest/fixtures/public_sources/csdc_2022_transfer.md"},
            {"url": "https://finance.sina.com.cn/stock/y/20150709/222322641178.shtml",
             "title": "中国结算：沪深两市交易过户费统一下调至0.02‰（引中国结算通知）", "date": "2015-08-01",
             "local_evidence": "research/backtest/fixtures/public_sources/sina_2015_transfer.md"},
        ],
    }
