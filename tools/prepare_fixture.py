"""Generate the private IE-01 regression fixture from the official local demo."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import tempfile

from build import ROOT, OFFICIAL, check_reference, digest

SCENE = "IE-01-SINGLE-TARGET"
SEED = 2026122901
COUNT = 60
TARGET = ROOT / "tests/fixtures/ie01.json.gz"


def extract(path, output):
    result = json.loads(path.read_bytes())
    if (result["scenario"] != SCENE or result["seed"] != SEED or result["policy"] != "adaptive"
            or result["status"] != "bounded_probe" or result["resource_group"] != "cpu"
            or result["decision_timeouts"] or result["trace_file"] != "trace.jsonl.gz"):
        raise ValueError("expected the official IE-01 adaptive probe")
    trace = path.with_name(result["trace_file"])
    with trace.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != result["trace_storage_sha256"]:
            raise ValueError("compressed trace checksum mismatch")
    h = hashlib.sha256()
    packets = []
    frames = 0
    with gzip.open(trace, "rb") as stream:
        for frames, raw in enumerate(stream, 1):
            h.update(raw)
            if frames > COUNT:
                continue
            frame = json.loads(raw)
            if frame["tick"] != frames or len(frame["participants"]) != 1:
                raise ValueError("unexpected trace order or controller count")
            entry = frame["participants"][0]
            request = entry["request"]
            if (not request or request["observation"]["tick"] != frames - 1
                    or request["type"] != ("reset" if frames == 1 else "act")
                    or request["protocol"] != "openmd-competition@0.1" or not entry["response"]):
                raise ValueError("missing or unexpected participant packet")
            packets.append({"request": request, "response": entry["response"]})
    if (h.hexdigest() != result["trace_sha256"] or len(packets) != COUNT
            or frames != result["final_tick"]):
        raise ValueError("trace checksum or count mismatch")
    payload = json.dumps(packets, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    if output.is_symlink():
        raise ValueError("fixture must be a regular file")
    if output.exists():
        try:
            current = gzip.decompress(output.read_bytes())
        except (OSError, EOFError) as exc:
            raise ValueError("existing fixture is not a gzip archive") from exc
        if current != payload:
            raise ValueError("fixture differs, choose a new --output for comparison")
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as stream:
            stream.write(gzip.compress(payload, compresslevel=9, mtime=0))
    return digest(payload)


def prepare(output):
    check_reference(OFFICIAL)
    from bench import run_match
    temp = ROOT / ".runtime"
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, prefix="fixture-") as directory:
        root = Path(directory)
        row = run_match(root, "adaptive", SEED, SCENE, None, 64, False)
        if row["status"] != "bounded_probe" or row["exit_code"] or row["warnings"]:
            raise RuntimeError("official fixture probe failed")
        return extract(root / "adaptive" / str(SEED) / SCENE / "result.json", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--result", type=Path, help="reuse a local IE-01 bounded probe result.json")
    parser.add_argument("--output", type=Path, default=TARGET)
    args = parser.parse_args()
    checksum = extract(args.result, args.output) if args.result else prepare(args.output)
    print(f"IE-01 {COUNT} participant pairs, uncompressed SHA-256 {checksum}")
