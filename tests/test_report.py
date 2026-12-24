import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_player import ROOT

sys.path.insert(0, str(ROOT / "tools"))


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "tools/report.py").exists(), "need a verified local results report")

    def test_pair_by_scenario_and_seed_not_directory_order(self):
        from report import compare
        common = dict(scenario="scene", runtime_sha256="same", status="completed",
                      task_success=False, resolved_hash="id", decision_timeouts=0)
        a = [dict(common, seed=1, utility=0.6), dict(common, seed=2, utility=0.5)]
        b = [dict(common, seed=2, utility=0.5), dict(common, seed=1, utility=0.4)]
        self.assertEqual(compare(a, b), (1, 1, 0))
        with self.assertRaises(ValueError):
            compare(a, b[:1])
        with self.assertRaises(ValueError):
            compare(a, [dict(b[0], resolved_hash="different"), b[1]])
        with self.assertRaises(ValueError):
            compare(a, [dict(b[0], status="bounded_probe"), b[1]])
        with self.assertRaises(ValueError):
            compare(a, b + b)
        with self.assertRaises(ValueError):
            compare(a, [dict(b[0], utility=float("nan")), b[1]])

    def test_fresh_control_pairs_bind_actual_deployed_runs_to_official_default(self):
        import report
        self.assertTrue(hasattr(report, "read_control"))
        scene = "sample"
        case = dict(scenario=scene, status="completed", decision_timeouts=0, resource_group="cpu",
                    utility=0.6, task_success=False, final_tick=8, resolved_hash="scene-v1",
                    runtime_sha256="engine", evaluator_sha256="referee", submission_sha256="cpu")
        fresh = [dict(case, seed=s) for s in [2, 3]]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = dict(modes=["coordinated"], seeds=[2, 3], scenarios=[scene], max_ticks=None)
            (root / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            rows = []
            for r in fresh:
                f = root / "coordinated" / str(r["seed"]) / scene / "result.json"
                f.parent.mkdir(parents=True)
                result = dict(r, policy="coordinated", submission_sha256="default", utility=0.3)
                f.write_text(json.dumps(result), encoding="utf-8")
                rows.append(dict(result, mode="coordinated", exit_code=0, warnings=[],
                                 result_sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
            summary = root / "summary.jsonl"
            summary.write_text(json.dumps(rows[0]), encoding="utf-8")
            with self.assertRaises(ValueError):
                report.read_control(root, fresh, "default")
            self.assertEqual(len(report.read_control(root, fresh, "default", partial=True)), 1)
            summary.write_text("\n".join(json.dumps(r) for r in rows[::-1]), encoding="utf-8")
            baseline = report.read_control(root, fresh, "default")
            self.assertEqual(report.compare(fresh, baseline), (2, 0, 0))
            with self.assertRaises(ValueError):
                report.read_control(root, fresh, "another-agent")
            for change in (dict(seed=1), dict(resolved_hash="other"), dict(evaluator_sha256="v2")):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    report.read_control(root, [fresh[0], dict(fresh[1], **change)], "default")

    def test_platform_diagnostics_do_not_hide_semantic_changes(self):
        import report
        self.assertTrue(hasattr(report, "platform_summary"))
        win = {("x", 1): {"requests": 40, "source_manifest_sha256": "s", "trace_sha256": "t"}}
        case = dict(win[("x", 1)], matched=38, roundoff_only=2, clean=True, warnings=0,
                    other_differences=0, max_payload_delta=7e-14)
        linux = {("x", 1): case}
        self.assertEqual(report.platform_summary(win, linux), (38, 2, 7e-14))
        for change in ({"other_differences": 1}, {"max_payload_delta": 5.0},
                       {"roundoff_only": 1}, {"trace_sha256": "unrelated"}, {"clean": False}):
            with self.subTest(changed=change), self.assertRaises(ValueError):
                report.platform_summary(win, {("x", 1): dict(case, **change)})

    def test_do_not_count_early_probes_or_warnings_as_passes(self):
        from report import is_clean
        full = dict(status="completed", utility=0.32, task_success=False, final_tick=116, mode="http",
                    http={"transport": "http", "decisions": 100, "nonempty": 93, "p95_ms": 14, "max_ms": 20},
                    warnings=[], decision_timeouts=0, exit_code=0)
        probe = dict(full, status="bounded_probe", final_tick=60, utility=None,
                     http={"transport": "http", "decisions": 60, "nonempty": 60, "p95_ms": 11, "max_ms": 18})
        self.assertTrue(is_clean(full))
        self.assertFalse(is_clean(probe))
        self.assertTrue(is_clean(probe, steps=60))
        self.assertFalse(is_clean(dict(full, decision_timeouts=1)))
        self.assertFalse(is_clean(dict(full, warnings=["fallback"])))
        self.assertFalse(is_clean(dict(full, http={"decisions": 0})))
        self.assertFalse(is_clean(dict(full, utility=None)))
        self.assertFalse(is_clean(dict(full, http=dict(full["http"], max_ms=30100))))
        self.assertFalse(is_clean(dict(probe, http=dict(probe["http"], decisions=59)), steps=60))
        self.assertFalse(is_clean(dict(full, mode="team")))
        for patch in (dict(nonempty=101), dict(transport="stdio"), dict(p95_ms=21),
                      dict(max_ms=float("nan")), dict(decisions=95.75)):
            self.assertFalse(is_clean(dict(full, http=dict(full["http"], **patch))))

    def test_service_rehearsals_bound_to_exact_archive_and_counts(self):
        import report
        self.assertTrue(hasattr(report, "validate_soak"))
        row = dict(status="ok", archive_sha256="file", platform="Linux", processes=1, parallel=2,
                   scope="loopback", sessions=4, warnings=0, decisions=240, closed=4,
                   retries=12, matched=252, max_ms=40.0, p95_ms=3.5)
        report.validate_soak(row, "file")
        with self.assertRaises(ValueError):
            report.validate_soak({k: v for k, v in row.items() if k != "status"}, "file")
        for patch in (dict(status="failed"), dict(archive_sha256="other"), dict(scope="public"), dict(closed=3),
                      dict(decisions=252), dict(retries=0), dict(matched=251), dict(max_ms=30000),
                      dict(warnings=1), dict(processes=4), dict(parallel=1), dict(p95_ms=65)):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                report.validate_soak(dict(row, **patch), "file")

    def test_validate_report_against_result_file_and_release_manifest(self):
        from report import read_http
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dst = folder / "http/11/sample/result.json"
            dst.parent.mkdir(parents=True)
            result = dict(scenario="sample", seed=11, final_tick=2, status="completed",
                          task_success=True, utility=0.91, decision_timeouts=0,
                          runtime_sha256="engine", submission_sha256="submission")
            dst.write_text(json.dumps(result), encoding="utf-8")
            meta = dict(source_manifest_sha256="expected", scenarios=["sample"],
                        max_ticks=None, modes=["http"], seeds=[11])
            (folder / "plan.json").write_text(json.dumps(meta), encoding="utf-8")
            line = dict(result, mode="http", result_sha256=hashlib.sha256(dst.read_bytes()).hexdigest(),
                        warnings=[], exit_code=0, http={"transport": "http", "decisions": 2, "nonempty": 2,
                                                      "p95_ms": 5, "max_ms": 5})
            log = dst.with_name("controller.team.stderr.log")
            log.write_text(json.dumps(line["http"]) + "\n", encoding="utf-8")
            (folder / "summary.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
            self.assertEqual(read_http(folder, "expected", steps=None)[0]["utility"], 0.91)
            with self.assertRaises(ValueError):
                read_http(folder, "wrong", steps=None)
            for bad in ("", "policy fallback\n" + json.dumps(line["http"]),
                        json.dumps(dict(line["http"], decisions=1))):
                log.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_http(folder, "expected", steps=None)
            log.write_text(json.dumps(line["http"]), encoding="utf-8")
            (folder / "plan.json").write_text(json.dumps(dict(meta, seeds=[11, 11])), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_http(folder, "expected", steps=None)
            (folder / "plan.json").write_text(json.dumps(meta), encoding="utf-8")
            dst.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_http(folder, "expected", steps=None)

    def test_actual_submission_checksum_beats_legacy_policy_label(self):
        import report
        self.assertTrue(hasattr(report, "verify_submission"))
        from bench import stage
        from build import build
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            build(folder)
            path = stage(folder / "cpu_agent", folder / "submissions/http", "http")
            spec = json.loads(path.read_text("utf-8"))
            code = hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            results = [{"policy": "coordinated", "submission_sha256": code}]
            self.assertEqual(report.verify_submission(folder, folder, results), code)
            with self.assertRaises(ValueError):
                report.verify_submission(folder, folder, [{"submission_sha256": "wrong"}])
            (path.parent / "arena.py").write_text("changed", encoding="utf-8")
            with self.assertRaises(ValueError):
                report.verify_submission(folder, folder, results)

    def test_extra_baselines_are_paired_and_never_silently_incomplete(self):
        import report
        self.assertTrue(hasattr(report, "ie01_comparison"))
        scene = "IE-01-SINGLE-TARGET"
        case = dict(scenario=scene, resource_group="cpu", status="completed",
                    runtime_sha256="engine", final_tick=50, task_success=False,
                    utility=0.1, decision_timeouts=0, submission_sha256="example")
        seeds = [10, 20]
        base = {mode: [dict(case, policy=mode, seed=i, resolved_hash=str(i)) for i in seeds]
                for mode in ("coordinated", "adaptive")}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = []
            for mode in ("greedy", "naive"):
                for seed in seeds:
                    result = dict(case, policy=mode, seed=seed, resolved_hash=str(seed))
                    f = root / mode / str(seed) / scene / "result.json"
                    f.parent.mkdir(parents=True)
                    f.write_text(json.dumps(result), encoding="utf-8")
                    rows.append(dict(result, mode=mode, warnings=[], exit_code=0,
                                     result_sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
            path = root / "summary.jsonl"
            def write(items):
                path.write_text("".join(json.dumps(r) + "\n" for r in items), encoding="utf-8")
            write(rows[:3])
            self.assertEqual(report.ie01_comparison(root, base, partial=True), {})
            with self.assertRaises(ValueError):
                report.ie01_comparison(root, base)
            write(rows[::-1])
            data = report.ie01_comparison(root, base)
            self.assertEqual(set(data), {"adaptive", "coordinated", "greedy", "naive"})
            self.assertEqual(sum(len(g) for g in data.values()), 8)
            for invalid in (rows + rows[:1], [*rows[:3], dict(rows[3], utility=0.9)],
                            [*rows[:3], dict(rows[3], warnings=["policy fallback"])]):
                write(invalid)
                with self.assertRaises(ValueError):
                    report.ie01_comparison(root, base)
            write(rows)
            base["adaptive"][0]["resolved_hash"] = "different"
            with self.assertRaises(ValueError):
                report.ie01_comparison(root, base)

    def test_timeout_evidence_must_agree_with_original_result(self):
        import report
        self.assertTrue(hasattr(report, "check_timeout"))
        native = dict(status="algorithm_failure", utility=0.0, task_success=None,
                      scenario="sample", seed=11, decision_timeouts=1, runtime_sha256="r",
                      error="participant decision timeout", decision_budget_seconds={"act": 1.0},
                      submission_sha256="program", resource_group="cpu", resolved_hash="scene",
                      evaluator_sha256="engine", final_tick=None)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "result.json"
            path.write_text(json.dumps(native), encoding="utf-8")
            row = dict(native, mode="http", utility=None, warnings=[], exit_code=1,
                       result_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            evidence = dict(scenario="sample", seed=11, runtime_sha256="r", decision_tick=33,
                            phase="transport", response_available=False, timeout_seconds=1.0,
                            request={"type": "act", "observation": {"tick": 33}}, error=native["error"])
            for change in ({}, dict(seed=99), dict(phase="other"), dict(response_available=True),
                           dict(decision_tick=34), dict(timeout_seconds=30)):
                data = dict(evidence, **change)
                (path.parent / "participant.failure.json").write_text(json.dumps(data), encoding="utf-8")
                if not change:
                    failed = report.check_timeout(path, row)
                    self.assertEqual(failed["decision_tick"], 33)
                    self.assertEqual(failed["utility"], 0.0)
                    self.assertNotIn("request", failed)
                else:
                    with self.assertRaises(ValueError):
                        report.check_timeout(path, row)

    def test_retries_cannot_replace_a_completed_low_score_or_change_the_case(self):
        import report
        self.assertTrue(hasattr(report, "merge_attempts"))
        ok = dict(scenario="x", seed=1, status="completed", utility=0.1,
                  resolved_hash="scene", runtime_sha256="runtime", evaluator_sha256="referee")
        fail = dict(ok, seed=2, status="algorithm_failure", utility=0.0, decision_tick=2)
        retry = dict(ok, seed=2, utility=0.4)
        initial = [ok, fail]
        groups = {"holdout": initial}
        self.assertEqual(report.merge_attempts(groups, partial=True), [ok])
        with self.assertRaises(ValueError):
            report.merge_attempts(groups)
        for other in (dict(ok, utility=0.8), dict(retry, seed=3), dict(retry, resolved_hash="new"),
                      dict(retry, evaluator_sha256="v2")):
            with self.assertRaises(ValueError):
                report.merge_attempts(dict(groups, retry=[other]))
        runs = dict(groups, retry=[retry])
        self.assertEqual(report.merge_attempts(runs), [ok, retry])
        self.assertEqual(initial[1]["utility"], 0.0)
        with self.assertRaises(ValueError):
            report.merge_attempts(dict(runs, second=[retry]))

    def test_timeout_probe_only_explains_the_original_interruption(self):
        import report
        self.assertTrue(hasattr(report, "validate_probe"))
        error = dict(scenario="sample", seed=20, failure_sha256="failure", result_sha256="result",
                     decision_tick=3, timeout_seconds=1.0)
        data = dict(error, prefix_requests=3, prefix_matched=2, prefix_roundoff=1,
                    batch_nonempty=True, archive_sha256="release", scope="loopback",
                    reply_ms=2.2, handler_ms=1.5, platform="Linux")
        report.validate_probe(data, error, "release", "Linux")
        for changed in (dict(seed=21), dict(result_sha256="other"), dict(decision_tick=10),
                        dict(prefix_matched=0), dict(prefix_requests=5), dict(scope="online"),
                        dict(utility=0.9), dict(platform="Windows"), dict(archive_sha256="old")):
            with self.assertRaises(ValueError):
                report.validate_probe(dict(data, **changed), error, "release", "Linux")

    def test_connect_retries_are_not_counted_as_extra_actions(self):
        import report
        data = dict(status="ok", archive_sha256="a", sessions=2, processes=1,
                    scope="loopback", parallel=2, decisions=120, retries=6, matched=126, closed=2,
                    p95_ms=20.1, max_ms=240, warnings=0, connect_recovery=True,
                    connections=131, connect_retries=1, max_connect_ms=207)
        report.validate_soak(data, "a")
        for patch in (dict(connections=132), dict(connect_retries=-1), dict(connect_retries=99999),
                      dict(connect_recovery=False), dict(max_connect_ms=-1)):
            with self.assertRaises(ValueError):
                report.validate_soak(dict(data, **patch), "a")

    def test_independent_checkout_does_not_inherit_another_machine_failure(self):
        import report
        self.assertTrue(hasattr(report, "rehearsal_note"))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results"
            out.mkdir()
            (out.parent / "docs").mkdir()
            (out.parent / "docs/review.md").write_text("guide")
            self.assertNotIn("超时", report.rehearsal_note(out))
            failure = out / "soak-windows-failed.json"
            failure.write_text(json.dumps(dict(status="failed", error="TimeoutError",
                                               context=["phase=connect after 10 s"])))
            self.assertIn("建连超时", report.rehearsal_note(out))
            self.assertIn(failure.name, report.rehearsal_note(out))

    def test_http_replay_matches_the_final_game_set_and_cannot_replace_a_score(self):
        import report
        self.assertTrue(hasattr(report, "validate_http_replay"))
        game = dict(scenario="a", seed=1, result_sha256="file", http={"decisions": 4})
        item = dict(scenario="a", seed=1, result_sha256="file", requests=4,
                    matched=3, roundoff_only=1, max_payload_delta=1e-13, max_ms=18.1, p95_ms=15.0)
        doc = dict(status="ok", archive_sha256="zip", scope="loopback", processes=1,
                   closed=1, warnings=0, games=[item])
        self.assertEqual(report.validate_http_replay(doc, [game], "zip"), (3, 1))
        for change in (dict(closed=0), dict(archive_sha256="other"), dict(games=[]),
                       dict(games=[dict(item, utility=1)]), dict(games=[dict(item, seed=2)]),
                       dict(games=[dict(item, requests=3)]), dict(games=[dict(item, result_sha256="x")]),
                       dict(games=[dict(item, max_payload_delta=1e-3)]), dict(status="failed")):
            with self.assertRaises(ValueError):
                report.validate_http_replay(dict(doc, **change), [game], "zip")


if __name__ == "__main__":
    unittest.main()
