"""Replay already observed requests through the CPU zip, including an interrupted tick.

This is diagnostic only. Nothing is fed back to the referee and no score is produced.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import platform
import re

from build import ROOT, digest
from check_pack import unpack
from replay_check import payload_difference, PROTOCOL, ROUND_OFF_LIMIT
from soak import request, service


def probe(evidence, release):
    failure = json.loads(evidence.read_bytes())
    native = evidence.with_name("result.json")
    result = json.loads(native.read_bytes())
    packet = failure["request"]
    tick = failure["decision_tick"]
    if (result["status"] != "algorithm_failure" or result["decision_timeouts"] != 1
            or result["error"] != "participant decision timeout" or failure["phase"] != "transport"
            or failure["response_available"] is not False or packet["type"] != "act"
            or packet["observation"]["tick"] != tick or result["trace_file"] != "trace.jsonl.gz"
            or any(failure[k] != result[k] for k in ("scenario", "seed", "runtime_sha256", "error"))):
        raise ValueError("not an interrupted decision")
    trace = evidence.with_name(result["trace_file"])
    with trace.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != result["trace_storage_sha256"]:
            raise ValueError("compressed trace mismatch")
    content = hashlib.sha256()
    count = identical = roundoff = 0
    peak = 0.0
    with unpack(release) as (root, checksum):
        log = root / "replay.log"
        with service(root / "cpu_agent", log) as port:
            with gzip.open(trace, "rb") as stream:
                for step, raw in enumerate(stream, 1):
                    content.update(raw)
                    frame = json.loads(raw)
                    if frame["tick"] != step:
                        raise ValueError("trace order mismatch")
                    for item in frame["participants"]:
                        message = item["request"]
                        if message is None:
                            continue
                        if (message["observation"]["tick"] != count or
                                any(message[k] != packet[k] for k in ("episode_id", "controller_slot_id"))):
                            raise ValueError("unexpected episode or tick")
                        body, elapsed = request(port, message)
                        delta = payload_difference(body, dict(protocol=PROTOCOL, batch=item["response"]))
                        if delta is None or delta > ROUND_OFF_LIMIT:
                            raise ValueError(f"changed response at {count}")
                        count += 1
                        identical += delta == 0
                        roundoff += delta != 0
                        peak = max(elapsed, peak)
            if count != tick or content.hexdigest() != result["trace_sha256"]:
                raise ValueError("incomplete request prefix")
            reply, elapsed = request(port, packet)
            if (set(reply) != {"batch", "protocol"} or reply["protocol"] != PROTOCOL or
                    (reply["batch"] is not None and reply["batch"]["based_on_tick"] != tick)):
                raise ValueError("bad probe reply")
            request(port, dict(type="close", protocol=PROTOCOL))
        lines = log.read_bytes().splitlines()
        if any(not line.startswith(b"INFO ") for line in lines):
            raise ValueError("warnings during replay")
        stats = [s for s in lines if s.startswith(f"INFO act tick={tick} ".encode())]
        if len(stats) != 1:
            raise ValueError("missing service timing")
        handler = float(re.search(rb"ms=([\d.]+)", stats[0]).group(1))
    return dict(platform=platform.system(), python=platform.python_version(), scope="loopback",
                scenario=result["scenario"], seed=result["seed"], decision_tick=tick,
                prefix_requests=count, prefix_matched=identical, prefix_roundoff=roundoff,
                prefix_max_ms=round(peak, 3), timeout_seconds=failure["timeout_seconds"],
                batch_nonempty=reply["batch"] is not None, reply_ms=round(elapsed, 3),
                handler_ms=handler, archive_sha256=checksum, result_sha256=digest(native.read_bytes()),
                failure_sha256=digest(evidence.read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+", help="failed HTTP benchmark run directories")
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reports = []
    for directory in args.directories:
        plan = json.loads((directory / "plan.json").read_bytes())
        if plan["source_manifest_sha256"] != digest((args.release / "cpu_agent/SHA256SUMS").read_bytes()):
            raise ValueError("the original run used a different participant")
        for file in sorted(directory.glob("http/*/*/participant.failure.json")):
            details = probe(file, args.release)
            reports.append(details)
            print(details["scenario"], details["seed"], details["decision_tick"],
                  details["reply_ms"], "ms round trip,", details["handler_ms"], "ms service", flush=True)
    if not reports:
        parser.error("no interrupted decisions found")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text("".join(json.dumps(item) + "\n" for item in reports), encoding="utf-8")
