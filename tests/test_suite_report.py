"""The new suite must not silently pool older offline scores or missed runs."""
from pathlib import Path
import sys
import unittest

from test_player import ROOT

sys.path.insert(0, str(ROOT / "tools"))


class SuiteReportTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "tools/suite_report.py").is_file())
        import suite_report
        self.suite = suite_report
        self.names = list(suite_report.ADDED)
        self.plan = dict(suite_sha256=suite_report.SUITE_HASH, runner_sha256=suite_report.RUNNER_HASH,
                         modes=["http"], scenarios=self.names, seeds=[11, 12], max_ticks=None)

    def test_fixed_revision_prevents_mixing_suites_or_duplicate_seeds(self):
        self.suite.validate_plan(self.plan, self.names, [11, 12], None)
        for change in (dict(suite_sha256="older"), dict(runner_sha256="newer"),
                       dict(modes=["team"]), dict(scenarios=self.names[:-1]),
                       dict(scenarios=self.names * 2), dict(seeds=[11, 11]), dict(max_ticks=60)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.suite.validate_plan(dict(self.plan, **change), self.names, [11, 12], None)

    def test_each_new_result_must_match_the_verified_current_probe(self):
        scene = self.names[0]
        sample = dict(scenario=scene, seed=22, runtime_sha256=self.suite.RUNTIME_HASH,
                      resolved_hash="scene", evaluator_sha256="evaluator")
        candidate = dict(sample, seed=11)
        self.suite.check_conditions([sample], [candidate])
        for change in (dict(scenario="other"), dict(runtime_sha256="older"),
                       dict(resolved_hash="other"), dict(evaluator_sha256="other")):
            with self.assertRaises(ValueError):
                self.suite.check_conditions([sample], [dict(candidate, **change)])
        with self.assertRaises(ValueError):
            self.suite.check_conditions([sample, sample], [candidate])

    def test_first_attempt_and_successful_replays_are_reported_separately(self):
        first = dict(scenario="a", seed=1, status="completed", task_success=False, utility=0.4)
        miss = dict(scenario="a", seed=2, status="algorithm_failure", utility=0.0, task_success=None)
        retry = dict(first, seed=2, task_success=True, utility=0.8)
        report = self.suite.score_row("a", [first, miss], [first, retry], 2)
        self.assertIn("0.2000", report)
        self.assertIn("0.6000", report)
        self.assertIn("1/2", report)
        empty = self.suite.score_row("a", [], [], 2)
        self.assertNotIn("0.0000", empty)
