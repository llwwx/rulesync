"""Empirical benchmark and codebase metrics runner for rulesync (Baseline vs. Optimized)."""

from __future__ import annotations

import argparse
import ast
import glob
import importlib.metadata as importlib_metadata
import io
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tokenize
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_PKG_DIR = REPO_ROOT / "src" / "rulesync"


def _docstring_lines(source: str) -> set[int]:
    """Return physical 1-based line numbers occupied purely by module/class/function docstrings."""
    tree = ast.parse(source)
    doc_lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                expr = node.body[0]
                start = expr.lineno
                end = getattr(expr, "end_lineno", start) or start
                doc_lines.update(range(start, end + 1))
    return doc_lines


def measure_code_metrics() -> dict[str, Any]:
    """Compute exact file count, SLOC (with and without docstrings), bytes, wheel size, and deps."""
    py_files = sorted(SRC_PKG_DIR.rglob("*.py"))
    all_files = sorted(p for p in SRC_PKG_DIR.rglob("*") if p.is_file() and "__pycache__" not in p.parts)

    total_bytes = 0
    sloc_with_docstrings = 0
    sloc_no_docstrings = 0
    per_file: dict[str, dict[str, int]] = {}

    ignored_tok_types = frozenset(
        {
            tokenize.COMMENT,
            tokenize.NL,
            tokenize.NEWLINE,
            tokenize.INDENT,
            tokenize.DEDENT,
            tokenize.ENCODING,
            tokenize.ENDMARKER,
        }
    )

    for py_file in py_files:
        raw = py_file.read_bytes()
        total_bytes += len(raw)
        text = raw.decode("utf-8")
        doc_lines = _docstring_lines(text)

        code_lines_all: set[int] = set()
        code_lines_nodoc: set[int] = set()
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in ignored_tok_types:
                continue
            if not tok.string.strip():
                continue
            line_range = range(tok.start[0], tok.end[0] + 1)
            code_lines_all.update(line_range)
            for ln in line_range:
                if ln not in doc_lines:
                    code_lines_nodoc.add(ln)

        rel = py_file.relative_to(SRC_PKG_DIR).as_posix()
        per_file[rel] = {
            "bytes": len(raw),
            "sloc": len(code_lines_all),
            "sloc_no_docstrings": len(code_lines_nodoc),
        }
        sloc_with_docstrings += len(code_lines_all)
        sloc_no_docstrings += len(code_lines_nodoc)

    wheels = sorted(glob.glob(str(REPO_ROOT / "dist" / "*.whl")))
    wheel_bytes = Path(wheels[-1]).stat().st_size if wheels else 0

    runtime_deps = resolve_runtime_dependencies("rulesync")

    return {
        "py_file_count": len(py_files),
        "all_src_file_count": len(all_files),
        "sloc": sloc_with_docstrings,
        "sloc_no_docstrings": sloc_no_docstrings,
        "total_py_bytes": total_bytes,
        "wheel_bytes": wheel_bytes,
        "runtime_dep_count": len(runtime_deps),
        "runtime_deps": sorted(runtime_deps),
        "per_file": per_file,
    }


_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?)")


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _marker_applies_default_env(marker: str) -> bool:
    """Evaluate common PEP 508 markers for the active runtime with extra == '' (no extras)."""
    if "extra" in marker:
        return False
    env = {
        "sys_platform": sys.platform,
        "os_name": "nt" if sys.platform.startswith("win") else "posix",
        "platform_system": "Windows" if sys.platform.startswith("win") else sys.platform.capitalize(),
        "implementation_name": sys.implementation.name,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
    }
    expr = marker
    for key, val in env.items():
        expr = re.sub(rf"\b{key}\b", repr(val), expr)
    try:
        return bool(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307
    except Exception:
        return True


def resolve_runtime_dependencies(root_pkg: str) -> set[str]:
    """Return all direct + transitive runtime third-party distributions required by root_pkg."""
    visited: set[str] = set()
    root_norm = _normalize_pkg_name(root_pkg)
    queue: list[str] = [root_norm]

    while queue:
        current = queue.pop(0)
        try:
            dist = importlib_metadata.distribution(current)
        except importlib_metadata.PackageNotFoundError:
            continue
        for req_str in dist.requires or []:
            parts = req_str.split(";", 1)
            if len(parts) == 2 and not _marker_applies_default_env(parts[1].strip()):
                continue
            match = _REQ_NAME_RE.match(parts[0])
            if not match:
                continue
            dep_norm = _normalize_pkg_name(match.group(1))
            if dep_norm != root_norm and dep_norm not in visited:
                visited.add(dep_norm)
                queue.append(dep_norm)

    return visited


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * pct
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _time_subprocesses(cmd: list[str], *, cwd: Path, runs: int = 30, warmup: int = 2) -> dict[str, float]:
    for _ in range(warmup):
        res = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode != 0:
            raise RuntimeError(f"Warmup command failed ({res.returncode}): {cmd}")

    samples_ms: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        res = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if res.returncode != 0:
            raise RuntimeError(f"Benchmark command failed ({res.returncode}): {cmd}")
        samples_ms.append(dt_ms)

    samples_ms.sort()
    return {
        "runs": runs,
        "p50_ms": round(statistics.median(samples_ms), 2),
        "p95_ms": round(_percentile(samples_ms, 0.95), 2),
        "min_ms": round(samples_ms[0], 2),
        "mean_ms": round(statistics.mean(samples_ms), 2),
    }


def _probe_sys_modules_count(argv_list: list[str], *, cwd: Path) -> int:
    probe_code = (
        "import io, sys, contextlib\n"
        f"sys.argv = {argv_list!r}\n"
        "from rulesync.cli import main\n"
        "buf = io.StringIO()\n"
        "with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):\n"
        "    try:\n"
        "        main()\n"
        "    except SystemExit:\n"
        "        pass\n"
        "print(len(sys.modules))\n"
    )
    out = subprocess.check_output([sys.executable, "-c", probe_code], cwd=cwd, text=True)
    return int(out.strip().splitlines()[-1])


def measure_cold_start(runs: int = 30) -> dict[str, Any]:
    """Measure subprocess cold-start latencies (exe and python -c) and sys.modules counts."""
    scripts_dir = Path(sys.executable).parent
    exe_name = "rulesync.exe" if sys.platform.startswith("win") else "rulesync"
    rulesync_bin = scripts_dir / exe_name
    if not rulesync_bin.exists():
        raise FileNotFoundError(f"Installed rulesync binary not found at {rulesync_bin}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="rulesync_cold_bench_"))
    try:
        subprocess.run(
            [str(rulesync_bin), "init", "--no-color"],
            cwd=tmp_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            [str(rulesync_bin), "sync", "--no-color"],
            cwd=tmp_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )

        py_floor = _time_subprocesses([sys.executable, "-c", "pass"], cwd=tmp_dir, runs=runs)
        py_floor_modules = int(
            subprocess.check_output(
                [sys.executable, "-c", "import sys; print(len(sys.modules))"],
                cwd=tmp_dir,
                text=True,
            ).strip()
        )

        # Measure both installed console_script binary AND direct python -c entrypoint
        ver_exe = _time_subprocesses([str(rulesync_bin), "--version"], cwd=tmp_dir, runs=runs)
        ver_py = _time_subprocesses(
            [
                sys.executable,
                "-c",
                "import sys; sys.argv=['rulesync','--version']; from rulesync.cli import main; main()",
            ],
            cwd=tmp_dir,
            runs=runs,
        )
        ver_modules = _probe_sys_modules_count(["rulesync", "--version"], cwd=tmp_dir)

        chk_exe = _time_subprocesses([str(rulesync_bin), "check", "--no-color"], cwd=tmp_dir, runs=runs)
        chk_py = _time_subprocesses(
            [
                sys.executable,
                "-c",
                "import sys; sys.argv=['rulesync','check','--no-color']; from rulesync.cli import main; main()",
            ],
            cwd=tmp_dir,
            runs=runs,
        )
        chk_modules = _probe_sys_modules_count(["rulesync", "check", "--no-color"], cwd=tmp_dir)

        return {
            "python_floor": {**py_floor, "sys_modules": py_floor_modules},
            "version_exe": {**ver_exe, "sys_modules": ver_modules},
            "version_py": {
                **ver_py,
                "net_over_floor_p50_ms": round(max(0.0, ver_py["p50_ms"] - py_floor["p50_ms"]), 2),
                "sys_modules": ver_modules,
            },
            "check_4targets_exe": {**chk_exe, "sys_modules": chk_modules},
            "check_4targets_py": {
                **chk_py,
                "net_over_floor_p50_ms": round(max(0.0, chk_py["p50_ms"] - py_floor["p50_ms"]), 2),
                "sys_modules": chk_modules,
            },
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


ALL_SEVEN_TARGETS_YAML = """\
version: 1
source: .rulesync/rules.md
targets:
  agents: true
  claude: true
  gemini: true
  copilot: true
  windsurf: true
  cursor-legacy: true
  cursor:
    enabled: true
    output: .cursor/rules/project.mdc
    options:
      description: "Project coding standards and rules managed by rulesync"
      globs:
        - "src/**/*.py"
        - "tests/**/*.py"
      always_apply: true
"""


def measure_hot_paths(
    check_iters: int = 2000,
    render_iters: int = 2000,
    sync_iters: int = 500,
) -> dict[str, Any]:
    """Measure in-process throughput across all 7 enabled targets."""
    from rulesync.adapters import ADAPTER_REGISTRY
    from rulesync.config import load_config
    from rulesync.engine import load_canonical_ruleset, run_check, run_init, run_sync

    tmp_dir = Path(tempfile.mkdtemp(prefix="rulesync_hot_bench_"))
    try:
        cfg_path = tmp_dir / ".rulesync.yaml"
        run_init(cfg_path)
        cfg_path.write_bytes(ALL_SEVEN_TARGETS_YAML.encode("utf-8"))
        sync_init = run_sync(cfg_path)
        assert not sync_init.blocked and len(sync_init.items) == 7

        cfg = load_config(cfg_path)
        ruleset = load_canonical_ruleset(cfg)
        adapter_pairs = [(ADAPTER_REGISTRY[name], tcfg) for name, tcfg in cfg.targets.items()]
        assert len(adapter_pairs) == 7

        # Warmup
        for _ in range(10):
            run_check(cfg_path)
            for adapter, tcfg in adapter_pairs:
                adapter.render(ruleset, tcfg)
            run_sync(cfg_path)

        # 1. 2,000x run_check (7 targets)
        t0 = time.perf_counter()
        for _ in range(check_iters):
            rep = run_check(cfg_path)
            if not rep.ok:
                raise RuntimeError("Unexpected check failure during benchmark")
        check_ms = (time.perf_counter() - t0) * 1000.0

        # 2. 2,000x full 7-adapter render suite (14,000 individual target renders)
        t0 = time.perf_counter()
        for _ in range(render_iters):
            for adapter, tcfg in adapter_pairs:
                adapter.render(ruleset, tcfg)
        render_ms = (time.perf_counter() - t0) * 1000.0

        # 3. 500x idempotent run_sync (7 targets UNCHANGED)
        t0 = time.perf_counter()
        for _ in range(sync_iters):
            srep = run_sync(cfg_path)
            if srep.blocked:
                raise RuntimeError("Unexpected sync conflict during benchmark")
        sync_ms = (time.perf_counter() - t0) * 1000.0

        return {
            "run_check_7targets": {
                "iterations": check_iters,
                "total_ms": round(check_ms, 2),
                "ops_per_sec": round(check_iters / (check_ms / 1000.0), 1),
                "target_checks_per_sec": round((check_iters * 7) / (check_ms / 1000.0), 1),
            },
            "render_all_7targets": {
                "iterations": render_iters,
                "total_ms": round(render_ms, 2),
                "ops_per_sec": round(render_iters / (render_ms / 1000.0), 1),
                "target_renders_per_sec": round((render_iters * 7) / (render_ms / 1000.0), 1),
            },
            "run_sync_idempotent_7targets": {
                "iterations": sync_iters,
                "total_ms": round(sync_ms, 2),
                "ops_per_sec": round(sync_iters / (sync_ms / 1000.0), 1),
                "target_syncs_per_sec": round((sync_iters * 7) / (sync_ms / 1000.0), 1),
            },
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Empirical benchmark suite for rulesync.")
    parser.add_argument("--label", default="snapshot", help="Label for this benchmark run.")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path.")
    parser.add_argument("--cold-runs", type=int, default=30, help="Subprocess cold-start iterations.")
    args = parser.parse_args()

    payload = {
        "label": args.label,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "code_metrics": measure_code_metrics(),
        "cold_start": measure_cold_start(runs=args.cold_runs),
        "hot_paths": measure_hot_paths(),
    }

    formatted = json.dumps(payload, indent=2)
    print(formatted)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes((formatted + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
