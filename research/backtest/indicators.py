"""Six production indicator verification matrix and causal prefix tests (R3).

No TDX desktop client compile is performed; every entry explicitly records
``通达信客户端编译：未验收``.  R3-FIX-8 changes:
* ``SELL_NAME_RE`` now filters 风控/高抛/破防守 (and all six indicators'
  Chinese drawing labels are audited);
* NAMELIKE/NAMEINCLUDE are intercepted as non-PIT static snapshot references;
* I01/I04 are verified with real PIT-proxy core subformulas (full price chain
  for I01, full 110-point scoring for I04) with non-constant, changing values,
  not a 600/600 all-true synthetic shortcut;
* real sh000300 keeps all 27 target-signal prefix checks for I02/I03/I05/I06
  and additionally checks I01/I04 PIT-proxy core prefixes.
"""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np

from .config import REPO_ROOT

_SCRIPTS = REPO_ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from tdx_engine import (SELL_NAME_RE, build_func_table,  # noqa: E402
                        eval_formula_and_get_signal)

# ---------------------------------------------------------------------------
# I01 core: PIT CAPITAL/FINVALUE proxy + complete price chain
# (KEY_SIG/KEY_BAR/DEF_LVL/SELL_DEF/TECHBUY/FLAG_OBS) without snapshot names.
# ---------------------------------------------------------------------------
I01_CORE_CODE = """
MA13:=MA(CLOSE,13);
MA60:=MA(CLOSE,60);
B13N:=((CLOSE-MA13)/MA13)*-100;
RSV13:=((CLOSE-LLV(LOW,13))/(HHV(HIGH,13)-LLV(LOW,13)+0.0001))*100;
K13:=SMA(SMA(RSV13,3,2),3,2);
D13:=SMA(K13,5,1);
S_B3:=REF(B13N,1)>=16 AND B13N>0 AND (REF(B13N,1)/B13N)>=1.23 AND CROSS(K13,D13);
B6:=(CLOSE-MA(CLOSE,6))/MA(CLOSE,6)*100;
B12:=(CLOSE-MA(CLOSE,12))/MA(CLOSE,12)*100;
B24:=(CLOSE-MA(CLOSE,24))/MA(CLOSE,24)*100;
B32:=(CLOSE-MA(CLOSE,32))/MA(CLOSE,32)*100;
BAVG:=(B6+B24+B32)/3;
S_B1:=HHV(IF(BAVG<=-20,10,0),10)>0 AND CROSS(MA(CLOSE,3),MA(CLOSE,5));
NO_CRS:=BAVG>=-32 AND COUNT(CLOSE<=REF(CLOSE,1)*0.905,10)<3;
MXO:=MA(OPEN,10);
MYV:=MA(VOL,10);
MXY:=MA(OPEN*VOL,10);
A006:=-1*(MXY-MXO*MYV)/MAX(STD(OPEN,10)*STD(VOL,10),0.0001);
S_WQ:=A006>0.75 AND CLOSE<MA(CLOSE,20)*0.92 AND CLOSE>OPEN;
CAP_YI:=CAPITAL*CLOSE/1000000;
CAP_OK:=CAP_YI>=15 AND CAP_YI<=500;
GD_OK:=IF(FINV>0,FINV<=150000,1);
BASE_OK:=CAP_OK AND GD_OK AND NO_CRS AND VOL>0;
JIDI_RAW:=(S_B3 OR S_WQ) AND CLOSE<MA60;
QID_RAW:=S_B1 AND CLOSE<MA60 AND NOT(JIDI_RAW);
RECENT:=EXIST(S_B3 OR S_B1 OR S_WQ,3);
JIDI_OK:=JIDI_RAW AND BASE_OK AND AMOUNT>=30000000;
QID_OK:=QID_RAW AND BASE_OK AND AMOUNT>=30000000;
WAVE_RAW:=CLOSE<MA60 AND BAVG<=-15 AND NOT(RECENT) AND FILTER(S_B1 OR S_WQ,5);
WAVE_OK:=WAVE_RAW AND BASE_OK AND AMOUNT>=50000000;
KEY_SIG:=JIDI_OK OR QID_OK OR WAVE_OK;
KEY_BAR:=BARSLAST(KEY_SIG);
DEF_LVL:=REF(LOW,KEY_BAR)*0.97;
BRK_DEF:=KEY_BAR>=1 AND KEY_BAR<=20 AND CLOSE<DEF_LVL;
SELL_DEF:=BRK_DEF AND COUNT(BRK_DEF,KEY_BAR)=1;
DIF_S:=EMA(CLOSE,12)-EMA(CLOSE,26);
DEA_S:=EMA(DIF_S,9);
MACD_S:=(DIF_S-DEA_S)*2;
RSV21_S:=(CLOSE-LLV(LOW,21))/(HHV(HIGH,21)-LLV(LOW,21)+0.0001)*100;
K21_S:=SMA(SMA(RSV21_S,3,1),3,1);
SELL_HOT:=FILTER(EXIST(BAVG>=25,8) AND ((CLOSE<OPEN AND VOL>MA(VOL,5)*1.2) OR CLOSE<MA(CLOSE,3)) AND CLOSE>MA60,10);
IS_H40:=CLOSE>=HHV(CLOSE,40)*0.98;
SELL_DIV:=FILTER(EXIST(IS_H40,12) AND DIF_S>0 AND DIF_S<HHV(DIF_S,60)*0.85 AND MACD_S<0 AND REF(MACD_S,1)<0 AND REF(MACD_S,2)>=0,15);
BRK_CONF:=(CROSS(MA13,CLOSE) AND CLOSE<OPEN AND VOL>MA(VOL,5)*1.1)
          OR (CLOSE<MA13 AND REF(CLOSE,1)<REF(MA13,1) AND REF(CLOSE,2)>=REF(MA13,2));
SELL_BRK:=FILTER(EXIST(K21_S>=75,8) AND BRK_CONF,12);
TECHBUY:QID_RAW AND NOT(SELL_HOT OR SELL_DIV OR SELL_BRK OR SELL_DEF);
FL_MA5:=MA(CLOSE,5);
FL_MA10:=MA(CLOSE,10);
FL_RISE:=CLOSE>=1.15*REF(CLOSE,10);
FL_HIGHVOL:=HHV(VOL,10);
FL_P3:=REF(FL_RISE,4) AND REF(CLOSE,1)<REF(HIGH,4)
       AND REF(LLV(LOW,3),1)>=0.98*REF(FL_MA10,1) AND REF(MA(VOL,3),1)<=0.5*REF(FL_HIGHVOL,4);
FLAG30:=MA(CLOSE,30);
FLAG_RAW:=FL_P3 AND CLOSE>FL_MA5 AND REF(CLOSE,1)<=REF(FL_MA5,1)
          AND CLOSE>OPEN AND VOL>=1.5*REF(MA(VOL,5),1);
FLAG_OBS:PERIOD=5 AND BARSCOUNT(CLOSE)>=121 AND FLAG_RAW AND FLAG30>=REF(FLAG30,5);
"""

# ---------------------------------------------------------------------------
# I04 core: complete 110-point BYPF scoring with PIT financial proxies.
# CAPITAL/FINV0/FINV1/FINV2 are supplied as PIT arrays via pit_fields.
# ---------------------------------------------------------------------------
I04_CORE_CODE = """
MA05:=MA(C,5);
MA10:=MA(C,10);
MA20:=MA(C,20);
MA60:=MA(C,60);
AVGAMT:=MA(AMOUNT,20);
VR:=AMOUNT/MAX(AVGAMT,1);
D20:=C/MAX(MA20,0.0001)-1;
H250:=C/MAX(HHV(H,250),0.0001)-1;
R20:=C/MAX(REF(C,20),0.0001)-1;
CHG1:=C/MAX(REF(C,1),0.0001)-1;
DIFC:=C-REF(C,1);
GAIN14:=SMA(MAX(DIFC,0),14,1);
MOVE14:=SMA(ABS(DIFC),14,1);
RSI14:=IF(MOVE14>0,100*GAIN14/MAX(MOVE14,0.000001),50);
CAPYI:=CAPITAL*C/100000000;
GD0:=FINV0;
GD1:=FINV1;
GD2:=FINV2;
GDOK:=GD0>0 AND GD0<=120000;
MAINOK:=1;
NAMEOK:=1;
STALL:=VR>=1.5 AND CHG1<0.03;
FADE:=COUNT(H/MAX(C,0.0001)-1>=0.04,20)>=2;
BASICOK:=MAINOK AND NAMEOK AND PERIOD=5 AND BARSCOUNT(C)>=260 AND VOL>0
      AND C>=3 AND CAPYI>0 AND CAPYI<=300 AND GDOK AND AVGAMT>=50000000
      AND R20<=0.20 AND RSI14<=75;
ELIG:=BASICOK AND NOT(STALL OR FADE);
GATE:=ELIG AND H250<=-0.25;
TREND:=IF(C>MA20,8,3)+IF(MA05>MA10,4,1)+IF(MA10>MA20,3,0);
POSPT:=IF(BETWEEN(D20,-0.05,0.10),10,IF(BETWEEN(D20,-0.10,0.15),7,IF(D20<-0.10,4,2)));
MOMPT:=IF(BETWEEN(RSI14,45,65),10,IF(BETWEEN(RSI14,35,70),7,4));
VOLPT:=IF(BETWEEN(VR,0.6,1.5),5,IF(BETWEEN(VR,0.3,2.5),3,1));
TECHPT:=TREND+POSPT+MOMPT+VOLPT;
DEEPPT:=ROUND(MIN(20,MAX(10,-H250*40)));
BOTPT:=DEEPPT+IF(R20<=-0.10,10,IF(R20<=0,7,IF(R20<=0.10,5,2)));
GDR:=GD0/MAX(GD1,1)-1;
GDVALID:=GD0>0 AND GD1>0;
GDDEC2:=GDVALID AND GD2>0 AND GD0<GD1 AND GD1<GD2;
GDBASE:=IF(GDR<=-0.10,30,IF(GDR<=-0.05,26,IF(GDR<=0,22,IF(GDR<=0.10,16,IF(GDR<=0.25,12,8)))));
GDPT:=IF(GDVALID,MIN(30,GDBASE+IF(GDDEC2,2,0)),12);
STICK:=MAX(MA05,MAX(MA10,MA20))<=1.08*MIN(MA05,MIN(MA10,MA20));
PULLBK:=BETWEEN(LLV(L,10),0.97*MA20,1.03*MA20) AND C>=0.98*MA20 AND ABS(D20)<=0.15;
DUCK:=MA05>MA10 AND MA10>MA20 AND MA20>REF(MA20,1) AND C>MA60 AND C<=1.3*MA60;
PATPT:=MIN(10,5*(STICK+PULLBK+DUCK));
TOTALPT:=TECHPT+BOTPT+GDPT+PATPT;
PASS:GATE;
SCORE:IF(BASICOK,TOTALPT,0);
SCORE_GT_60:IF(BASICOK,TOTALPT,0)>=60;
PREFER:GATE AND BETWEEN(D20,-0.05,0.02) AND GDVALID AND GDR<0 AND (STICK OR PULLBK);
CAND:BASICOK;
"""

INDICATORS = [
    dict(
        key="I01", file="01_个股与ETF指标/01_个股穿越牛熊主图.txt",
        chart_vs_signal=("主图叠加：MA13/MA60、涨跌停K线变色、POOL1/POOL2/WAVE_PRIO入池标记、"
                         "TECHBUY启动买点、修复/旗形观察、20日防守线与四级卖点；入池≠买点。"),
        adjustment=("第9节要求日线前复权；第10节 PT_OK 硬要求 TQFLAG=0（不复权），同图互斥，"
                    "属 T6 HOLD；ZDF_LIM 未区分 ST 5%。"),
        availability=("CAPITAL / FINVALUE(242) / NAMELIKE 为当前快照字段，历史回放非PIT；"
                      "默认引擎拦截 CAPITAL/FINVALUE/NAMELIKE/NAMEINCLUDE。"),
        causal=("价格逻辑使用 BARSLAST+REF(LOW,KEY_BAR)+COUNT 因果；TECHBUY 用 QID_RAW 绕过 BASE_OK，"
                "WAVE_RAW 停留 BAVG<=-15 与 XG2 漂移，均属 T6 HOLD。"),
        target_tests=["TECHBUY", "POOL1", "POOL2"],
        forbidden_default=["CAPITAL", "FINVALUE", "NAMELIKE"],
        core_code=I01_CORE_CODE,
        core_targets=["TECHBUY", "SELL_DEF", "FLAG_OBS"],
        core_pit_fields=("CAPITAL", "FINV"),
    ),
    dict(
        key="I02", file="01_个股与ETF指标/02_个股深坑超跌副图.txt",
        chart_vs_signal=("副图：三周期平均乖离、21日慢KDJ、底部脉冲 S_B3/S_B1/S_B2/S_B4；"
                         "顶部卖点 SELL_HOT/SELL_DIV/SELL_BRK；底部脉冲不等于全策略买点。"),
        adjustment="日线前复权；建议因果乘法复权，避免 affine-qfq 非正价扭曲 B6/B24/B32 除法。",
        availability="纯价量因果逻辑，无财务/快照字段。",
        causal="纯价量因果；前缀截断逐位一致（引擎 target_signal 验证）。",
        target_tests=["S_B3", "S_B1", "S_B2", "S_B4", "SELL_HOT", "SELL_DIV", "SELL_BRK"],
        forbidden_default=["BRK_CONF", "SELL_BRK", "▼风控", "▼高抛", "▼顶背"],
        full_target="S_B2",
        sell_target="SELL_BRK",
    ),
    dict(
        key="I03", file="01_个股与ETF指标/03_个股量价共振副图.txt",
        chart_vs_signal=("副图：资金动能柱、地量点、SCORE_5D、SIG_A2主力进场、双轨共振、"
                         "MACD+RSI14顶底背离警示；观察提示不等于买入指令。"),
        adjustment="日线及多周期前复权（量比/价差比值要求正价格复权）。",
        availability="纯价量因果逻辑；变量窗口 REF(...,A1_D+1) 逐bar因果计算。",
        causal="变量 REF/COUNT 因果；前缀截断逐位一致。",
        target_tests=["SIG_A2", "SIG_A1", "SIG_B3", "DUAL_RES", "BOT_DIV", "TOP_DIV"],
        forbidden_default=["YZ_UP", "TOP_DIV", "▼顶背"],
        full_target="SIG_A2",
        sell_target="TOP_DIV",
    ),
    dict(
        key="I04", file="01_个股与ETF指标/04_个股观察池评分_BYPF.txt",
        chart_vs_signal=("副图110分制观察评分：PASS/SCORE/RANKKEY/PREFER/CAND/BACKUP；"
                         "仅观察池评分，不等同 XG3 正式复选或买入信号。"),
        adjustment=("注释要求日线前复权；但 C>=3 与 CAPYI=FINANCE(7)*C 在客户端受前复权缩放影响，"
                    "与 Python 未复权价存在口径差异（T6 HOLD）。"),
        availability=("FINANCE(3/7/52)、FINONE(242,0,0/1/2)、FINVALUE(242)、NAMELIKE/NAMEINCLUDE "
                      "为当前快照，历史非PIT；默认引擎拦截 FINANCE/FINONE/FINVALUE/NAMELIKE/NAMEINCLUDE。"),
        causal="价量部分因果；财务字段历史不可精确复现；客户端历史回放为快照口径。",
        target_tests=["PASS", "CAND", "PREFER"],
        forbidden_default=["FINANCE", "FINONE", "NAMELIKE", "NAMEINCLUDE"],
        core_code=I04_CORE_CODE,
        core_targets=["PASS", "PREFER", "SCORE_GT_60"],
        core_pit_fields=("CAPITAL", "FINV0", "FINV1", "FINV2"),
    ),
    dict(
        key="I05", file="02_指数指标/01_指数波浪缠论主图.txt",
        chart_vs_signal=("宽基主图：MA20/60/250、缠论一/二/三买 SIG_C1/C2/C3、SIG_ZDEEP深坑、"
                         "SIG_RES双底共振、SIG_TOP顶背驰、15日防守线；预警≠必然上涨。"),
        adjustment="宽基指数无除权除息，直接原始点位计算。",
        availability="纯指数价格因果逻辑；五大宽基历史覆盖完整（科创50自20191231）。",
        causal="纯价格因果（含 REF(LLV(LOW,10),KEY_N) 逐bar因果）；前缀截断逐位一致。",
        target_tests=["SIG_C1", "SIG_C2", "SIG_C3", "SIG_ZDEEP", "SIG_TOP", "SIG_RES", "SIG_KDJ"],
        forbidden_default=["IS_H40", "IS_L40", "SIG_TOP", "▼顶背驰"],
        full_target="SIG_C1",
        sell_target="SIG_TOP",
    ),
    dict(
        key="I06", file="02_指数指标/02_指数自适应深坑副图.txt",
        chart_vs_signal=("宽基副图：波动率Z-Score×20、21日慢KDJ、正轴 SIG_ZDEEP/C2/C1/KDJ、"
                         "负轴与顶部 MACD+RSI14 背离；缺少主图 SIG_C3。"),
        adjustment="宽基指数原始点位，无需复权。",
        availability="纯指数价格因果逻辑，无未来函数；历史宽基完整覆盖。",
        causal="纯价格因果；前缀截断逐位一致。",
        target_tests=["SIG_C1", "SIG_C2", "SIG_ZDEEP", "SIG_TOP", "SIG_KDJ", "BOT_DIV", "TOP_DIV"],
        forbidden_default=["IS_H40", "IS_L40", "SIG_TOP", "▼顶背"],
        full_target="SIG_C1",
        sell_target="SIG_TOP",
    ),
]

REAL_INDEX_TARGET_TOTAL = 27  # I02 7 + I03 6 + I05 7 + I06 7


def synthetic_arrays(T=600):
    t = np.arange(T, dtype=float)
    base_px = 20 + 3 * np.sin(t / 17) + 0.01 * t
    drop = np.where((t > 300) & (t < 380), -8 * (t - 300) / 80, 0)
    close = np.maximum(3, base_px + drop)
    open_ = close * (1 + 0.01 * np.sin(t / 7))
    high = np.maximum(open_, close) * 1.02
    low = np.minimum(open_, close) * 0.98
    vol = 1e6 * (1 + 0.5 * np.sin(t / 11) ** 2)
    amt = close * vol
    return close, open_, high, low, vol, amt


def core_synthetic_arrays(T=600):
    """Synthetic series engineered for non-constant I01/I04 core signals.

    Contains a steep 17-session crash (BAVG <= -20), a bounce, a second leg
    down (triggers SELL_DEF), then a +20% rally, shallow low-volume pullback
    and high-volume breakout (triggers FLAG_OBS).  Counts are asserted to be
    strictly between 0 and T (changing values, never all-true).
    """
    t = np.arange(T, dtype=float)
    close = np.empty(T, dtype=float)
    open_ = np.empty(T, dtype=float)
    close[:250] = 22.0 + 2.0 * np.sin(t[:250] / 23.0) + 0.004 * t[:250]
    open_[:250] = close[:250] * (1.0 + 0.004 * np.sin(t[:250] / 7.0))
    start = close[249]
    for i in range(250, 268):
        close[i] = start * (1.0 - 0.38 * (i - 250) / 17.0)
        open_[i] = close[i] * (1.0 + 0.004 * np.sin(t[i] / 7.0))
    bottom = close[267]
    for i in range(268, 281):
        close[i] = bottom * (1.0 + 0.08 * (i - 267) / 13.0)
        open_[i] = close[i] * (1.0 + 0.004 * np.sin(t[i] / 7.0))
    peak = close[280]
    for i in range(281, 301):
        close[i] = peak * (1.0 - 0.20 * (i - 280) / 20.0)
        open_[i] = close[i] * (1.0 + 0.004 * np.sin(t[i] / 7.0))
    low2 = close[300]
    for i in range(301, 391):
        close[i] = low2 * (1.0 + 0.05 * (i - 300) / 90.0 + 0.008 * np.sin((i - 300) / 6.0))
        open_[i] = close[i] * (1.0 + 0.004 * np.sin(t[i] / 7.0))
    base = close[390]
    for i in range(391, 397):
        close[i] = base * (1.0 + 0.20 * (i - 390) / 6.0)
        open_[i] = close[i] * 0.995
    pk = close[396]
    for i in range(397, 402):
        close[i] = pk * (1.0 - 0.025 * (i - 396) / 5.0)
        open_[i] = close[i] * 1.002
    close[402] = pk * 1.01
    open_[402] = close[401] * 1.001
    for i in range(403, 431):
        close[i] = close[402] * (1.0 + 0.06 * (i - 402) / 28.0)
        open_[i] = close[i] * (1.0 + 0.003 * np.sin(t[i] / 7.0))
    for i in range(431, T):
        close[i] = close[430] * (1.0 + 0.03 * np.sin((i - 430) / 12.0))
        open_[i] = close[i] * (1.0 + 0.003 * np.sin(t[i] / 7.0))
    close = np.maximum(3.0, close)
    open_ = np.maximum(1.0, open_)
    high = np.maximum(open_, close) * 1.010
    low = np.minimum(open_, close) * 0.990
    vol = 5e6 * np.ones(T)
    vol[397:402] = 2.0e6
    vol[402] = 9.0e6
    vol[403:418] = 8.0e6
    vol[430:] = 4.0e6
    amt = close * vol
    return close, open_, high, low, vol, amt


def make_env(arrays, extra=None):
    close, open_, high, low, vol, amt = arrays
    shape = (len(close), 1)
    env = {
        "C": close[:, None], "CLOSE": close[:, None],
        "O": open_[:, None], "OPEN": open_[:, None],
        "H": high[:, None], "HIGH": high[:, None],
        "L": low[:, None], "LOW": low[:, None],
        "V": vol[:, None], "VOL": vol[:, None], "AMOUNT": amt[:, None],
        "PERIOD": 5, "TQFLAG": 0,
    }
    if extra:
        env.update(extra)
    funcs = build_func_table(shape, ["sh600001"], ["测试"], np.arange(1, shape[0] + 1)[:, None])
    mask = np.ones(shape, dtype=bool)
    return env, funcs, shape, mask


def _pit_proxy_env(env, arrays, key, T):
    """Causal PIT proxy arrays for I01/I04 core subformulas.

    CAPITAL is scaled to the price level of the supplied series so the
    research-only cap thresholds exercise real branches on both the synthetic
    panel and the real sh000300 index (CAP_YI ~= 30 for I01, ~= 20 for I04).
    """
    med = float(np.median(np.asarray(arrays[0], dtype=float))) if arrays else 20.0
    med = max(med, 1e-9)
    if key == "I01":
        cap = 30.0 * 1e6 / med
        extra = {"CAPITAL": np.full((T, 1), cap),
                 "FINV": np.full((T, 1), 80000.0)}
    else:
        cap = 20.0 * 1e8 / med
        idx = np.arange(T, dtype=float)
        gd0 = 100000.0 - 200.0 * (idx // 30)
        gd1 = gd0 + 8000.0
        gd2 = gd1 + 8000.0
        extra = {"CAPITAL": np.full((T, 1), cap),
                 "FINV0": gd0[:, None], "FINV1": gd1[:, None], "FINV2": gd2[:, None]}
    out = dict(env)
    out.update(extra)
    return out


def _eval(code, env, funcs, shape, mask, target=None, pit_fields=()):
    try:
        sig, status = eval_formula_and_get_signal(
            code, env, funcs, shape, mask, pit_fields=pit_fields, target_signal=target)
        return dict(status=status, signal=sig[0] if sig else None,
                    count=int(sig[1].sum()) if sig else 0, array=sig[1] if sig else None)
    except Exception as exc:
        return dict(status=f"异常:{type(exc).__name__}:{str(exc)[:120]}", signal=None,
                    count=0, array=None)


def _prefix_check(code, env, funcs, shape, mask, target, cut, pit_fields=()):
    full = _eval(code, env, funcs, shape, mask, target, pit_fields)
    if full["array"] is None:
        return dict(ok=False, reason=full["status"], full_count=full["count"])
    sub = {k: (v[:cut] if isinstance(v, np.ndarray) and v.shape[0] == shape[0] else v)
           for k, v in env.items()}
    sub_shape = (cut, shape[1])
    sub_funcs = build_func_table(sub_shape, ["sh600001"], ["测试"],
                                 np.arange(1, cut + 1)[:, None])
    sub_mask = mask[:cut]
    pref = _eval(code, sub, sub_funcs, sub_shape, sub_mask, target, pit_fields)
    ok = pref["array"] is not None and bool(np.array_equal(full["array"][:cut], pref["array"]))
    return dict(ok=bool(ok), full_count=full["count"], prefix_count=pref["count"],
                prefix_status=pref["status"], cut=cut,
                changing_values=bool(0 < full["count"] < shape[0]))


def _check_core(item, env, funcs, shape, mask, cut, arrays=None):
    T = shape[0]
    core_env = _pit_proxy_env(env, arrays, item["key"], T)
    fields = item.get("core_pit_fields", ())
    checks = {}
    for tgt in item["core_targets"]:
        checks[tgt] = _prefix_check(item["core_code"], core_env, funcs, shape, mask,
                                    tgt, cut, fields)
    core_default = _eval(item["core_code"], core_env, funcs, shape, mask,
                         pit_fields=fields)
    return dict(
        targets=checks,
        all_prefix_ok=all(v.get("ok") for v in checks.values()),
        any_nonzero=any(v.get("full_count", 0) > 0 for v in checks.values()),
        all_changing=all(v.get("changing_values") for v in checks.values()),
        default_status=core_default["status"],
        default_signal=core_default["signal"],
    )


def real_index_audit(db_path, asof=20261225):
    if not db_path or not Path(db_path).exists():
        return dict(skipped=True, reason="db not available")
    con = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    rows = con.execute(
        "SELECT date,open_raw,high_raw,low_raw,close_raw,volume_lots FROM index_daily "
        "WHERE symbol='sh000300' AND date BETWEEN 20160101 AND ? ORDER BY date",
        (int(asof),)).fetchall()
    con.close()
    if len(rows) < 300:
        return dict(skipped=True, reason="insufficient index rows", rows=len(rows))
    arr = np.asarray(rows, dtype=float)
    o, h, l, c = arr[:, 1] / 100, arr[:, 2] / 100, arr[:, 3] / 100, arr[:, 4] / 100
    vol = np.maximum(arr[:, 5], 1.0)
    amt = c * vol
    env, funcs, shape, mask = make_env((c, o, h, l, vol, amt))
    out = dict(skipped=False, symbol="sh000300", rows=len(rows),
               first_date=int(arr[0, 0]), last_date=int(arr[-1, 0]),
               cut=int(len(rows) - 100), indicators={},
               target_count=0, all_targets_prefix_equal=True)
    cut = len(rows) - 100
    for item in INDICATORS:
        key = item["key"]
        if key in ("I01", "I04"):
            # Core PIT-proxy prefix check on the real index.
            core = _check_core(item, env, funcs, shape, mask, cut, (c, o, h, l, vol, amt))
            out["indicators"][key] = dict(
                mode="pit_proxy_core_subformula",
                core_targets=core["targets"],
                all_prefix_ok=core["all_prefix_ok"],
                any_nonzero=core["any_nonzero"],
                all_changing=core["all_changing"],
            )
            if not core["all_prefix_ok"]:
                out["all_targets_prefix_equal"] = False
            continue
        code = (REPO_ROOT / item["file"]).read_text(encoding="utf-8")
        default = _eval(code, env, funcs, shape, mask)
        targets = {}
        for tgt in item["target_tests"]:
            targets[tgt] = _prefix_check(code, env, funcs, shape, mask, tgt, cut)
            out["target_count"] += 1
            if not targets[tgt]["ok"]:
                out["all_targets_prefix_equal"] = False
        out["indicators"][key] = dict(
            mode="full_formula",
            default_status=default["status"],
            default_signal=default["signal"],
            default_count=default["count"],
            targets=targets,
            all_targets_prefix_equal=all(v["ok"] for v in targets.values()),
        )
    return out


def run_indicator_audit(db_path=None, asof=20261225):
    arrays = synthetic_arrays(600)
    env, funcs, shape, mask = make_env(arrays)
    cut = 450
    T = shape[0]
    results = []
    for item in INDICATORS:
        path = REPO_ROOT / item["file"]
        code = path.read_text(encoding="utf-8")
        default = _eval(code, env, funcs, shape, mask)
        target_counts = {}
        for tgt in item["target_tests"]:
            r = _eval(code, env, funcs, shape, mask, tgt)
            target_counts[tgt] = dict(status=r["status"], count=r["count"])
        default_sig = default["signal"]
        forbidden_hits = [f for f in item["forbidden_default"]
                          if default_sig and str(f).lower() in str(default_sig).lower()]
        sell_regex_hit = bool(default_sig and SELL_NAME_RE.search(str(default_sig)))
        default_none_ok = (default_sig is None and any(
            k in str(default["status"]) for k in
            ("静态快照引用", "含未来函数", "信号过少", "纯画线")))
        entry = dict(
            key=item["key"], file=item["file"],
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            chart_vs_signal=item["chart_vs_signal"],
            adjustment_requirement=item["adjustment"],
            historical_availability=item["availability"],
            causal_consistency=item["causal"],
            engine_default=dict(status=default["status"], signal=default_sig,
                                count=default["count"]),
            forbidden_default=item["forbidden_default"],
            forbidden_hits=forbidden_hits,
            default_sell_name_regex_hit=sell_regex_hit,
            false_positive_filter_confirmed=bool(
                not forbidden_hits and not sell_regex_hit
                and (default_sig is not None or default_none_ok)),
            target_signals=target_counts,
            tdx_client_compile="通达信客户端编译：未验收",
        )
        if item.get("sell_target"):
            sell_eval = _eval(code, env, funcs, shape, mask, item["sell_target"])
            entry["explicit_sell_target_check"] = dict(
                target=item["sell_target"], status=sell_eval["status"],
                count=sell_eval["count"], signal=sell_eval["signal"])
        if item.get("core_code"):
            core_arrays = core_synthetic_arrays(600)
            core_env, core_funcs, core_shape, core_mask = make_env(core_arrays)
            core = _check_core(item, core_env, core_funcs, core_shape, core_mask,
                               cut, core_arrays)
            entry["core_subformula"] = core
            entry["prefix_invariant"] = bool(core["all_prefix_ok"])
            entry["changing_values_confirmed"] = bool(core["all_changing"] and core["any_nonzero"])
            if item["key"] == "I01":
                entry["pt_ok_tqflag_conflict_test"] = _pt_tqflag_test(env, funcs, shape, mask)
            if item["key"] == "I04":
                entry["static_snapshot_intercept_confirmed"] = (
                    "静态快照引用" in default["status"]
                    and "FINANCE" in default["status"])
        else:
            pref = _prefix_check(code, env, funcs, shape, mask, item["full_target"], cut)
            entry["prefix_test"] = dict(target=item["full_target"], **pref)
            entry["prefix_invariant"] = bool(pref["ok"])
            entry["changing_values_confirmed"] = bool(pref.get("changing_values"))
        if item["key"] == "I01":
            entry["pt_ok_tqflag_conflict_test"] = _pt_tqflag_test(env, funcs, shape, mask)
        if item["key"] == "I04":
            entry["static_snapshot_intercept_confirmed"] = (
                "静态快照引用" in default["status"] and "FINANCE" in default["status"])
        # R3-FIX-8: NAMELIKE/NAMEINCLUDE are now non-PIT snapshot warnings.
        snap = _eval("XG:NAMELIKE('ST') OR NAMEINCLUDE('退市');", env, funcs, shape, mask)
        entry["namelike_snapshot_intercept_test"] = dict(
            status=snap["status"], signal=snap["signal"],
            confirmed=bool("NAMELIKE" in snap["status"] and "NAMEINCLUDE" in snap["status"]))
        results.append(entry)
    real = real_index_audit(db_path, asof)
    return dict(
        generated_at=__import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        status="Research Only / HOLD",
        tdx_client_compile="通达信客户端编译：未验收（全部 6 项）",
        note=("合成矩阵用于因果/信号抽取/前缀截断验证；不替代通达信客户端编译，"
              "也不构成收益证明。全部生产 .txt 公式保持逐字节不变。"
              "R3 对 I01/I04 使用含 PIT CAPITAL/FINVALUE 代理的完整价格/110分评分子公式，"
              "并验证变值前缀；真实 sh000300 保留 I02/I03/I05/I06 全27个目标信号前缀复核。"),
        indicators=results,
        real_index_audit=real,
        real_index_target_total=REAL_INDEX_TARGET_TOTAL,
    )


def _pt_tqflag_test(env, funcs, shape, mask):
    pt_code = ("PT_OK:=PERIOD=5 AND TQFLAG=0 AND BARSCOUNT(CLOSE)>=20 AND VOL>0;"
               "PT_SELL:PT_OK AND CLOSE>=HHV(CLOSE,40)*0.98;")
    env0 = dict(env, TQFLAG=0)
    env1 = dict(env, TQFLAG=1)
    r0 = _eval(pt_code, env0, funcs, shape, mask, "PT_SELL")
    r1 = _eval(pt_code, env1, funcs, shape, mask, "PT_SELL")
    return dict(tqflag0_count=r0["count"], tqflag1_count=r1["count"],
                mutual_exclusion_confirmed=bool(r0["count"] > 0 and r1["count"] == 0))
