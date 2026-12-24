"""Rehearse repeated sessions with one isolated CPU service on a private loopback port."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gzip
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

from build import ROOT
from check_pack import unpack
from local_connect import LocalDialer
from replay_check import PROTOCOL, payload_difference

HOST = "127.0.0.1"
RETRY = (0, 1, 59)


def request(port, packet=None, *, dialer=None):
    """There is deliberately no endpoint option. Never send test traffic to a team API."""
    conn = None
    begin = time.perf_counter()
    phase = "connect"
    try:
        conn = (dialer or LocalDialer()).connect(port)
        phase = "send"
        if packet is None:
            conn.request("GET", "/healthz")
        else:
            conn.request("POST", "/" + packet["type"], json.dumps(packet).encode(),
                         {"Content-Type": "application/json"})
        phase = "read"
        response = conn.getresponse()
        body = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(f"local HTTP {response.status}")
        return body, 1000 * (time.perf_counter() - begin)
    except OSError as exc:
        exc.add_note(f"phase={phase} after {time.perf_counter() - begin:.3f} s")
        raise
    finally:
        if conn is not None:
            conn.close()


def health(port, dialer=None):
    body, _ = request(port, dialer=dialer)
    if body != dict(status="ok", protocol=PROTOCOL, resource_group="cpu"):
        raise RuntimeError("health check failed")


def session(port, fixture, number, dialer):
    name = "local-session-" + str(number)
    times = []
    for i, item in enumerate(fixture):
        # Change the episode ID consistently, including nested receipts.
        source = json.dumps(item["request"]["episode_id"])
        row = json.loads(json.dumps(item).replace(source, json.dumps(name)))
        expected = dict(protocol=PROTOCOL, batch=row["response"])
        for attempt in range(2 if i in RETRY else 1):
            try:
                actual, elapsed = request(port, row["request"], dialer=dialer)
            except Exception as exc:
                exc.add_note(f"round={number // 2 + 1} step={i} attempt={attempt + 1}")
                raise
            if payload_difference(expected, actual) != 0:
                raise RuntimeError(f"replay mismatch at index {i}, attempt {attempt + 1}")
            times.append(elapsed)
    closing = dict(type="close", protocol=PROTOCOL, episode_id=name)
    if request(port, closing, dialer=dialer)[0] != dict(protocol=PROTOCOL, batch=None):
        raise RuntimeError("close failed")
    return times


@contextmanager
def service(folder, logfile, dialer=None):
    command = [sys.executable, "-E", "-S", "-B", "-u", "serve_agent.py",
               "--host", HOST, "--port", "0", "--log-every", "1"]
    with logfile.open("wb") as log, subprocess.Popen(
            command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log) as proc:
        try:
            end = time.monotonic() + 15
            while proc.poll() is None and time.monotonic() < end:
                start = re.search(rb"listening on 127\.0\.0\.1:(\d+)\r?\n", logfile.read_bytes())
                if start:
                    port = int(start.group(1))
                    health(port, dialer)
                    yield port
                    health(port, dialer)
                    return
                time.sleep(0.025)
            raise RuntimeError("could not launch the packaged participant")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def run(release, rounds, recover=False):
    if not 1 <= rounds <= 500:
        raise ValueError("expected 1 to 500 rounds")
    durations = []
    dialer = LocalDialer(recover=recover)
    with unpack(release) as (root, checksum):
        log = root / "output.log"
        cpu = root / "cpu_agent"
        with gzip.open(cpu / "sample.json.gz", "rt", encoding="utf-8") as stream:
            fixture = json.load(stream)
        if len(fixture) != 60:
            raise ValueError("expected the 60-step IE-01 fixture")
        with service(cpu, log, dialer) as port, ThreadPoolExecutor(2) as pool:
            for i in range(rounds):
                sessions = [pool.submit(session, port, fixture, i * 2 + k, dialer) for k in range(2)]
                for future in sessions:
                    durations.extend(future.result())
                health(port, dialer)
        lines = log.read_bytes().splitlines()
        if any(not line.startswith(b"INFO ") or b"local-session-" in line for line in lines):
            raise RuntimeError("unexpected message in local service log")
        closed = sum(line.startswith(b"INFO close ") for line in lines)
        if closed != 2 * rounds or len(lines) != 1 + len(durations) + closed:
            raise RuntimeError("service log counters differ")
    durations.sort()
    return dict(status="ok", archive_sha256=checksum, scope="loopback", platform=platform.system(),
                python=platform.python_version(), processes=1, sessions=2 * rounds, parallel=2,
                decisions=120 * rounds, retries=2 * len(RETRY) * rounds, closed=closed,
                matched=len(durations), warnings=0, max_ms=round(max(durations), 3),
                p95_ms=round(durations[(95 * len(durations) - 1) // 100], 3), **dialer.summary())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--rounds", type=int, default=50)
    parser.add_argument("--retry-connect", action="store_true",
                        help="try up to three local connects at 200 ms each, only before a send")
    parser.add_argument("--output", type=Path, default=ROOT / "results/soak.json")
    args = parser.parse_args()
    if args.output.suffix != ".json" or args.output.is_symlink():
        parser.error("expected a JSON output file")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text('{"status":"running"}\n', encoding="utf-8")
    try:
        report = run(args.release, args.rounds, recover=args.retry_connect)
    except Exception as exc:
        failure = dict(status="failed", error=type(exc).__name__,
                       context=getattr(exc, "__notes__", []))
        args.output.write_text(json.dumps(failure) + "\n", encoding="utf-8")
        raise
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
