"""Replay verified full-game participant packets through one isolated local HTTP process."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform

from build import ROOT, digest
from check_pack import unpack
from replay_check import PROTOCOL, ROUND_OFF_LIMIT, payload_difference
from report import deployment_runs, read_json, validate_http_replay
from soak import health, request, service


def replay_game(path, port):
    result = read_json(path)
    if result["status"] != "completed" or result["trace_file"] != "trace.jsonl.gz":
        raise ValueError("need a complete local match")
    trace = path.with_name(result["trace_file"])
    with trace.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != result["trace_storage_sha256"]:
            raise ValueError("stored trace mismatch")
    h = hashlib.sha256()
    durations = []
    frames = exact = 0
    peak = 0.0
    with gzip.open(trace, "rb") as stream:
        for frames, raw in enumerate(stream, 1):
            h.update(raw)
            frame = json.loads(raw)
            if frame["tick"] != frames:
                raise ValueError("unexpected trace order")
            for entry in frame["participants"]:
                packet = entry["request"]
                if packet is None:
                    continue
                # No other trace fields are sent to the isolated participant.
                actual, ms = request(port, packet)
                expected = dict(protocol=PROTOCOL, batch=entry["response"])
                delta = payload_difference(actual, expected)
                if delta is None or delta > ROUND_OFF_LIMIT:
                    raise ValueError(f"different reply at frame {frames}")
                exact += delta == 0
                peak = max(peak, delta)
                durations.append(ms)
    if not durations or h.hexdigest() != result["trace_sha256"] or frames != result["final_tick"]:
        raise ValueError("incomplete or inconsistent trace")
    close, _ = request(port, dict(protocol=PROTOCOL, type="close"))
    if close != dict(protocol=PROTOCOL, batch=None):
        raise ValueError("unexpected close response")
    health(port)
    durations.sort()
    return dict(scenario=result["scenario"], seed=result["seed"], matched=exact,
                requests=len(durations), roundoff_only=len(durations) - exact,
                max_payload_delta=peak, max_ms=round(durations[-1], 3),
                p95_ms=round(durations[(95 * len(durations) - 1) // 100], 3),
                result_sha256=digest(path.read_bytes()))


def run(data, release):
    with unpack(release) as (root, checksum):
        cpu = root / "cpu_agent"
        manifest = digest((cpu / "SHA256SUMS").read_bytes())
        _, _, complete = deployment_runs(data, root, manifest)
        games = []
        log = root / "http-replay.log"
        with service(cpu, log) as port:
            for game in sorted(complete, key=lambda r: (r["seed"], r["scenario"])):
                file = data / game["run_folder"] / "http" / str(game["seed"]) / game["scenario"] / "result.json"
                row = replay_game(file, port)
                games.append(row)
                print(row["scenario"], row["seed"], row["requests"], "max ms", row["max_ms"], flush=True)
        lines = log.read_bytes().splitlines()
    closed = sum(s.startswith(b"INFO close ") for s in lines)
    warnings = sum(not s.startswith(b"INFO ") for s in lines)
    if len(lines) != 1 + closed + sum(r["requests"] for r in games):
        raise ValueError("inconsistent service log")
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None
    report = dict(status="ok", platform=platform.system(), python=platform.python_version(),
                  cpu_affinity_count=cpus, scope="loopback", processes=1, closed=closed,
                  warnings=warnings, archive_sha256=checksum, games=games)
    validate_http_replay(report, complete, checksum)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / ".runtime")
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--output", type=Path, default=ROOT / "results/http-replay.json")
    parser.add_argument("--cpus", type=int, help="Linux only, limit this process and its child to N logical CPUs")
    args = parser.parse_args()
    if args.cpus is not None:
        if not hasattr(os, "sched_setaffinity") or not 1 <= args.cpus <= len(os.sched_getaffinity(0)):
            parser.error("unsupported process affinity or CPU count")
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:args.cpus])
    if args.output.is_symlink() or args.output.suffix != ".json":
        parser.error("expected a JSON output file")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text('{"status":"running"}\n', encoding="utf-8")
    try:
        result = run(args.data, args.release)
    except Exception:
        args.output.write_text('{"status":"failed"}\n', encoding="utf-8")
        raise
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
