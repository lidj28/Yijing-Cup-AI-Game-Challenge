"""Re-evaluation must only pass the participant's view into the released process."""
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_player import ROOT, rows

sys.path.insert(0, str(ROOT / "tools"))
from build import build


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "tools/replay_check.py").exists(), "need trajectory verifier")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        build(self.folder)
        self.packets = rows()[:3]

    def write_trace(self):
        records = [{"tick": i + 1, "participants": [entry], "opponents": ["ignored"]}
                   for i, entry in enumerate(self.packets)]
        records.append({"tick": 4, "participants": [{"request": None, "response": None}]})
        raw = b"".join(json.dumps(row).encode() + b"\n" for row in records)
        trace = self.folder / "trace.jsonl.gz"
        trace.write_bytes(gzip.compress(raw, mtime=0))
        result = {"scenario": "IE-01-SINGLE-TARGET", "seed": 2026122901, "status": "completed",
                  "final_tick": 4, "trace_file": trace.name, "trace_sha256": hashlib.sha256(raw).hexdigest(),
                  "trace_storage_sha256": hashlib.sha256(trace.read_bytes()).hexdigest()}
        destination = self.folder / "result.json"
        destination.write_text(json.dumps(result), encoding="utf8")
        return destination

    def test_replay_in_fresh_interpreter_and_skip_settlement(self):
        from replay_check import verify
        result = verify(self.write_trace(), self.folder / "cpu_agent")
        self.assertEqual((result["matched"], result["requests"], result["nonempty"]), (3, 3, 3))
        self.assertTrue(result["ok"])
        self.assertIsNone(result["first_difference"])

    def test_one_real_http_process_replays_multiple_games_and_stops_on_changed_output(self):
        self.assertTrue((ROOT / "tools/http_replay.py").is_file())
        from http_replay import replay_game
        from soak import service
        path = self.write_trace()
        log = self.folder / "service.log"
        with service(self.folder / "cpu_agent", log) as port:
            for _ in range(2):
                evidence = replay_game(path, port)
                self.assertEqual(evidence["requests"], 3)
                self.assertEqual(evidence["matched"], 3)
                self.assertEqual(evidence["roundoff_only"], 0)
                self.assertNotIn("utility", evidence)
                self.assertNotIn("request", evidence)
                self.assertGreater(evidence["max_ms"], 0)
            self.packets[1]["response"] = None
            with self.assertRaisesRegex(ValueError, "different reply"):
                replay_game(self.write_trace(), port)
        self.assertEqual(log.read_text("utf-8").count("INFO close "), 2)

    def test_mismatched_response_is_not_a_new_game_score(self):
        from replay_check import verify
        self.packets[1]["response"] = None
        result = verify(self.write_trace(), self.folder / "cpu_agent")
        self.assertEqual(result["matched"], 2)
        self.assertFalse(result["ok"])
        self.assertEqual(result["first_difference"], 1)
        self.assertNotIn("utility", result)

    def test_modified_trace_is_rejected(self):
        from replay_check import verify
        path = self.write_trace()
        bad = json.loads(path.read_text("utf8"))
        bad["trace_sha256"] = "0" * 64
        path.write_text(json.dumps(bad), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            verify(path, self.folder / "cpu_agent")

    def test_timeout_probe_replays_history_before_original_missing_reply(self):
        self.assertTrue((ROOT / "tools/timeout_probe.py").is_file())
        from timeout_probe import probe
        path = self.write_trace()
        result = json.loads(path.read_bytes())
        result.update(status="algorithm_failure", error="participant decision timeout",
                      runtime_sha256="runtime", decision_timeouts=1, utility=0.0)
        path.write_text(json.dumps(result), encoding="utf-8")
        failure = dict(phase="transport", response_available=False, error=result["error"],
                       decision_tick=3, timeout_seconds=1.0, request=rows()[3]["request"],
                       scenario=result["scenario"], seed=result["seed"], runtime_sha256="runtime")
        evidence = path.with_name("participant.failure.json")
        evidence.write_text(json.dumps(failure), encoding="utf-8")
        observed = probe(evidence, self.folder)
        self.assertEqual(observed["decision_tick"], 3)
        self.assertEqual(observed["prefix_matched"], 3)
        self.assertEqual(observed["prefix_requests"], 3)
        self.assertTrue(observed["batch_nonempty"])
        self.assertGreater(observed["reply_ms"], 0)
        self.assertGreaterEqual(observed["handler_ms"], 0)
        self.assertNotIn("utility", observed)
        self.assertNotIn("request", observed)
        for changes in (dict(decision_tick=4), dict(response_available=True),
                        dict(seed=99), dict(phase="policy")):
            evidence.write_text(json.dumps(dict(failure, **changes)), encoding="utf-8")
            with self.assertRaises(ValueError):
                probe(evidence, self.folder)

    def test_platform_analysis_only_relaxes_floating_payload_values(self):
        import replay_check
        import copy
        self.assertTrue(hasattr(replay_check, "payload_difference"))
        batch = self.packets[0]["response"]
        different = copy.deepcopy(batch)
        different["persistent_commands"][0]["payload"]["heading_deg"] += 1.0e-12
        result = replay_check.payload_difference(batch, different)
        self.assertIsNotNone(result)
        self.assertGreater(result, 0)
        self.assertLess(result, 1.0e-9)
        different["persistent_commands"][0]["entity_id"] = "another"
        self.assertIsNone(replay_check.payload_difference(batch, different))
        self.assertIsNone(replay_check.payload_difference(batch, None))
        self.assertIsNone(replay_check.payload_difference(batch, dict(batch, based_on_tick=1)))
        self.assertIsNone(replay_check.payload_difference(batch, dict(batch, based_on_tick=False)))
        self.assertIsNone(replay_check.payload_difference(batch, dict(batch, discrete_actions=[{}])))
        self.assertIsNone(replay_check.payload_difference(batch, dict(batch, faction_id="other")))
        self.assertIsNone(replay_check.payload_difference(batch, dict(batch, extra_field=True)))
        self.assertIsNone(replay_check.payload_difference({"x": 1.0}, {"x": 1.00000000001}))
        self.assertEqual(replay_check.payload_difference(None, None), 0)

    def test_strict_match_count_survives_numeric_diagnostics(self):
        from replay_check import verify
        self.packets[0]["response"]["persistent_commands"][0]["payload"]["speed_mps"] += 1e-12
        res = verify(self.write_trace(), self.folder / "cpu_agent")
        self.assertIn("roundoff_only", res)
        self.assertEqual(res["matched"], 2)
        self.assertFalse(res["ok"])
        self.assertEqual(res["roundoff_only"], 1)
        self.assertLess(res["max_payload_delta"], 1e-9)
        self.assertEqual(res["other_differences"], 0)


if __name__ == "__main__":
    unittest.main()
