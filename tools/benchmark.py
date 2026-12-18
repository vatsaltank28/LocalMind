"""LocalMind performance baseline. Standard library only (plus LocalMind itself and its installed extras).

Generates a deterministic synthetic dataset in a new temporary folder, imports it into a new temporary vault, and
measures import, deduplication, search, extraction memory, backup, restore and export. Nothing outside that
temporary folder is read or written, except the results file (--out), which is never overwritten. The user's vault
($LOCALMIND_HOME, ~/LocalMind) is never opened. Nothing is downloaded.

    python tools/benchmark.py                          # 100 and 1000 documents
    python tools/benchmark.py --sizes 100 1000 10000   # include the large run (slow)
    python tools/benchmark.py --out benchmarks/baseline-windows.json
    python tools/benchmark.py --large --out benchmarks/large-files.json   # big-file extraction memory only

Every number in the output is measured on this run. Nothing is estimated. Semantic and hybrid search run only when
the embedding model is already present in $LOCALMIND_MODELS_DIR; otherwise they are reported as skipped.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import random
import shutil
import statistics
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SEED = 20261218
_VOCAB = ("tcp congestion window slow start retransmission latency throughput packet router queue fairness "
         "database transaction isolation index query planner commit rollback replica consistency partition "
         "neural network gradient descent regularisation overfitting embedding attention batch epoch loss "
         "photosynthesis chlorophyll enzyme membrane mitochondria protein ribosome osmosis glucose cell")
WORDS = _VOCAB.split()
# file types in the mix, by share; pdf/docx/xlsx are added only if their writer library is installed
MIX = {"md": 0.35, "txt": 0.2, "csv": 0.1, "json": 0.1, "docx": 0.1, "xlsx": 0.05, "pdf": 0.1}
FIXED_TIME = datetime(2026, 1, 1, tzinfo=UTC)  # embedded in generated files, so runs are byte-identical
QUERIES = ["slow start", "transaction isolation", "gradient descent", "mitochondria protein", '"commit rollback"',
           "router queue fairness", "embedding attention", "osmosis glucose", "replica consistency", "packet loss"]


# ---------------------------------------------------------------------------------------------- dataset


def _fixed_zip_times(p: Path) -> None:
    """DOCX and XLSX are zip files whose entries record the time they were written: rewrite with a fixed time."""
    import re
    import zipfile

    with zipfile.ZipFile(p) as zf:
        entries = [(i, zf.read(i.filename)) for i in zf.infolist()]
    stamp = FIXED_TIME.strftime("%Y-%m-%dT%H:%M:%SZ").encode()
    entries = [(i, re.sub(rb"(<dcterms:(?:created|modified)[^>]*>)[^<]*(<)", rb"\g<1>" + stamp + rb"\g<2>", d)
                if i.filename == "docProps/core.xml" else d) for i, d in entries]
    with zipfile.ZipFile(p, "w") as out:
        for info, data in entries:
            fixed = zipfile.ZipInfo(info.filename, date_time=FIXED_TIME.timetuple()[:6])
            fixed.compress_type, fixed.external_attr = info.compress_type, info.external_attr
            out.writestr(fixed, data)


def _writers() -> dict[str, Callable[[Path, list[str]], None]]:
    def md(p: Path, paras: list[str]) -> None:
        p.write_text("# " + paras[0][:40] + "\n\n" + "\n\n".join(paras) + "\n", encoding="utf-8")

    def txt(p: Path, paras: list[str]) -> None:
        p.write_text("\n\n".join(paras) + "\n", encoding="utf-8")

    def csv(p: Path, paras: list[str]) -> None:
        rows = ["id,topic,note"] + [f"{i},{w.split()[0]},{w[:60]}" for i, w in enumerate(paras)]
        p.write_text("\n".join(rows) + "\n", encoding="utf-8")

    def js(p: Path, paras: list[str]) -> None:
        p.write_text(json.dumps({"title": paras[0][:40], "notes": paras}, indent=1), encoding="utf-8")

    out: dict[str, Callable[[Path, list[str]], None]] = {"md": md, "txt": txt, "csv": csv, "json": js}
    try:
        import docx

        def wdocx(p: Path, paras: list[str]) -> None:
            d = docx.Document()
            d.core_properties.created = d.core_properties.modified = FIXED_TIME.replace(tzinfo=None)
            d.core_properties.last_printed = FIXED_TIME.replace(tzinfo=None)
            d.add_heading(paras[0][:40], 1)
            for para in paras:
                d.add_paragraph(para)
            d.save(str(p))
            _fixed_zip_times(p)
        out["docx"] = wdocx
    except ImportError:
        pass
    try:
        import openpyxl

        def wxlsx(p: Path, paras: list[str]) -> None:
            wb = openpyxl.Workbook()
            wb.properties.created = wb.properties.modified = FIXED_TIME.replace(tzinfo=None)
            ws = wb.active
            for i, para in enumerate(paras):
                ws.append([i, para[:200]])
            wb.save(str(p))
            _fixed_zip_times(p)
        out["xlsx"] = wxlsx
    except ImportError:
        pass
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas

        def wpdf(p: Path, paras: list[str]) -> None:
            c = canvas.Canvas(str(p), pagesize=A4, invariant=1)  # no timestamp or random file ID
            y = 800
            for para in paras:
                for k in range(0, len(para), 90):
                    c.drawString(40, y, para[k:k + 90])
                    y -= 14
                    if y < 40:
                        c.showPage()
                        y = 800
            c.save()
        out["pdf"] = wpdf
    except ImportError:
        pass
    return out


def make_dataset(root: Path, n: int, rng: random.Random) -> dict[str, Any]:
    """n documents in nested folders; ~5% are byte-identical copies (exercises deduplication)."""
    writers = _writers()
    kinds = [k for k in MIX if k in writers]
    weights = [MIX[k] for k in kinds]
    counts: dict[str, int] = {}
    made: list[Path] = []
    for i in range(n):
        folder = root / f"topic{i % 10}" / f"sub{i % 3}"
        folder.mkdir(parents=True, exist_ok=True)
        if made and rng.random() < 0.05:
            src = rng.choice(made)
            dst = folder / f"copy{i:05}{src.suffix}"
            shutil.copyfile(src, dst)
            counts["duplicate"] = counts.get("duplicate", 0) + 1
            continue
        kind = rng.choices(kinds, weights)[0]
        paras = [" ".join(rng.choices(WORDS, k=rng.randint(20, 80))) for _ in range(rng.randint(3, 12))]
        p = folder / f"doc{i:05}.{kind}"
        writers[kind](p, paras)
        made.append(p)
        counts[kind] = counts.get(kind, 0) + 1
    size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
    return {"documents": n, "by_type": dict(sorted(counts.items())), "bytes": size,
            "types_unavailable": sorted(set(MIX) - set(kinds))}


# ---------------------------------------------------------------------------------------------- measurement


def _dir_bytes(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def storage(home: Path) -> dict[str, int]:
    db = home / "vault.db"
    return {"vault_db": db.stat().st_size if db.exists() else 0,
            "wal": (home / "vault.db-wal").stat().st_size if (home / "vault.db-wal").exists() else 0,
            "cache": _dir_bytes(home / "cache"), "originals": _dir_bytes(home / "originals"),
            "documents": _dir_bytes(home / "documents"), "total": _dir_bytes(home)}


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def latency(fn: Callable[[str], Any], queries: list[str], repeats: int) -> dict[str, Any]:
    """First call of each query is 'cold' (first after opening the vault); the rest are 'warm'."""
    cold, warm = [], []
    for q in queries:
        t = time.perf_counter()
        fn(q)
        cold.append((time.perf_counter() - t) * 1000)
    for _ in range(repeats):
        for q in queries:
            t = time.perf_counter()
            fn(q)
            warm.append((time.perf_counter() - t) * 1000)
    return {"unit": "ms", "cold_median": round(statistics.median(cold), 2), "cold_max": round(max(cold), 2),
            "warm_median": round(statistics.median(warm), 2), "warm_p95": round(pct(warm, 0.95), 2),
            "warm_samples": len(warm)}


def timed(fn: Callable[[], Any]) -> tuple[Any, float]:
    t = time.perf_counter()
    r = fn()
    return r, round(time.perf_counter() - t, 3)


def extraction_memory(data: Path) -> dict[str, Any]:
    """Peak Python heap (tracemalloc) while extracting the largest file of each type, without the cache.

    tracemalloc sees Python allocations only: memory used inside C libraries (pdfium, lxml) is not counted.
    """
    from localmind.engine import extract_file

    out: dict[str, Any] = {}
    by_type: dict[str, Path] = {}
    for f in data.rglob("*"):
        if f.is_file() and (f.suffix not in by_type or f.stat().st_size > by_type[f.suffix].stat().st_size):
            by_type[f.suffix] = f
    for suffix, f in sorted(by_type.items()):
        gc.collect()
        tracemalloc.start()
        t = time.perf_counter()
        extract_file(f)
        ms = (time.perf_counter() - t) * 1000
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        out[suffix.lstrip(".")] = {"file_bytes": f.stat().st_size, "peak_python_heap_bytes": peak,
                                   "extract_ms": round(ms, 1)}
    return out


def semantic_state() -> dict[str, Any]:
    from localmind.retrieval import DEFAULT_MODEL, semantic_available

    ok, why = semantic_available()
    models = os.environ.get("LOCALMIND_MODELS_DIR")
    return {"installed": ok, "detail": why if not ok else "", "model": DEFAULT_MODEL,
            "models_dir_set": bool(models), "downloads_allowed": False}


def run_size(n: int, work: Path, seed: int, repeats: int) -> dict[str, Any]:
    from localmind.retrieval import index_embeddings, search
    from localmind.service import import_paths
    from localmind.vault import Vault, backup, export, restore

    rng = random.Random(seed + n)  # noqa: S311  # deterministic test data, not security
    data, home = work / f"data-{n}", work / f"vault-{n}"
    res: dict[str, Any] = {"dataset": make_dataset(data, n, rng)}

    with Vault(home) as v:
        rep, secs = timed(lambda: import_paths(v, [data], recursive=True))
        actions: dict[str, int] = {}
        for r in rep.results:
            actions[r.action] = actions.get(r.action, 0) + 1
        res["import_cold"] = {"seconds": secs, "docs_per_second": round(n / secs, 1), "outcomes": actions,
                              "note": "new vault, empty extraction cache"}
        rep2, secs2 = timed(lambda: import_paths(v, [data], recursive=True))
        res["reimport_dedup"] = {"seconds": secs2, "docs_per_second": round(n / secs2, 1),
                                 "unchanged": sum(1 for r in rep2.results if r.action == "unchanged"),
                                 "note": "same files again: hashing and duplicate detection only"}
        res["storage_after_import"] = storage(home)

    with Vault(home) as v:  # reopened: the first query of each kind is a cold query
        res["search_keyword"] = latency(lambda q: search(v, q, search="keyword"), QUERIES, repeats)
        res["search_auto"] = latency(lambda q: search(v, q), QUERIES, repeats)
        sem = semantic_state()
        if sem["installed"] and sem["models_dir_set"]:
            try:
                idx, isecs = timed(lambda: index_embeddings(v, allow_download=False))
                res["semantic_index"] = {"seconds": isecs, "embedded": idx.embedded, "model": idx.model}
                res["search_semantic"] = latency(lambda q: search(v, q, search="semantic"), QUERIES, repeats)
                res["search_hybrid"] = latency(lambda q: search(v, q, search="hybrid"), QUERIES, repeats)
            except Exception as exc:  # model not present locally: reported, never downloaded
                res["semantic_skipped"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        else:
            res["semantic_skipped"] = ("semantic extra not installed" if not sem["installed"] else
                                       "LOCALMIND_MODELS_DIR not set to a folder with the model already downloaded")

        info, bsecs = timed(lambda: backup(v, work / f"b-{n}.lmvault.zip"))
        res["backup"] = {"seconds": bsecs, "archive_bytes": info.bytes, "files": info.files}
        _, esecs = timed(lambda: export(v, "markdown", dest=work / f"export-{n}"))
        res["export_markdown"] = {"seconds": esecs, "bytes": _dir_bytes(work / f"export-{n}")}
    _, rsecs = timed(lambda: restore(work / f"b-{n}.lmvault.zip", work / f"restored-{n}"))
    res["restore"] = {"seconds": rsecs, "restored_bytes": _dir_bytes(work / f"restored-{n}")}
    res["storage_final"] = storage(home)
    return res


# ---------------------------------------------------------------------------------------------- large files

_PROBE = r"""
import json, sys, time
mode, path = sys.argv[1], sys.argv[2]
if mode == "heap":
    import tracemalloc
    tracemalloc.start()
from localmind.engine import extract_file
t = time.perf_counter()
r = extract_file(path)
secs = time.perf_counter() - t
out = {"seconds": round(secs, 3), "sections": len(r.sections), "output_chars": sum(len(s.text) for s in r.sections),
       "status": r.status, "warnings": len(r.warnings)}
if mode == "heap":
    out["peak_python_heap_bytes"] = tracemalloc.get_traced_memory()[1]
else:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        c = PMC(); c.cb = ctypes.sizeof(PMC)
        k = ctypes.WinDLL("kernel32"); psapi = ctypes.WinDLL("psapi")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        psapi.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
        out["peak_process_bytes"] = c.PeakWorkingSetSize
        out["peak_process_measure"] = "PeakWorkingSetSize (Windows)"
    else:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        out["peak_process_bytes"] = rss if sys.platform == "darwin" else rss * 1024
        out["peak_process_measure"] = "ru_maxrss"
print(json.dumps(out))
"""


def _probe(mode: str, path: Path) -> dict[str, Any]:
    import subprocess

    p = subprocess.run([sys.executable, "-c", _PROBE, mode, str(path)], capture_output=True, text=True,
                       timeout=3600, check=False)
    if p.returncode != 0:
        return {"failed": (p.stderr.strip().splitlines() or ["no output"])[-1][:300]}
    return dict(json.loads(p.stdout.strip().splitlines()[-1]))


def large_files(work: Path, rng: random.Random) -> dict[str, Any]:
    """Extraction cost of big files, each in a fresh process (peak memory is per process)."""
    files: dict[str, Path] = {}
    for label, size in (("txt_1MB", 1_000_000), ("txt_50MB", 50_000_000), ("txt_200MB", 200_000_000)):
        f = work / f"{label}.txt"
        line = " ".join(rng.choices(WORDS, k=12)) + "\n"
        with f.open("w", encoding="utf-8", newline="\n") as fh:
            written = 0
            para = 0
            while written < size:
                chunk = line if para % 8 else "\n" + line
                fh.write(chunk)
                written += len(chunk)
                para += 1
        files[label] = f
    writers = _writers()
    if "pdf" in writers:
        for pages in (50, 500):
            f = work / f"pdf_{pages}pages.pdf"
            paras = [" ".join(rng.choices(WORDS, k=60)) for _ in range(pages * 6)]  # about 6 paragraphs a page
            writers["pdf"](f, paras)
            files[f"pdf_{pages}pages"] = f
    out: dict[str, Any] = {
        "note": ("peak_python_heap_bytes: tracemalloc, Python allocations only, measured in its own run because "
                 "tracing adds overhead. peak_process_bytes: OS peak for the whole process (Python, native "
                 "libraries such as pdfium and lxml, and the interpreter itself), measured without tracemalloc. "
                 "idle_process is the same process extracting a 1 KB file: subtract it to see extraction's share."),
        "files": {}}
    tiny = work / "tiny.txt"
    tiny.write_text("tiny\n", encoding="utf-8")
    out["idle_process"] = _probe("rss", tiny)
    if "pdf" not in writers:
        out["pdf_skipped"] = "reportlab is not installed, so no PDF could be generated"
    for label, f in files.items():
        print(f"    {label}", file=sys.stderr)
        out["files"][label] = {"file_bytes": f.stat().st_size, "process": _probe("rss", f), "heap": _probe("heap", f)}
    return out


def environment() -> dict[str, Any]:
    from localmind import __version__

    return {"localmind": __version__, "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "os": platform.platform(), "machine": platform.machine(), "processor": platform.processor() or "unknown",
            "cpu_count": os.cpu_count(), "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "temp_dir": tempfile.gettempdir()}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sizes", type=int, nargs="+", default=[100, 1000])
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--repeats", type=int, default=5, help="warm repetitions of the 10 queries (default 5)")
    ap.add_argument("--out", type=Path, help="write the JSON results here (never overwrites)")
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder for inspection")
    ap.add_argument("--large", action="store_true", help="only measure extraction of large files (1/50/200 MB "
                    "text, 50/500-page PDF); results are separate from the baseline")
    a = ap.parse_args(argv)
    if a.out and a.out.exists():
        ap.error(f"{a.out} already exists; choose a new file")

    work = Path(tempfile.mkdtemp(prefix="localmind-bench-"))
    results: dict[str, Any] = {"environment": environment(), "seed": a.seed, "queries": QUERIES,
                               "semantic": semantic_state(), "sizes": {}, "measured": True}
    try:
        if a.large:
            results = {"environment": environment(), "seed": a.seed, "measured": True,
                       "large_files": large_files(work, random.Random(a.seed))}  # noqa: S311
            a.sizes = []
        for n in a.sizes:
            print(f"--- {n} documents", file=sys.stderr)
            results["sizes"][str(n)] = run_size(n, work, a.seed, a.repeats)
        if a.sizes:
            results["extraction_memory"] = extraction_memory(work / f"data-{max(a.sizes)}")
    finally:
        if a.keep:
            print(f"kept {work}", file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)
    text = json.dumps(results, indent=2)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("x", encoding="utf-8", newline="\n") as fh:  # "x": never overwrite
            fh.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
