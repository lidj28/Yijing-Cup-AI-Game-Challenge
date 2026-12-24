"""Run one or more official offline matches, staging only the checked participant files."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from build import ROOT, digest

MODES = ("team", "http", "adaptive", "coordinated", "greedy", "naive", "idle")


def suite_scenarios(official):
    suite = json.loads((official / "scenarios/suite.json").read_text("utf-8"))
    names = [r["id"] for r in suite["scenarios"]]
    if (not names or any(not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", s)
                         for s in names) or len(names) != len({s.casefold() for s in names})):
        raise ValueError("invalid or duplicate scenario ID")
    return names


def stage(source, folder, mode):
    if mode not in ("team", "http"):
        raise ValueError("unknown submission transport")
    folder.mkdir(parents=True, exist_ok=False)
    files = {}
    for line in (source / "SHA256SUMS").read_text("utf-8").splitlines():
        checksum, rel = line.split("  ", 1)
        if (not rel or "\\" in rel or ":" in rel or
                any(not p or p.startswith(".") for p in rel.split("/"))):
            raise ValueError("invalid bundle path")
        file = source / rel
        if not file.resolve().is_relative_to(source.resolve()):
            raise ValueError("unexpected link")
        raw = file.read_bytes()
        if digest(raw) != checksum:
            raise ValueError("bundle checksum mismatch for " + rel)
        if rel.endswith(".py") and rel != "selftest.py":
            files[rel] = raw
    if mode == "http":
        files["loopback.py"] = (ROOT / "tools/loopback.py").read_bytes()
    entry = ["loopback.py"] if mode == "http" else ["serve_agent.py", "--stdio"]
    entry[0] = str((folder / entry[0]).resolve())
    for name, raw in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    spec = {"team_id": "local-cpu", "track": "interception", "resource_group": "cpu",
            "protocol": "openmd-competition@0.1", "entrypoint": [sys.executable, "-B", *entry],
            "artifacts": {name: digest(raw) for name, raw in files.items()}}
    path = folder / "submission.json"
    path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    return path


def summarize(result):
    row = {key: result.get(key) for key in (
        "scenario", "seed", "status", "final_tick", "decision_timeouts", "error",
        "algorithm_seconds", "elapsed_wall_seconds", "submission_sha256", "runtime_sha256")}
    ok = row["status"] == "completed"
    row.update(completed=ok, utility=result.get("utility") if ok else None,
               task_success=result.get("task_success") if ok else None)
    return row


def participant_args(mode, manifest):
    if mode in ("team", "http"):
        if not manifest:
            raise ValueError("participant mode requires a submission")
        # The referee logs the CLI --mode string even when --submission overrides
        # its built-in policy. Label our reference backend consistently on new runs.
        return ["--mode", "adaptive", "--submission", str(manifest)]
    return ["--mode", mode]


def run_match(root, mode, seed, scenario, manifest, max_ticks, replay, official=ROOT / "official"):
    destination = root / mode / str(seed) / scenario
    cmd = [sys.executable, "-B", str(official / "run.py"), "evaluate", "--scenario", scenario,
           "--seed", str(seed), "--output", str(destination)]
    cmd += participant_args(mode, manifest)
    if max_ticks:
        cmd += ["--max-ticks", str(max_ticks)]
    cmd += ["--replay-format", "html"] if replay else ["--no-record-replay", "--replay-format", "none"]
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                       MPLCONFIGDIR=str(ROOT / ".runtime/mpl"),
                       OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    cp = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8",
                        errors="replace", env=environment)
    file = destination / "result.json"
    if file.is_file():
        row = summarize(json.loads(file.read_text("utf-8")))
    else:
        row = summarize({"scenario": scenario, "seed": seed, "status": "process_failure",
                         "error": (cp.stderr or cp.stdout)[-1000:]})
    row["mode"] = mode
    row["exit_code"] = cp.returncode
    row["warnings"] = []
    for log in destination.glob("*.stderr.log"):
        for line in log.read_text("utf-8", errors="replace").splitlines():
            if mode == "http" and line.startswith('{"transport": "http"'):
                row["http"] = json.loads(line)
            else:
                row["warnings"].append(line[:160])
    if file.exists():
        row["result_sha256"] = digest(file.read_bytes())
    print(f'{mode} {scenario} {seed} {row["status"]} success={row["task_success"]} '
          f'utility={row["utility"]} warnings={len(row["warnings"])}', flush=True)
    if cp.returncode:
        print(row["error"] or cp.stderr[-500:], file=sys.stderr, flush=True)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official", type=Path, default=ROOT / "official",
                        help="trusted unmodified checkout of the official competition demo")
    parser.add_argument("--source", type=Path, default=ROOT / "release/cpu_agent")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mode", choices=MODES, nargs="+", default=["http"])
    parser.add_argument("--seed", type=int, nargs="+", default=[2026122901])
    parser.add_argument("--scenario", nargs="+", help="scenario IDs from the chosen suite")
    parser.add_argument("--jobs", choices=(1, 2), type=int, default=1)
    parser.add_argument("--max-ticks", type=int)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    args.official = args.official.resolve()
    available = suite_scenarios(args.official)
    args.scenario = args.scenario or available
    if not set(args.scenario) <= set(available):
        parser.error("unknown scenario in selected suite")
    if not (args.official / "run.py").is_file():
        parser.error("missing official run.py")
    if args.max_ticks is not None and args.max_ticks < 1:
        parser.error("--max-ticks must be positive")
    if any(len(set(a)) != len(a) for a in (args.seed, args.scenario, args.mode)):
        parser.error("duplicate benchmark case")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    root = (args.output or (ROOT / ".runtime" / stamp)).resolve()
    root.mkdir(parents=True, exist_ok=False)
    manifests = {mode: stage(args.source, root / "submissions" / mode, mode)
                 for mode in args.mode if mode in ("team", "http")}
    meta = {"modes": args.mode, "seeds": args.seed, "scenarios": args.scenario,
            "max_ticks": args.max_ticks, "jobs": args.jobs, "replay": args.replay,
            "suite_sha256": digest((args.official / "scenarios/suite.json").read_bytes()),
            "runner_sha256": digest((args.official / "run.py").read_bytes()),
            "source_manifest_sha256": (digest((args.source / "SHA256SUMS").read_bytes())
                                       if manifests else None)}
    (root / "plan.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(root, flush=True)
    cases = [(mode, seed, s) for seed in args.seed for s in args.scenario for mode in args.mode]

    def run(item):
        mode, seed, scenario = item
        return run_match(root, mode, seed, scenario, manifests.get(mode), args.max_ticks, args.replay,
                         official=args.official)

    failed = False
    with ThreadPoolExecutor(args.jobs) as pool, (root / "summary.jsonl").open("w", encoding="utf-8") as file:
        for row in pool.map(run, cases):
            print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=file, flush=True)
            ok = row["completed"] or (args.max_ticks and row["status"] == "bounded_probe")
            if (not ok or row["exit_code"] or row["decision_timeouts"] or row["warnings"]
                    or (row["mode"] == "http" and not row.get("http", {}).get("decisions"))):
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
