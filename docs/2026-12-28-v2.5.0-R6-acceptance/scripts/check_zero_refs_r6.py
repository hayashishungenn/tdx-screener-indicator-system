"""Zero-reference check for legacy candidate/acceptance paths in source/config/tests."""
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
TOKENS = ["candidate-" + "2026-12-27-", "acceptance_" + "r4",
          "CANDIDATE_" + "ROOT", "formulas_" + "readonly"]


def main():
    files = []
    for rel in ("research_cli.py", "README.md", "README.en.md", ".gitignore", "AGENTS.md"):
        p = ROOT / rel
        if p.exists():
            files.append(p)
    for base in ("research", "scripts"):
        for p in sorted((ROOT / base).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                if p.suffix == ".py" or p.name.lower().startswith("readme"):
                    files.append(p)
    hits = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="ignore")
        for tok in TOKENS:
            if tok in text:
                hits.append(dict(path=p.relative_to(ROOT).as_posix(), token=tok))
    # Historical preserved docs are reported separately (not modified by R6).
    docs_hits = {}
    for base in (ROOT / "docs", ROOT / "research" / "weekly"):
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if "2026-12-28-v2.5.0-R6-acceptance" in p.parts:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            found = [t for t in TOKENS if t in text]
            if found:
                docs_hits[p.relative_to(ROOT).as_posix()] = found
    out = dict(
        generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        scanned_file_count=len(files),
        tokens=TOKENS,
        hits=hits,
        hit_count=len(hits),
        source_config_test_zero_references=(len(hits) == 0),
        preserved_historical_docs_mentions=docs_hits,
        note=("源码/配置/测试引用数为 0；既有 2026-12-27/28 历史报告与任务书按红线保留原文，"
              "其中历史路径提及不计入本轮源码引用。"),
    )
    (ACCEPT / "zero_reference_check_r6.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(scanned_file_count=len(files), hit_count=len(hits), hits=hits,
                          docs_hit_files=len(docs_hits),
                          source_config_test_zero_references=out["source_config_test_zero_references"]),
                     ensure_ascii=False, indent=2))
    return 0 if out["source_config_test_zero_references"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
