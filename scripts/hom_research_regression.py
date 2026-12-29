#!/usr/bin/env python3
"""Call Skew / Vol RV regression guard for HOM Research.

Records protected-file hashes and fixed-window engine outputs, then compares
a later run against them. Engines are called directly, so nothing is written
to data/qis_results.sqlite.

Usage (from CLSA_EQD/):
  PYTHONPATH=backend python scripts/hom_research_regression.py baseline
  PYTHONPATH=backend python scripts/hom_research_regression.py compare
  PYTHONPATH=backend python scripts/hom_research_regression.py compare --hash-only
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

OUT_ROOT = ROOT / "data" / "exports" / "hom_research"
BASE_DIR = OUT_ROOT / "regression"

START, END = "2024-01-02", "2024-06-28"

PROTECTED_GLOBS = (
    "backend/engine/**/*.py",
    "backend/data_paths.py",
    "backend/api/v1/**/*.py",
    "backend/storage/**/*.py",
    "components/dashboard/**/*.ts*",
    "services/api_v1/*.ts",
    "utils/*.ts",
)
EXCLUDED_PREFIXES = (
    "backend/engine/hom_research/",
    "backend/api/v1/hom_research.py",
    "components/dashboard/hom_research/",
    "services/api_v1/homResearch.ts",
)
ALLOWED_SHARED = ("App.tsx", "backend/app.py")

BASELINE_TESTS = (
    "backend/tests/test_call_skew_strategy.py",
    "backend/tests/test_csi300_vol_rv_strategy.py",
    "backend/tests/test_vol_rv_iv_history.py",
)


def ensure_out(path: Path = OUT_ROOT) -> Path:
    """Create the export folder and keep its contents out of git."""
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    ignore = OUT_ROOT / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n")
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def protected_files() -> List[str]:
    found = set()
    for pattern in PROTECTED_GLOBS:
        for p in ROOT.glob(pattern):
            if not p.is_file():
                continue
            rel = p.relative_to(ROOT).as_posix()
            if rel.startswith(EXCLUDED_PREFIXES) or "__pycache__" in rel:
                continue
            found.add(rel)
    return sorted(found)


def hash_protected() -> Dict[str, str]:
    return {rel: sha256_file(ROOT / rel) for rel in protected_files()}


def data_fingerprints() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for name in ("qis_results.sqlite", "cffex_vol.sqlite", "index_spot.parquet"):
        p = ROOT / "data" / name
        if p.exists():
            st = p.stat()
            out[name] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": sha256_file(p)}
    return out


def _canonical(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else repr(obj)
    if isinstance(obj, dict):
        return {str(k): _canonical(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_canonical(v) for v in obj]
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if hasattr(obj, "item"):
        return _canonical(obj.item())
    return str(obj)


def run_engines() -> Dict[str, Any]:
    from engine.call_skew_strategy import CallSkewEngine
    from engine.csi300_vol_rv_strategy import Csi300VolRvEngine

    cases = {
        "call_skew_300": lambda: CallSkewEngine(universe="300", start_date=START, end_date=END),
        "vol_rv_300": lambda: Csi300VolRvEngine(
            universe="300", start_date=START, end_date=END, run_ablation=False
        ),
    }
    out: Dict[str, Any] = {}
    for name, make in cases.items():
        t0 = time.time()
        eng = make()
        payload = eng.run()
        out[name] = _canonical(
            {"payload": payload, "holdings": list(getattr(eng, "_holdings_rows", []) or [])}
        )
        nav = payload.get("nav") or []
        last = nav[-1].get("nav") if nav else None
        print(f"  {name}: {len(nav)} days, final NAV {last} ({time.time() - t0:.1f}s)", flush=True)
    return out


def _dump(path: Path, obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()
    with gzip.open(path, "wb") as fh:
        fh.write(raw)
    return hashlib.sha256(raw).hexdigest()


def _load(path: Path) -> Any:
    with gzip.open(path, "rb") as fh:
        return json.loads(fh.read())


def diff(a: Any, b: Any, path: str = "", limit: int = 20, acc: List[str] | None = None) -> List[str]:
    acc = [] if acc is None else acc
    if len(acc) >= limit:
        return acc
    if type(a) is not type(b):
        acc.append(f"{path}: type {type(a).__name__} != {type(b).__name__}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                acc.append(f"{path}/{k}: missing on one side")
            else:
                diff(a[k], b[k], f"{path}/{k}", limit, acc)
    elif isinstance(a, list):
        if len(a) != len(b):
            acc.append(f"{path}: length {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", limit, acc)
    elif a != b:
        acc.append(f"{path}: {a!r} != {b!r}")
    return acc


def diff_hashes(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def run_tests(tag: str) -> Dict[str, Any]:
    env = {"PYTHONPATH": str(BACKEND)}
    import os

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *BASELINE_TESTS, "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )
    (BASE_DIR / f"pytest_{tag}.log").write_text(proc.stdout + proc.stderr)
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    summary = lines[-1] if lines else ""
    print(f"  pytest {tag}: {summary}", flush=True)
    return {"returncode": proc.returncode, "summary": summary}


def git_changes() -> List[str]:
    def _git(*args: str) -> List[str]:
        res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
        return [ln for ln in res.stdout.splitlines() if ln]

    files = set(_git("diff", "--name-only", "origin/main"))
    files |= set(_git("ls-files", "--others", "--exclude-standard"))
    return sorted(f for f in files if not f.startswith("data/"))


def unexpected_changes() -> List[str]:
    allowed = ALLOWED_SHARED + EXCLUDED_PREFIXES + (
        "backend/tests/test_hom_research_",
        "scripts/hom_research_",
    )
    return [f for f in git_changes() if not f.startswith(allowed)]


def baseline(with_tests: bool) -> int:
    ensure_out(BASE_DIR)
    meta_path = BASE_DIR / "baseline.json"
    if meta_path.exists():
        print(f"baseline already exists at {meta_path}; delete it to regenerate")
        return 2
    meta: Dict[str, Any] = {
        "window": [START, END],
        "git_head": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "hashes": hash_protected(),
        "data_before": data_fingerprints(),
    }
    if with_tests:
        meta["pytest"] = run_tests("baseline")
    meta["outputs"] = {}
    for name, obj in run_engines().items():
        meta["outputs"][name] = _dump(BASE_DIR / f"{name}.baseline.json.gz", obj)
    meta["data_after"] = data_fingerprints()
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print(f"baseline saved: {meta_path}")
    return 0


def compare(with_tests: bool, hash_only: bool) -> int:
    meta = json.loads((BASE_DIR / "baseline.json").read_text())
    report: Dict[str, Any] = {
        "protected_files": len(meta["hashes"]),
        "changed_hashes": diff_hashes(meta["hashes"], hash_protected()),
        "unexpected_git_changes": unexpected_changes(),
        "git_changes": git_changes(),
    }
    now = data_fingerprints()
    report["data_unchanged"] = {k: now.get(k) == v for k, v in meta["data_after"].items()}
    ok = not report["changed_hashes"] and not report["unexpected_git_changes"]
    if not hash_only:
        if with_tests:
            report["pytest"] = run_tests("final")
            ok = ok and report["pytest"]["returncode"] == 0
        report["outputs"] = {}
        for name, obj in run_engines().items():
            digest = _dump(BASE_DIR / f"{name}.final.json.gz", obj)
            same = digest == meta["outputs"][name]
            diffs = [] if same else diff(_load(BASE_DIR / f"{name}.baseline.json.gz"), obj)
            report["outputs"][name] = {"identical": same, "sha256": digest, "diffs": diffs}
            ok = ok and same
    report["ok"] = ok
    (BASE_DIR / ("compare_hash.json" if hash_only else "compare.json")).write_text(
        json.dumps(report, indent=2, ensure_ascii=False)
    )
    print(json.dumps({k: v for k, v in report.items() if k != "git_changes"}, indent=2, ensure_ascii=False))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("baseline", "compare"))
    ap.add_argument("--tests", action="store_true", help="also run the Call Skew / Vol RV tests")
    ap.add_argument("--hash-only", action="store_true")
    args = ap.parse_args()
    if args.mode == "baseline":
        return baseline(args.tests)
    return compare(args.tests, args.hash_only)


if __name__ == "__main__":
    raise SystemExit(main())
