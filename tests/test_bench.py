import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_player import CLOSE, ROOT, PROTOCOL, rows

sys.path.insert(0, str(ROOT / "tools"))
from build import build


class BenchmarkTest(unittest.TestCase):
    def test_new_suite_can_be_selected_without_replacing_the_reference_checkout(self):
        import bench
        self.assertTrue(hasattr(bench, "suite_scenarios"))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            suite = folder / "scenarios/suite.json"
            suite.parent.mkdir()
            def write(names):
                suite.write_text(json.dumps({"scenarios": [{"id": s} for s in names]}), encoding="utf-8")
            write(["IE-01", "IE-S1-FEINT"])
            self.assertEqual(bench.suite_scenarios(folder), ["IE-01", "IE-S1-FEINT"])
            group = folder / "trial"
            cli = [sys.executable, "-B", str(ROOT / "tools/bench.py"), "--official", str(folder),
                   "--output", str(group), "--scenario", "IE-05"]
            check = subprocess.run(cli, capture_output=True, timeout=10)
            self.assertNotEqual(check.returncode, 0)
            self.assertIn(b"unknown scenario", check.stderr)
            self.assertFalse(group.exists())
            for names in ([], ["IE-S1", "IE-S1"], ["../unexpected"], ["bad/name"], ["bad\\name"]):
                write(names)
                with self.assertRaises(ValueError):
                    bench.suite_scenarios(folder)

    def setUp(self):
        self.assertTrue((ROOT / "tools/bench.py").is_file(), "need the offline benchmark runner")

    def test_both_offline_entries_run_from_declared_files(self):
        from bench import stage
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            build(root)
            sample = rows()[:3]
            content = "".join(json.dumps(x) + "\n" for x in [*(p["request"] for p in sample), CLOSE])
            expected = [{"protocol": PROTOCOL, "batch": x["response"]} for x in sample]
            for mode in ("team", "http"):
                path = stage(root / "cpu_agent", root / mode, mode)
                spec = json.loads(path.read_text("utf-8"))
                self.assertEqual(spec["protocol"], PROTOCOL)
                self.assertEqual(spec["resource_group"], "cpu")
                self.assertEqual(spec["track"], "interception")
                self.assertNotIn("sample.json.gz", spec["artifacts"])
                self.assertTrue("arena.py" in spec["artifacts"])
                for name, digest in spec["artifacts"].items():
                    self.assertEqual(hashlib.sha256((path.parent / name).read_bytes()).hexdigest(), digest)
                proc = subprocess.run(spec["entrypoint"], input=content, capture_output=True,
                                      cwd=folder, encoding="utf-8", timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual([json.loads(s) for s in proc.stdout.splitlines()], expected)
                if mode == "http":
                    self.assertEqual(json.loads(proc.stderr.strip())["decisions"], 3)

    def test_tampered_pack_rejected_before_execution(self):
        from bench import stage
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            build(root)
            file = root / "cpu_agent/arena.py"
            file.write_bytes(file.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                stage(root / "cpu_agent", root / "stage", "team")

    def test_bounded_probe_cannot_be_scored_as_completed(self):
        from bench import summarize
        self.assertIsNone(summarize({"status": "bounded_probe", "utility": 1})["utility"])
        self.assertFalse(summarize({"status": "algorithm_failure", "utility": 0})["completed"])
        report = summarize({"status": "completed", "task_success": False,
                            "decision_timeouts": 0, "utility": 0.18, "final_tick": 99})
        self.assertTrue(report["completed"])
        self.assertFalse(report["task_success"])
        self.assertEqual(report["utility"], 0.18)

    def test_submission_is_explicit_and_reference_label_is_accurate(self):
        import bench
        self.assertTrue(hasattr(bench, "participant_args"))
        self.assertEqual(bench.participant_args("http", Path("team.json")),
                         ["--mode", "adaptive", "--submission", "team.json"])
        self.assertEqual(bench.participant_args("coordinated", None), ["--mode", "coordinated"])
        with self.assertRaises(ValueError):
            bench.participant_args("team", None)


if __name__ == "__main__":
    unittest.main()
