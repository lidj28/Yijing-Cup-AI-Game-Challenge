"""Local-only JSONL to real HTTP bridge for the unmodified official referee."""
from http.client import HTTPConnection
import json
import sys
from threading import Thread
import time

from serve_agent import Server, parse


def main():
    durations = []
    nonempty = 0
    with Server(("127.0.0.1", 0)) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            for line in sys.stdin.buffer:
                kind = parse(line)["type"]
                conn = HTTPConnection(*server.server_address, timeout=5)
                start = time.perf_counter()
                try:
                    conn.request("POST", "/" + kind, line, {"Content-Type": "application/json"})
                    response = conn.getresponse()
                    data = response.read()
                    if response.status != 200:
                        raise RuntimeError(f"HTTP {response.status} at {kind}")
                finally:
                    conn.close()
                if kind == "close":
                    break
                durations.append((time.perf_counter() - start) * 1000)
                nonempty += parse(data)["batch"] is not None
                sys.stdout.buffer.write(data + b"\n")
                sys.stdout.buffer.flush()
        finally:
            server.shutdown()
            thread.join()
    times = sorted(durations)
    print(json.dumps({"transport": "http", "decisions": len(times), "nonempty": nonempty,
                      "p95_ms": round(times[(95 * len(times) - 1) // 100], 3) if times else None,
                      "max_ms": round(max(times, default=0), 3)}), file=sys.stderr)


if __name__ == "__main__":
    main()
