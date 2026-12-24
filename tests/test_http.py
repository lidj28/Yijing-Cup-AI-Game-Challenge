from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import threading
import unittest

from test_player import CLOSE, PROTOCOL, rows, session_packets


class HttpTest(unittest.TestCase):
    def setUp(self):
        import serve_agent
        self.assertTrue(hasattr(serve_agent, "Server"), "HTTP server is required by Delta")
        self.server = serve_agent.Server(("127.0.0.1", 0))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.015,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def send(self, path, obj=None, headers=None):
        conn = HTTPConnection(*self.server.server_address, timeout=5)
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode() if obj is not None else None
        try:
            conn.request("GET" if obj is None else "POST", path, body, headers or {})
            response = conn.getresponse()
            self.assertEqual(response.getheader("Content-Type").split(";")[0], "application/json")
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_healthz_and_public_cpu_replies(self):
        self.assertEqual(self.send("/healthz"), (200, {"status": "ok", "protocol": PROTOCOL,
                                                     "resource_group": "cpu"}))
        packets = rows()
        for p in packets:
            status, body = self.send("/" + p["request"]["type"], p["request"])
            self.assertEqual(status, 200)
            self.assertEqual(body, {"protocol": PROTOCOL, "batch": p["response"]})
        self.assertEqual(self.send("/close", CLOSE), (200, {"protocol": PROTOCOL, "batch": None}))
        self.assertEqual(self.send("/act", packets[1]["request"])[0], 400)

    def test_bad_inputs_are_bounded_json_errors(self):
        first = session_packets()[0]
        for path, data, code in [
                ("/", None, 404), ("/act", first, 400), ("/missing", first, 404),
                ("/reset", b"[]", 400), ("/reset", b"not json", 400),
                ("/reset", b"[" * 2500 + b"]" * 2500, 400),
                ("/reset", json.dumps(dict(first, bad=float("nan"))).encode(), 400),
                ("/reset", json.dumps(first).replace("{", '{"a":1,"a":2,', 1).encode(), 400),
                ("/close", b'{"type":"close","protocol":"openmd-competition@0.1","x":1e600}', 400)]:
            with self.subTest(path=path, expected=code):
                status, info = self.send(path, data)
                self.assertEqual(status, code)
                self.assertEqual(set(info), {"error"})
        self.assertEqual(self.send("/reset", b"{}", {"Content-Length": "1048577"})[0], 413)
        self.assertEqual(self.send("/healthz?check=1")[0], 200)

    def test_concurrent_retries_and_interleaved_turns(self):
        a, b = session_packets("a"), session_packets("b")
        self.send("/reset", a[0])
        self.send("/reset", b[0])
        with ThreadPoolExecutor(5) as pool:
            replies = list(pool.map(lambda p: self.send("/act", p), [a[1], b[1]] * 5))
        for index, (code, body) in enumerate(replies):
            self.assertEqual(code, 200)
            self.assertEqual(body, replies[index % 2][1])
            self.assertEqual(body["batch"]["session_id"], ("a", "b")[index % 2])
        self.assertEqual(self.send("/close", dict(CLOSE, episode_id="a"))[0], 200)
        self.assertEqual(self.send("/act", a[2])[0], 400)
        self.assertEqual(self.send("/act", b[2])[0], 200)

    def test_recover_from_unrecognized_public_fields(self):
        a = session_packets()[0]
        a["public_brief"] = {"track": "interception"}
        with self.assertLogs("participant", "WARNING"):
            self.assertEqual(self.send("/reset", a), (200, {"protocol": PROTOCOL, "batch": None}))
        code, body = self.send("/reset", session_packets()[0])
        self.assertEqual(code, 200)
        self.assertTrue(body["batch"]["persistent_commands"])

    def test_operational_log_has_timing_but_no_session_or_payload(self):
        first, second, _ = session_packets("private-episode-identifier")
        self.server.log_every = 1
        with self.assertLogs("participant.http", "INFO") as logs:
            self.send("/reset", first)
            self.send("/act", second)
            self.send("/close", CLOSE)
        out = "\n".join(logs.output)
        self.assertIn("tick=1", out)
        self.assertIn("ms=", out)
        self.assertIn("close", out)
        self.assertNotIn("private-episode-identifier", out)
        self.assertNotIn("observation", out)


if __name__ == "__main__":
    unittest.main()
