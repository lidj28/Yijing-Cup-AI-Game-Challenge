"""Compare the packaged player with recorded participant replies, without rescoring."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from build import ROOT, digest

PROTOCOL = "openmd-competition@0.1"
ROUND_OFF_LIMIT = 1e-9


def payload_difference(a, b, path=()):
    """Maximum absolute deviation, or None for a different structure or discrete value."""
    if type(a) is not type(b):
        return None
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return None
        pairs = ((key, a[key], b[key]) for key in a)
    elif isinstance(a, list):
        if len(a) != len(b):
            return None
        pairs = ((i, x, y) for i, (x, y) in enumerate(zip(a, b)))
    elif a == b:
        return 0.0
    elif (type(a) is float and math.isfinite(a) and math.isfinite(b) and len(path) >= 2
          and path[-2] == "payload" and path[-1] in ("heading_deg", "speed_mps", "altitude_m")):
        return abs(a - b)
    else:
        return None
    peak = 0.0
    for key, x, y in pairs:
        diff = payload_difference(x, y, path + (key,))
        if diff is None:
            return None
        peak = max(peak, diff)
    return peak


def write_line(stream, data):
    stream.write(json.dumps(data, allow_nan=False, separators=(",", ":")).encode() + b"\n")


def verify(result_path, source):
    result = json.loads(result_path.read_text("utf-8"))
    if result["status"] != "completed":
        raise ValueError("full game required")
    if result["trace_file"] != "trace.jsonl.gz":
        raise ValueError("expected the default compressed trace")
    trace = result_path.with_name(result["trace_file"])
    with trace.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != result["trace_storage_sha256"]:
            raise ValueError("stored trace mismatch")
    content_hash = hashlib.sha256()
    matched = nonempty = requests = frames = roundoff_only = 0
    max_delta = 0.0
    first_difference = None
    # Only the published request crosses into the separate participant process.
    # Keep large multi-thousand-step logs out of memory on development laptops.
    with (tempfile.TemporaryFile() as inputs, tempfile.TemporaryFile() as expected,
          tempfile.TemporaryFile() as replies, tempfile.TemporaryFile() as log):
        with gzip.open(trace, "rb") as stream:
            for frame in stream:
                content_hash.update(frame)
                row = json.loads(frame)
                frames += 1
                if row["tick"] != frames:
                    raise ValueError("trace tick mismatch")
                for p in row["participants"]:
                    packet = p["request"]
                    if packet is not None:
                        write_line(inputs, packet)
                        write_line(expected, [packet["observation"]["tick"], p["response"]])
                        requests += 1
        if content_hash.hexdigest() != result["trace_sha256"] or frames != result["final_tick"]:
            raise ValueError("uncompressed trace mismatch")
        if not requests:
            raise ValueError("no participant requests")
        write_line(inputs, {"type": "close", "protocol": PROTOCOL})
        inputs.seek(0)
        proc = subprocess.run([sys.executable, "-E", "-S", "-B", "serve_agent.py", "--stdio"],
                              cwd=source, stdin=inputs, stdout=replies, stderr=log, timeout=180)
        replies.seek(0)
        expected.seek(0)
        log.seek(0)
        warnings = sum(1 for line in log if line.strip())
        for line in expected:
            tick, batch = json.loads(line)
            reply = json.loads(replies.readline())
            nonempty += reply.get("batch") is not None
            difference = payload_difference(reply, {"protocol": PROTOCOL, "batch": batch})
            if difference == 0:
                matched += 1
            else:
                if first_difference is None:
                    first_difference = tick
                if difference is not None:
                    max_delta = max(max_delta, difference)
                    if difference <= ROUND_OFF_LIMIT:
                        roundoff_only += 1
        clean = proc.returncode == 0 and warnings == 0 and not replies.read(1)
        ok = clean and matched == requests
    return dict(scenario=result["scenario"], seed=result["seed"], frames=frames,
                requests=requests, matched=matched, nonempty=nonempty,
                first_difference=first_difference, warnings=warnings, ok=ok,
                roundoff_only=roundoff_only, max_payload_delta=max_delta, clean=clean,
                other_differences=requests - matched - roundoff_only,
                trace_sha256=result["trace_sha256"],
                source_manifest_sha256=digest((source / "SHA256SUMS").read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="results from official adaptive games")
    parser.add_argument("--source", type=Path, default=ROOT / "release/cpu_agent")
    parser.add_argument("--output", type=Path, default=ROOT / "results/replay.jsonl")
    parser.add_argument("--allow-roundoff", action="store_true",
                        help="allow <=1e-9 deviation in three continuous payload fields for exit code only")
    args = parser.parse_args()
    files = sorted(args.directory.rglob("result.json"))
    if not files:
        parser.error("no results to check")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    success = True
    with args.output.open("x", encoding="utf-8") as log:
        for file in files:
            row = verify(file, args.source)
            print(json.dumps(row), file=log, flush=True)
            print(f'{row["scenario"]} {row["seed"]} matched {row["matched"]}/{row["requests"]} '
                  f'roundoff={row["roundoff_only"]} max={row["max_payload_delta"]:.4g} '
                  f'other={row["other_differences"]} warnings={row["warnings"]}', flush=True)
            success &= row["ok"] or (args.allow_roundoff and row["clean"] and not row["other_differences"])
    return int(not success)


if __name__ == "__main__":
    sys.exit(main())
