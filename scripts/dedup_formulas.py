import csv
import json
import re
import sys
import hashlib
from datetime import datetime
from collections import defaultdict, Counter
from pathlib import Path

sys.path.insert(0, r"C:\Users\Hayas\.gemini\antigravity\brain\4677f1e7-5774-4a79-ab79-8f597b95e20b\scratch")
import run_dedup_export as dd

BASE_DIR = Path(r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_股票指标")
NEW_DIR = Path(r"d:\BaiduSyncdisk\投资\知乎与博主\B站_知乎_搜到的指标")
ROOT_DIR = Path(r"d:\BaiduSyncdisk\投资")

OUT_JSON = BASE_DIR / "dedup_master_formulas.json"
OUT_CSV = BASE_DIR / "dedup_master_index.csv"
OUT_MD = BASE_DIR / "dedup_master_report.md"

# 收藏夹最新 4 篇（其中第1篇神眼升级主图为新增，2~4篇为波有蛋/鸿起峰落/水镜千演）
FAV_ITEMS = [
    {
        "aid": "fav_2087678266991699277",
        "source": "知乎收藏夹",
        "title": "神眼升级主图（指标被盗了，挂在淘宝出售了？）",
        "url": "https://zhuanlan.zhihu.com/p/2087678266991699277",
        "date": "2026-10-31",
        "created": 1793423940,
        "types": ["主图"],
        "body": r"""
ZBCL_1:=C;ZBCL_2:=L;ZBCL_3:=O;ZBCL_4:=H;
ZBCL_7:=((ZBCL_1-MA(ZBCL_1,13))/MA(ZBCL_1,13))*-100;
ZBCL_8:=((ZBCL_1-LLV(ZBCL_2,13))/(HHV(ZBCL_4,13)-LLV(ZBCL_2,13)))*100;
ZBCL_9:=SMA(ZBCL_8,3,2);ZBCL_10:=SMA(ZBCL_9,3,2);ZBCL_11:=SMA(ZBCL_10,5,1);
ZBCL_12:=REF(ZBCL_7,1)>=16 AND (REF(ZBCL_7,1)/ZBCL_7)>=1.23 AND CROSS(ZBCL_10,ZBCL_11);
DRAWTEXT(ZBCL_12,ZBCL_2,'★抓底部'),COLORWHITE;
ZBCL_13:=MA(ZBCL_1,41)+MA(ZBCL_1,41)*5/100;
ZBCL_15:=(MA(ZBCL_1,3)+MA(ZBCL_1,6)+MA(ZBCL_1,12)+MA(ZBCL_1,24))/4;
ZBCL_16:=ZBCL_1>REF(ZBCL_1,1)*1.05;
ZBCL_26:=IF(C/REF(C,1)>1.05 AND HIGH/CLOSE<1.01 AND IF(C>REF(C,1),88,0)>0,91,0);
强龙:=FILTER(ZBCL_26>90,45)=1;
A7:=C-REF(C,1);A8:=100*EMA(EMA(A7,6),6)/EMA(EMA(ABS(A7),6),6);
买:=LLV(A8,2)=LLV(A8,7) AND COUNT(A8<0,2) AND CROSS(A8,MA(A8,2));
倍量1:=V/REF(V,1)>=3;ZT4:=C/REF(C,1)>1.097 AND C=H;三倍阳:=V>=REF(V,1)*2.9;
距三阳日:=BARSLAST(三倍阳);最近三阳收盘:=REF(C,距三阳日);
突三倍阳:=C>最近三阳收盘 AND REF(C,1)<=最近三阳收盘 AND ZT4;
""",
    },
    {
        "aid": "fav_1941160686458741800",
        "source": "知乎收藏夹",
        "title": "3日收盘价通道买卖逃顶（波有蛋）",
        "url": "https://www.zhihu.com/question/651367217/answer/1941160686458741800",
        "date": "2025-08-19",
        "created": 1755588720,
        "types": ["主图"],
        "body": r"""
MMM:=MA(CLOSE,20);
VAR1:=CLOSE>REF(CLOSE,1) AND CLOSE>REF(CLOSE,2);
VAR2:=REF(VAR1,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR3:=REF(VAR2,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR4:=REF(VAR3,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR5:=REF(VAR4,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR6:=REF(VAR5,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR7:=REF(VAR6,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR8:=REF(VAR7,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR9:=REF(VAR8,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VARA:=REF(VAR9,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VARB:=REF(VARA,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VARC:=REF(VARB,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VARD:=CLOSE<REF(CLOSE,1) AND CLOSE<REF(CLOSE,2);
VARE:=REF(VARD,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VARF:=REF(VARE,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR10:=REF(VARF,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR11:=REF(VAR10,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR12:=REF(VAR11,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR13:=REF(VAR12,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR14:=REF(VAR13,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR15:=REF(VAR14,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR16:=REF(VAR15,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR17:=REF(VAR16,1) AND CLOSE<=REF(CLOSE,1) AND CLOSE>=REF(CLOSE,2);
VAR18:=REF(VAR17,1) AND CLOSE>=REF(CLOSE,1) AND CLOSE<=REF(CLOSE,2);
VAR19:=REF(VARD OR VARE OR VARF OR VAR10 OR VAR11 OR VAR12 OR VAR13 OR VAR14 OR VAR15 OR VAR16 OR VAR17 OR VAR18,1) AND VAR1;
VAR1A:=REF(VAR1 OR VAR2 OR VAR3 OR VAR4 OR VAR5 OR VAR6 OR VAR7 OR VAR8 OR VAR9 OR VARA OR VARB OR VARC,1) AND VARD;
DRAWTEXT(FILTER(VAR19=1,5),LOW,' 买进'),COLORFF00FF;
""",
    },
    {
        "aid": "fav_2090215437657286177",
        "source": "知乎收藏夹",
        "title": "21日慢速KDJ抄底逃顶（鸿起峰落）",
        "url": "https://www.zhihu.com/question/651367217/answer/2090215437657286177",
        "date": "2026-10-04",
        "created": 1791126180,
        "types": ["副图"],
        "body": r"""
VAR1:=(CLOSE-LLV(LOW,21))/(HHV(HIGH,21)-LLV(LOW,21))*100;
VAR2:=SMA(VAR1,3,1);
VAR3:=SMA(VAR2,3,1);
VAR4:=SMA(VAR3,3,1);
波: VAR3;
段: VAR4;
VAR6:=CROSS(VAR3,VAR4) AND VAR3<20;
DRAWTEXT(FILTER(VAR6,10)=1,40,'抄底'),LINETHICK3;
VAR7:=CROSS(VAR4,VAR3) AND VAR3>80;
DRAWTEXT(FILTER(VAR7,5)=1,70,'逃顶'),LINETHICK3;
""",
    },
    {
        "aid": "fav_2097083077524825929",
        "source": "知乎收藏夹",
        "title": "准备拉升（水镜千演）",
        "url": "https://www.zhihu.com/question/589960540/answer/2097083077524825929",
        "date": "2026-10-23",
        "created": 1792763520,
        "types": ["副图"],
        "body": r"""
N:=5;
VAR1:4*SMA((CLOSE-LLV(LOW,N))/(HHV(HIGH,N)-LLV(LOW,N))*100,5,1)-3*SMA(SMA((CLOSE-LLV(LOW,N))/(HHV(HIGH,N)-LLV(LOW,N))*100,5,1),3,1);
VAR2:8;
准备拉升:IF(CROSS(VAR1,VAR2),80,0);
压住庄家:IF(VAR1<=8,25,0);
VARO5:=LLV(LOW,27);
VARO6:=HHV(HIGH,34);
VARO7:=EMA((CLOSE-VARO5)/(VARO6-VARO5)*4,4)*25;
建仓区:IF((VARO7<10),80,100);
""",
    },
]

def load_all_sources():
    raw_records = []

    # 1. 旧知乎库 (933 篇)
    idx = json.load(open(BASE_DIR / "auto_t0_index.json", encoding="utf-8"))
    bodies = json.load(open(BASE_DIR / "auto_t0_bodies.json", encoding="utf-8"))
    for row in idx:
        if not row.get("has_formula"):
            continue
        url = row.get("url", "")
        aid = url.rstrip("/").split("/")[-1]
        ts = row.get("created", 0) or 0
        dt_str = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts > 0 else ""
        raw_records.append({
            "aid": f"t0_{aid}",
            "source": "知乎旧库",
            "title": row.get("title", ""),
            "url": url,
            "date": dt_str,
            "created": ts,
            "types": row.get("types", []) or [],
            "risks": row.get("risks", []) or [],
            "body": bodies.get(aid, {}).get("body", ""),
        })

    # 2. 新搜索下载库 (14 篇)
    new_b = json.load(open(NEW_DIR / "bodies.json", encoding="utf-8"))
    for url, v in new_b.items():
        aid = url.rstrip("/").split("/")[-1]
        raw_records.append({
            "aid": f"search_{aid}",
            "source": "新搜索下载",
            "title": v.get("title", ""),
            "url": url,
            "date": "2026-12-01",
            "created": 1796088000,
            "types": ["选股" if "选股" in v.get("title", "") else "主图/副图"],
            "risks": [],
            "body": v.get("body", ""),
        })

    # 3. 收藏夹最新 4 篇
    for f in FAV_ITEMS:
        f_rec = dict(f)
        f_rec.setdefault("risks", [])
        raw_records.append(f_rec)

    # 4. 根目录本地 2 个公式 txt
    for fname in ("MM选股策略_通达信公式.txt", "W底选股策略_通达信公式.txt"):
        p = ROOT_DIR / fname
        if p.exists():
            raw_records.append({
                "aid": f"local_{p.stem}",
                "source": "本地公式文件",
                "title": p.stem,
                "url": str(p),
                "date": "2026-11-27",
                "created": 1795700000,
                "types": ["选股"],
                "risks": [],
                "body": p.read_text(encoding="utf-8", errors="ignore"),
            })

    return raw_records

def main():
    raw_records = load_all_sources()
    src_counts = Counter(r["source"] for r in raw_records)
    print("全源加载总数:", len(raw_records), dict(src_counts))

    all_items = []
    future_items = []
    for row in raw_records:
        all_stmts, logic_stmts = dd.extract_formula_stmts(row["body"])
        if len(logic_stmts) < 2:
            continue
        raw_code = ";\n".join(all_stmts) + ";"
        exact_str = ";".join(logic_stmts)
        future_hits = sorted(set(m.upper() for m in dd.FUTURE_RE.findall(raw_code)))

        types = row["types"]
        risks = row["risks"]
        has_dynainfo = "DYNAINFO(" in exact_str or any("DYNAINFO" in r for r in risks)
        has_finance = "FINANCE(" in exact_str or any("FINANCE" in r for r in risks)
        has_cost = "COST(" in exact_str or "WINNER(" in exact_str or any("COST" in r for r in risks)
        is_intraday = "分时" in types or "FROMOPEN" in exact_str or "分时" in row["title"]
        bt_daily = (not future_hits) and (not has_dynainfo) and (not has_finance) and (not has_cost) and (not is_intraday)

        skel_p = dd.canonicalize_skeleton(logic_stmts, mask_numbers=True)
        sh_p = dd.make_shingles(skel_p, k=4)

        it = {
            "aid": row["aid"],
            "source": row["source"],
            "title": row["title"],
            "url": row["url"],
            "date": row["date"],
            "created": row["created"],
            "types": types,
            "n_stmts": len(logic_stmts),
            "genes": dd.detect_genes(exact_str),
            "future_funcs": future_hits,
            "has_dynainfo": has_dynainfo,
            "has_finance": has_finance,
            "has_cost": has_cost,
            "is_intraday": is_intraday,
            "backtestable_daily": bt_daily,
            "param_h": hashlib.md5(";".join(skel_p).encode()).hexdigest(),
            "sh_p": sh_p,
            "formula_code": raw_code,
        }
        if future_hits:
            future_items.append(it)
        else:
            all_items.append(it)

    n_valid = len(all_items) + len(future_items)
    n_in = len(all_items)

    # 并查集：三层联合去重
    # 层A: 骨架哈希完全一致
    # 层B: 4-gram Jaccard >= 0.55 (换壳/调参)
    # 层C: 子集包含度 Overlap = |A∩B| / min(|A|, |B|) >= 0.80 且 min(|A|, |B|) >= 18 (套壳拼盘)
    parent = list(range(n_in))
    merge_reason = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b, reason):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
            merge_reason[(a, b)] = reason
            return True
        return False

    cnt_exact = 0
    seen_h = {}
    for i, it in enumerate(all_items):
        ph = it["param_h"]
        if ph in seen_h:
            if union(i, seen_h[ph], "骨架完全一致"):
                cnt_exact += 1
        else:
            seen_h[ph] = i

    sets = [it["sh_p"] for it in all_items]
    lens = [len(s) for s in sets]

    cnt_jac = 0
    cnt_ovl = 0
    ovl_examples = []

    for i in range(n_in):
        si, li = sets[i], lens[i]
        if li < 8:
            continue
        for j in range(i + 1, n_in):
            if find(i) == find(j):
                continue
            lj = lens[j]
            if lj < 8:
                continue
            inter = len(si & sets[j])
            if inter == 0:
                continue
            jac = inter / (li + lj - inter)
            min_l = min(li, lj)
            ovl = inter / min_l
            if jac >= 0.55:
                if union(i, j, f"换壳J={jac:.2f}"):
                    cnt_jac += 1
            elif min_l >= 18 and ovl >= 0.80:
                if union(i, j, f"套壳包含O={ovl:.2f}"):
                    cnt_ovl += 1
                    ovl_examples.append((ovl, jac, all_items[i]["title"], all_items[j]["title"]))

    clusters = defaultdict(list)
    for i, it in enumerate(all_items):
        clusters[find(i)].append(it)

    def rep_score(it):
        return (
            1 if it["backtestable_daily"] else 0,
            1 if "选股" in it["types"] else 0,
            it["n_stmts"],
            it["created"],
        )

    clean_pool = []
    merged_clusters = []
    for cid, grp in clusters.items():
        gs = sorted(grp, key=rep_score, reverse=True)
        rep = gs[0]
        dups = gs[1:]
        rec = {
            "aid": rep["aid"],
            "source": rep["source"],
            "title": rep["title"],
            "url": rep["url"],
            "date": rep["date"],
            "types": rep["types"],
            "genes": rep["genes"],
            "n_stmts": rep["n_stmts"],
            "backtestable_daily": rep["backtestable_daily"],
            "has_dynainfo": rep["has_dynainfo"],
            "has_finance": rep["has_finance"],
            "has_cost": rep["has_cost"],
            "is_intraday": rep["is_intraday"],
            "cluster_size": len(gs),
            "merged_count": len(dups),
            "merged_sources": sorted(set(x["source"] for x in gs)),
            "merged_titles": [f"[{d['source']}]{d['title']}" for d in dups],
            "formula_code": rep["formula_code"],
        }
        clean_pool.append(rec)
        if len(gs) > 1:
            merged_clusters.append(rec)

    clean_pool.sort(key=lambda x: (x["date"], x["aid"]), reverse=True)
    merged_clusters.sort(key=lambda x: (-x["cluster_size"], x["date"]))

    # 1. JSON
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(clean_pool, f, ensure_ascii=False, indent=2)

    # 2. CSV
    with open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "来源", "日期", "标题", "类型", "底层基因", "逻辑语句数",
            "纯日线可回测", "依赖标记", "簇内篇数", "被合并数", "链接"
        ])
        for r in clean_pool:
            deps = []
            if r["has_dynainfo"]: deps.append("DYNAINFO")
            if r["has_finance"]: deps.append("FINANCE")
            if r["has_cost"]: deps.append("COST/WINNER")
            if r["is_intraday"]: deps.append("分时")
            w.writerow([
                r["source"], r["date"], r["title"], "/".join(r["types"]), "/".join(r["genes"]),
                r["n_stmts"], "是" if r["backtestable_daily"] else "否",
                "/".join(deps) if deps else "-",
                r["cluster_size"], r["merged_count"], r["url"]
            ])

    n_pool = len(clean_pool)
    n_bt = sum(1 for r in clean_pool if r["backtestable_daily"])
    n_bt_vol = sum(1 for r in clean_pool if r["backtestable_daily"] and "量价" in r["genes"])
    n_merged = sum(r["merged_count"] for r in clean_pool)

    # 3. Markdown 报告
    lines = [
        "# 全源通达信指标库深度去重报告（v2：含子集套壳检测）",
        "",
        "> 生成日期：2026-12-01｜合并数据源：知乎旧库（933 篇）+ 新搜索下载（14 篇）+ 知乎收藏夹最新（4 篇）+ 根目录本地公式（2 篇）",
        "",
        "## 一、深度去重漏斗（对比首轮去重）",
        "",
        "| 阶段 | 数量 | 说明 |",
        "| :--- | ---: | :--- |",
        f"| 全源输入有效公式 | {n_valid} 篇 | 四个来源合并，有效逻辑语句 ≥ 2 条 |",
        f"| 剔除含未来函数 | -{len(future_items)} 篇 | 命中 `ZIG`/`BACKSET`/`PEAK`/`TROUGH`/`XMA`/`REFX` |",
        f"| 无未来函数候选池 | {n_in} 篇 | 进入三层联合去重 |",
        f"| 层1：骨架完全一致合并 | -{cnt_exact} 篇 | 去变量名与参数数字后哈希 100% 相同 |",
        f"| 层2：换壳相似度合并 | -{cnt_jac} 篇 | 4-gram Jaccard ≥ 0.55 |",
        f"| 层3：套壳子集包含合并 | -{cnt_ovl} 篇 | 短公式 ≥ 18 个 4-gram 且子集包含度 Overlap ≥ 0.80 |",
        f"| **最终深度去重总库** | **{n_pool} 篇** | 合并 {len(merged_clusters)} 簇共移除 **{n_merged} 篇**冗余，总压缩率 **{(1 - n_pool / n_valid) * 100:.1f}%**（首轮 700 篇 → 本轮 {n_pool} 篇） |",
        f"| 其中：纯日线可直接回测池 | **{n_bt} 篇** | 排除 `DYNAINFO`/`FINANCE`/`COST`/`WINNER`/分时依赖 |",
        f"| 其中：纯日线可回测 + 含成交量 | **{n_bt_vol} 篇** | 具备量价双维度 |",
        "",
        "## 二、本轮新增抓出的典型“大套小 / 套壳拼盘”重复案例（Overlap ≥ 0.80）",
        "",
        "| 包含度 | Jaccard | 公式 A | 公式 B |",
        "| ---: | ---: | :--- | :--- |",
    ]
    for ovl, jac, ta, tb in sorted(ovl_examples, key=lambda x: (-x[0], -x[1]))[:25]:
        lines.append(f"| {ovl:.2f} | {jac:.2f} | {ta} | {tb} |")

    lines += [
        "",
        f"## 三、最大同源重复家族 Top 20（共 {len(merged_clusters)} 簇）",
        "",
        "| 簇大小 | 保留代表篇目 | 来源覆盖 | 被合并篇目预览 |",
        "| ---: | :--- | :--- | :--- |",
    ]
    for r in merged_clusters[:20]:
        prev = "；".join(r["merged_titles"][:4]) + (f" …等共{r['merged_count']}篇" if r["merged_count"] > 4 else "")
        lines.append(f"| {r['cluster_size']} | [{r['source']}]{r['title']} | {'/'.join(r['merged_sources'])} | {prev} |")

    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"DONE: valid={n_valid}, future={len(future_items)}, exact={cnt_exact}, jac55={cnt_jac}, ovl80={cnt_ovl}, total_merged={n_merged}, final_pool={n_pool}, bt_daily={n_bt}, bt_vol={n_bt_vol}")
    print("\n典型新抓出的套壳包含案例 Top 8:")
    for ovl, jac, ta, tb in sorted(ovl_examples, key=lambda x: (-x[0], -x[1]))[:8]:
        print(f"  [O={ovl:.2f} J={jac:.2f}] {ta[:28]}  <==>  {tb[:28]}")

if __name__ == "__main__":
    main()
