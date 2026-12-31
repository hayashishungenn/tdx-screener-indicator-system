"""Build R6 real-run configs and freeze manifest (no database access)."""
import copy
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ACCEPT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.backtest.config import DEFAULT_CONFIG  # noqa: E402


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cfg_for(asof):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["asof"] = int(asof)
    if int(asof) == 20261225:
        cfg["windows"] = {
            "full_2016_2026": [20160101, 20261225],
            "last_1000d": [20221114, 20261225],
            "last_500d": [20241205, 20261225],
            "train_2016_2020": [20160101, 20201231],
            "valid_2021_2023": [20210101, 20231231],
            "test_2024_2026": [20240101, 20261225],
        }
    else:
        cfg["windows"] = {
            "full_2016_2026": [20160101, 20261228],
            "last_1000d": [20221115, 20261228],
            "last_500d": [20241206, 20261228],
            "train_2016_2020": [20160101, 20201231],
            "valid_2021_2023": [20210101, 20231231],
            "test_2024_2026": [20240101, 20261228],
        }
    return cfg


def main():
    ACCEPT.mkdir(parents=True, exist_ok=True)
    for asof in (20261225, 20261228):
        cfg = cfg_for(asof)
        (ACCEPT / f"config_r6_{asof}.json").write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    files = []
    for p in sorted(ROOT.glob("0*/*.txt")):
        files.append(p.relative_to(ROOT).as_posix())
    for rel in ("research_cli.py", "README.md", "README.en.md"):
        files.append(rel)
    for base in ("research/backtest", "research/weekly", "scripts"):
        for p in sorted((ROOT / base).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".md") and "__pycache__" not in p.parts \
                    and "fixtures/public_sources" not in p.relative_to(ROOT).as_posix():
                files.append(p.relative_to(ROOT).as_posix())
    # Deduplicate while preserving deterministic order.
    entries = [dict(path=rel, sha256=sha256_file(ROOT / rel)) for rel in sorted(set(files))]
    manifest = dict(
        version="v2.5.0-R6",
        base=str(ROOT),
        note="R6 frozen production formulas + research source/test/README manifest (built before real runs)",
        files=entries,
    )
    (ACCEPT / "freeze_manifest_r6.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(dict(configs=2, manifest_files=len(entries),
                          manifest=str(ACCEPT / "freeze_manifest_r6.json")),
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
