"""Yijingbei CPU participant for the HTTP sandbox and the local JSONL evaluator."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
import socket
import sys
import threading
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from arena import PROTOCOL, Sessions

MAX_REQUEST = 1024 * 1024
ROUTES = {"/reset": "reset", "/act": "act", "/close": "close"}
LOG = logging.getLogger("participant.http")


def parse(raw):
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def finite(number):
        value = float(number)
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return value

    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_float=finite, parse_constant=finite)


class Handler(BaseHTTPRequestHandler):
    server_version = "CPU-Agent"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        raw = json.dumps(data, separators=(",", ":"), allow_nan=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionError, TimeoutError):
            pass

    def do_GET(self):
        if urlsplit(self.path).path == "/healthz":
            self.reply(200, {"protocol": PROTOCOL, "status": "ok", "resource_group": "cpu"})
        else:
            self.reply(404, {"error": "unknown endpoint"})

    def reject_early(self, code, reason):
        # On Windows an immediate close with unread bytes may reset the connection
        # before the peer sees the JSON error. Never trust a rejected length.
        self.reply(code, {"error": reason})
        self.close_connection = True
        try:
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.05)
            self.rfile.read1(65536)
        except OSError:
            pass

    def do_POST(self):
        start = time.perf_counter()
        kind = ROUTES.get(urlsplit(self.path).path)
        if not kind:
            self.reject_early(404, "unknown endpoint")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or (
                len(lengths[0]) > 12 or "Transfer-Encoding" in self.headers):
            self.reject_early(400, "expected a single Content-Length")
            return
        length = int(lengths[0])
        if not 0 < length <= MAX_REQUEST:
            self.reject_early(413 if length > MAX_REQUEST else 400, "invalid request length")
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete body")
            msg = parse(raw)
            if not isinstance(msg, dict) or msg.get("type") != kind:
                raise ValueError("unexpected message")
            response = self.server.sessions.respond(msg)
        except (ValueError, RecursionError, OverflowError, TimeoutError):
            self.reply(400, {"error": "invalid request or out-of-order tick"})
            return
        if self.server.log_every:
            tick = msg["observation"]["tick"] if kind != "close" else None
            elapsed = (time.perf_counter() - start) * 1000
            if kind != "act" or tick % self.server.log_every == 0 or elapsed > 250:
                LOG.info("%s tick=%s ms=%.2f batch=%s", kind, tick, elapsed, bool(response["batch"]))
        self.reply(200, response)


class Server(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, address):
        self.sessions = Sessions()
        self.log_every = 0
        self.workers = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(5)
        return conn, address

    def process_request(self, request, client_address):
        if not self.workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()


def stdio():
    sessions = Sessions()
    for line in sys.stdin.buffer:
        request = parse(line)
        reply = sessions.respond(request)
        if request["type"] == "close":
            break
        print(json.dumps(reply, allow_nan=False, separators=(",", ":")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stdio", action="store_true", help="local evaluator mode")
    mode.add_argument("--check", action="store_true", help="60-request offline HTTP self-check")
    parser.add_argument("--host", default=os.getenv("OPENMD_AGENT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=os.getenv("OPENMD_AGENT_PORT", "8700"))
    parser.add_argument("--log-every", type=int, default=30, help="log every N ticks, zero to disable")
    args = parser.parse_args()
    if args.log_every < 0:
        parser.error("--log-every must not be negative")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.check:
        from selftest import check
        print(json.dumps(check(Server)))
        return
    if args.stdio:
        stdio()
        return
    with Server((args.host, args.port)) as server:
        server.log_every = args.log_every
        logging.info("CPU participant listening on %s:%d", args.host, server.server_port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
