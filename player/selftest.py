"""Loopback replay of 60 public requests. Does not contact the competition."""
import gzip
import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
import time

from arena import PROTOCOL


def check(server_class):
    sample = Path(__file__).with_name("sample.json.gz")
    sums = sample.parent / "SHA256SUMS"
    if (sample.parent / "vendor").is_dir():
        for line in sums.read_text("utf-8").splitlines():
            expected, name = line.split("  ", 1)
            file = (sample.parent / name).resolve()
            if not file.is_relative_to(sample.parent.resolve()) or not file.is_file():
                raise ValueError(f"missing file: {name}")
            if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
                raise ValueError(f"checksum mismatch: {name}")
    else:
        sample = sample.parent.parent / "tests" / "fixtures" / "ie01.json.gz"
    with gzip.open(sample, "rt", encoding="utf-8") as stream:
        packets = json.load(stream)
    if len(packets) != 60:
        raise RuntimeError("expected 60 local test packets")
    timings = []
    active = 0
    with server_class(("127.0.0.1", 0)) as server:
        def send(path, body=None):
            conn = HTTPConnection(*server.server_address, timeout=5)
            try:
                raw = json.dumps(body, ensure_ascii=False).encode() if body else None
                conn.request("POST" if body else "GET", path, raw, {"Content-Type": "application/json"})
                response = conn.getresponse()
                obj = json.loads(response.read())
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status} at {path}")
                return obj
            finally:
                conn.close()

        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            if send("/healthz") != {"status": "ok", "protocol": PROTOCOL, "resource_group": "cpu"}:
                raise RuntimeError("health check failed")
            for i, packet in enumerate(packets):
                start = time.perf_counter()
                response = send("/reset" if i == 0 else "/act", packet["request"])
                timings.append((time.perf_counter() - start) * 1000)
                if response != {"protocol": PROTOCOL, "batch": packet["response"]}:
                    raise RuntimeError(f"local replay mismatch at decision {i}")
                active += response["batch"] is not None
            if send("/close", {"protocol": PROTOCOL, "type": "close"}) != {
                    "protocol": PROTOCOL, "batch": None}:
                raise RuntimeError("close failed")
        finally:
            server.shutdown()
            thread.join()
    return {"status": "ok", "scope": "loopback", "requests": len(timings), "matched": len(timings),
            "nonempty": active, "max_ms": round(max(timings), 3),
            "p95_ms": round(sorted(timings)[56], 3)}
