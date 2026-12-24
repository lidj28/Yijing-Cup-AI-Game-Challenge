"""Exercise the same long-running HTTP entry point used on Delta, on localhost."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_player import CLOSE, PROTOCOL, ROOT, rows

sys.path.insert(0, str(ROOT / "tools"))


class SoakTest(unittest.TestCase):
    def test_local_connection_retry_only_before_sending_a_request(self):
        from http.client import HTTPConnection
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import soak
        self.assertTrue(hasattr(soak, "LocalDialer"))
        requests = []

        class Receipt(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"received":true}')

        real_connect = HTTPConnection.connect
        attempts = []
        def timeout_once(conn):
            attempts.append(conn.timeout)
            if len(attempts) == 1:
                raise TimeoutError("simulated local dial delay")
            return real_connect(conn)

        with ThreadingHTTPServer(("127.0.0.1", 0), Receipt) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                dialer = soak.LocalDialer(recover=True)
                packet = {"type": "act"}
                with patch.object(HTTPConnection, "connect", timeout_once):
                    result, _ = soak.request(server.server_port, packet, dialer=dialer)
                self.assertEqual(result, {"received": True})
                self.assertEqual(requests, [packet])
                self.assertEqual(dialer.summary()["connect_retries"], 1)
                self.assertEqual(len(attempts), 2)
                self.assertLess(sum(attempts), 1)
                with patch.object(HTTPConnection, "connect", side_effect=TimeoutError) as fail:
                    with self.assertRaises(TimeoutError):
                        soak.request(server.server_port, packet, dialer=dialer)
                    self.assertEqual(fail.call_count, 3)
                self.assertEqual(requests, [packet])
                with patch.object(HTTPConnection, "connect", side_effect=TimeoutError) as single:
                    with self.assertRaises(TimeoutError):
                        soak.request(server.server_port, packet)
                    self.assertEqual(single.call_count, 1)
                original = HTTPConnection.getresponse
                def lost_response(conn):
                    original(conn).read()
                    raise TimeoutError("simulated response delay")
                with patch.object(HTTPConnection, "getresponse", lost_response):
                    with self.assertRaises(TimeoutError):
                        soak.request(server.server_port, packet, dialer=dialer)
                self.assertEqual(requests, [packet, packet])
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_real_service_keeps_two_sessions_separate_across_rounds(self):
        from build import build, digest
        with tempfile.TemporaryDirectory() as temp:
            release = Path(temp) / "stage"
            package = build(release)
            target = release / "test-result.json"
            command = [sys.executable, "-B", "-E", "-S", str(ROOT / "tools/soak.py"),
                       "--release", str(release), "--rounds", "2", "--output", str(target)]
            run = subprocess.run(command, capture_output=True, timeout=50, cwd=temp)
            self.assertEqual(run.returncode, 0, run.stderr[:400])
            result = json.loads(target.read_bytes())
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["archive_sha256"], digest(package.read_bytes()))
            self.assertEqual(result["scope"], "loopback")
            self.assertEqual(result["processes"], 1)
            self.assertEqual(result["sessions"], 4)
            self.assertEqual(result["decisions"], 240)
            self.assertEqual(result["retries"], 12)
            self.assertEqual(result["matched"], 252)
            self.assertEqual(result["closed"], 4)
            self.assertEqual(result["warnings"], 0)
            self.assertLessEqual(result["p95_ms"], result["max_ms"])
            self.assertNotIn(b"local-session-", target.read_bytes())
            package.write_bytes(package.read_bytes() + b"x")
            check = subprocess.run(command, capture_output=True, timeout=15, cwd=temp)
            self.assertNotEqual(check.returncode, 0)
            self.assertIn(b"SHA-256 mismatch", check.stderr)
            failure = json.loads(target.read_bytes())
            self.assertEqual(failure["status"], "failed")
            self.assertNotIn("matched", failure)
            self.assertNotIn(temp, json.dumps(failure))

    def test_online_reply_excludes_usage_even_if_a_sandbox_sets_api_env(self):
        from build import build
        from check_pack import unpack
        from soak import service, request
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            build(folder)
            with unpack(folder) as (root, _), patch.dict(os.environ, {"OPENMD_RESOURCE_GROUP": "api"}):
                with service(root / "cpu_agent", root / "app.log") as port:
                    for item in rows():
                        data, _ = request(port, item["request"])
                        self.assertEqual(data, {"protocol": PROTOCOL, "batch": item["response"]})
                    self.assertEqual(request(port, CLOSE)[0], {"protocol": PROTOCOL, "batch": None})
