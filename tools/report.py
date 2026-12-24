"""Validate the offline evidence and keep reference, smoke and fresh games separate."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from build import COMMIT, ROOT, digest


def read_json(path):
    return json.loads(path.read_text("utf-8"))


def read_lines(path):
    return [json.loads(s) for s in path.read_text("utf-8").splitlines() if s.strip()]


def platform_summary(reference, other):
    if reference.keys() != other.keys() or not other:
        raise ValueError("cross-platform replay set differs")
    for case, row in other.items():
        source = reference[case]
        if (not row["clean"] or row["warnings"] or row["other_differences"]
                or row["matched"] + row["roundoff_only"] != row["requests"]
                or not 0 <= row["max_payload_delta"] <= 1e-9
                or any(row[k] != source[k] for k in ("source_manifest_sha256", "trace_sha256", "requests"))):
            raise ValueError("semantic or provenance difference in platform replay")
    return (sum(r["matched"] for r in other.values()),
            sum(r["roundoff_only"] for r in other.values()),
            max(r["max_payload_delta"] for r in other.values()))


def validate_soak(row, archive):
    if row.get("status") != "ok":
        raise ValueError("incomplete or failed local HTTP rehearsal")
    sessions = row["sessions"]
    if (row["archive_sha256"] != archive or row["scope"] != "loopback"
            or row["processes"] != 1 or row["parallel"] != 2 or row["warnings"]
            or sessions < 2 or sessions % 2 or row["closed"] != sessions
            or row["decisions"] != 60 * sessions or row["retries"] != 3 * sessions
            or row["matched"] != 63 * sessions or not 0 < row["p95_ms"] <= row["max_ms"] < 30000):
        raise ValueError("invalid local HTTP rehearsal")
    if "connect_recovery" in row:
        expected = row["matched"] + sessions + sessions // 2 + 2
        bound = 2 * expected if row["connect_recovery"] else 0
        if (row["connections"] != expected or not 0 <= row["connect_retries"] <= bound
                or not 0 <= row["max_connect_ms"] < 30000):
            raise ValueError("connection counters do not match requests")


def index(rows):
    lookup = {(r["scenario"], r["seed"]): r for r in rows}
    if len(rows) != len(lookup):
        raise ValueError("duplicate scenario and seed")
    return lookup


def compare(a, b):
    left, right = index(a), index(b)
    if not left or left.keys() != right.keys():
        raise ValueError("missing paired game")
    changes = []
    for k in left:
        x, y = left[k], right[k]
        if (any(r["status"] != "completed" or r["decision_timeouts"]
                or type(r["utility"]) not in (float, int) or not math.isfinite(r["utility"])
                or not isinstance(r["task_success"], bool) for r in (x, y))
                or x["runtime_sha256"] != y["runtime_sha256"]
                or x.get("evaluator_sha256") != y.get("evaluator_sha256")
                or x["resolved_hash"] != y["resolved_hash"]):
            raise ValueError("cannot compare different or incomplete games")
        changes.append(x["utility"] - y["utility"])
    return sum(d > 0 for d in changes), changes.count(0), sum(d < 0 for d in changes)


def is_clean(r, steps=None):
    h = r.get("http", {})
    count = h.get("decisions", 0)
    nonempty = h.get("nonempty")
    if (r.get("mode") != "http" or h.get("transport") != "http"
            or r.get("exit_code") != 0 or r.get("decision_timeouts") != 0 or r.get("warnings") != []
            or type(count) is not int or not 0 < count <= r.get("final_tick", 0)
            or type(nonempty) is not int or not 0 <= nonempty <= count
            or not 0 <= h.get("p95_ms", -1) <= h.get("max_ms", math.inf) < 30000):
        return False
    if steps:
        return (r["status"] == "bounded_probe" and r["utility"] is None
                and count == steps == r["final_tick"] and h.get("nonempty") == steps)
    return (r["status"] == "completed" and isinstance(r["task_success"], bool)
            and type(r["utility"]) in (float, int) and math.isfinite(r["utility"]))


def check_result(path, row):
    raw = path.read_bytes()
    if digest(raw) != row["result_sha256"]:
        raise ValueError(f"result SHA-256 mismatch at {path}")
    native = json.loads(raw)
    for field in ("scenario", "seed", "final_tick", "task_success", "utility", "status",
                  "decision_timeouts", "runtime_sha256", "submission_sha256"):
        if native.get(field) != row.get(field):
            raise ValueError(f"summary differs in {field} at {path}")
    return dict(native, result_sha256=row["result_sha256"])


def ie01_comparison(folder, reference, partial=False):
    """Pair all four baselines on the same two IE-01 games, without double-counting."""
    scene = "IE-01-SINGLE-TARGET"
    cases = {mode: [r for r in reference[mode] if r["scenario"] == scene]
             for mode in ("coordinated", "adaptive")}
    base = cases["adaptive"]
    if len(base) != 2:
        raise ValueError("need both IE-01 reference seeds")
    compare(base, cases["coordinated"])
    extra = ("greedy", "naive")
    expected = {(mode, row["seed"]) for row in base for mode in extra}
    cases.update({k: [] for k in extra})
    for line in read_lines(folder / "summary.jsonl"):
        mode, seed = line["mode"], line["seed"]
        if ((mode, seed) not in expected or line["scenario"] != scene
                or line["warnings"] or line["exit_code"]):
            raise ValueError("unexpected, duplicate or failed IE-01 run")
        expected.remove((mode, seed))
        native = check_result(folder / mode / str(seed) / scene / "result.json", line)
        if native["policy"] != mode or native["resource_group"] != "cpu":
            raise ValueError("unexpected IE-01 reference policy")
        cases[mode].append(native)
    if partial and expected:
        return {}
    for mode in extra:
        compare(base, cases[mode])
    return cases


def read_http(folder, manifest, steps, allow_partial=False, *, record_timeouts=False):
    plan = read_json(folder / "plan.json")
    if (plan["modes"] != ["http"] or plan["source_manifest_sha256"] != manifest
            or plan["max_ticks"] != steps):
        raise ValueError(f"unexpected test plan or release at {folder}")
    rows = read_lines(folder / "summary.jsonl")
    expected = {(s, i) for s in plan["scenarios"] for i in plan["seeds"]}
    actual = set(index(rows))
    if (not expected or len(expected) != len(plan["scenarios"]) * len(plan["seeds"])
            or not actual <= expected or (not allow_partial and expected != actual)):
        raise ValueError(f"incomplete or unexpected games at {folder}")
    for number, r in enumerate(rows):
        path = folder / "http" / str(r["seed"]) / r["scenario"] / "result.json"
        if record_timeouts and steps is None and r["status"] == "algorithm_failure":
            rows[number] = check_timeout(path, r)
            continue
        if not is_clean(r, steps):
            raise ValueError(f'failed run: {r["scenario"]} {r["seed"]}')
        native = check_result(path, r)
        for field in ("resolved_hash", "evaluator_sha256"):
            r[field] = native.get(field)
        messages = [line for log in path.parent.glob("*.stderr.log")
                    for line in log.read_text("utf-8").splitlines() if line.strip()]
        if len(messages) != 1 or json.loads(messages[0]) != r["http"]:
            raise ValueError(f"missing or inconsistent local HTTP diagnostics at {path}")
    return rows


def verify_submission(run_dir, release, rows):
    folder = run_dir / "submissions/http"
    spec = read_json(folder / "submission.json")
    checksum = digest(json.dumps(spec, sort_keys=True, separators=(",", ":")).encode())
    if (spec.get("resource_group") != "cpu" or spec.get("protocol") != "openmd-competition@0.1"
            or spec["entrypoint"][-1].replace("\\", "/").rsplit("/", 1)[-1] != "loopback.py"
            or any(r["submission_sha256"] != checksum for r in rows)):
        raise ValueError("actual submission differs from the HTTP test manifest")
    source = release / "cpu_agent"
    expected = {rel: sha for sha, rel in (line.split("  ", 1) for line in
                (source / "SHA256SUMS").read_text("utf-8").splitlines())
                if rel.endswith(".py") and rel != "selftest.py"}
    expected["loopback.py"] = digest((ROOT / "tools/loopback.py").read_bytes())
    if spec["artifacts"] != expected:
        raise ValueError("tested artifact set differs from release")
    for name, sha in expected.items():
        if digest((folder / name).read_bytes()) != sha:
            raise ValueError(f"staged file changed: {name}")
    return checksum


def release_evidence(folder, checks):
    archive = folder / "yijingbei-cpu.zip"
    file_hash = digest(archive.read_bytes())
    if (file_hash != checks["archive_sha256"] or
            file_hash != (folder / "yijingbei-cpu.zip.sha256").read_text("ascii").split()[0]):
        raise ValueError("release checksum changed")
    with ZipFile(archive) as z:
        if z.testzip() is not None or any(z.read(name) != (folder / name).read_bytes()
                                         for name in z.namelist()):
            raise ValueError("deployed files differ from zip")
    if not checks["checks"] or not all(c["matched"] == 60 and c["status"] == "ok"
                                      for c in checks["checks"]):
        raise ValueError("failed clean interpreter test")
    return file_hash, digest((folder / "cpu_agent/SHA256SUMS").read_bytes())


def read_control(folder, fresh, official_submission, partial=False):
    """Check the independently selected default on the frozen service's new seeds."""
    plan = read_json(folder / "plan.json")
    expected = index(fresh)
    scheduled = {(s, i) for s in plan["scenarios"] for i in plan["seeds"]}
    if (not expected or plan["modes"] != ["coordinated"] or plan["max_ticks"] is not None
            or scheduled != expected.keys()
            or len(scheduled) != len(plan["scenarios"]) * len(plan["seeds"])):
        raise ValueError("control plan differs from deployed games")
    cases = []
    for line in read_lines(folder / "summary.jsonl"):
        scene, seed = line["scenario"], line["seed"]
        if ((scene, seed) not in scheduled or line["mode"] != "coordinated"
                or line["exit_code"] or line["warnings"]):
            raise ValueError("unexpected, duplicate or failed control")
        scheduled.remove((scene, seed))
        native = check_result(folder / "coordinated" / str(seed) / scene / "result.json", line)
        if (native["policy"] != "coordinated" or native["resource_group"] != "cpu"
                or native["submission_sha256"] != official_submission):
            raise ValueError("control is not the selected official baseline")
        cases.append(native)
    if scheduled and not partial:
        raise ValueError("missing control games")
    if cases:
        compare([expected[key] for key in index(cases)], cases)
    return cases


def check_timeout(path, row):
    """An interrupted run is a zero in the original trial, never a completed game."""
    evidence = path.with_name("participant.failure.json")
    record = read_json(evidence)
    native = check_result(path, dict(row, utility=0.0))
    tick = record["decision_tick"]
    if (row["mode"] != "http" or row["exit_code"] != 1 or row["warnings"] or row.get("http")
            or row["utility"] is not None or native["resource_group"] != "cpu"
            or native["status"] != "algorithm_failure" or native["decision_timeouts"] != 1
            or native["error"] != "participant decision timeout" or row["error"] != native["error"]
            or any(record[k] != native[k] for k in ("scenario", "seed", "runtime_sha256", "error"))
            or record["phase"] != "transport" or record["response_available"] is not False
            or record["request"]["type"] != "act" or tick != record["request"]["observation"]["tick"]
            or record["timeout_seconds"] != native["decision_budget_seconds"]["act"]
            or any(p.read_bytes().strip() for p in path.parent.glob("*.stderr.log"))):
        raise ValueError("unverified interruption")
    return dict(row, decision_tick=tick, utility=native["utility"], resolved_hash=native["resolved_hash"],
                evaluator_sha256=native["evaluator_sha256"], timeout_seconds=record["timeout_seconds"],
                failure_sha256=digest(evidence.read_bytes()))


def merge_attempts(groups, partial=False):
    """Preserve original scores. Retest interruptions only, with identical game settings."""
    original = index(groups["holdout"])
    accepted = {}
    for name, entries in groups.items():
        for key, row in index(entries).items():
            if key not in original or key in accepted or any(
                    row[k] != original[key][k] for k in ("runtime_sha256", "resolved_hash", "evaluator_sha256")):
                raise ValueError("unscheduled retry or different game conditions")
            if row["status"] == "completed":
                accepted[key] = row
            elif (row["status"] != "algorithm_failure" or row.get("decision_tick") is None
                  or row["utility"] != 0):
                raise ValueError(f"unverified result in {name}")
    if not partial and original.keys() != accepted.keys():
        raise ValueError("unresolved interrupted game")
    return list(accepted.values())


def validate_probe(row, original, archive, system):
    if (row["platform"] != system or row["scope"] != "loopback" or "utility" in row
            or row["archive_sha256"] != archive or row["prefix_requests"] != row["decision_tick"]
            or row["prefix_requests"] != row["prefix_matched"] + row["prefix_roundoff"]
            or not 0 <= row["handler_ms"] <= row["reply_ms"] + 0.01
            or not math.isfinite(row["reply_ms"]) or not isinstance(row["batch_nonempty"], bool)
            or any(row[k] != original[k] for k in ("scenario", "seed", "failure_sha256",
                                                     "result_sha256", "decision_tick", "timeout_seconds"))):
        raise ValueError("probe differs from the failed attempt")


def interruption_notes(out, failures, fresh, archive):
    notes = ["## 超时与同条件补测", "",
             "首轮的中断记录保留在逐局数据中，按本地裁判原始效用计为零。"
             "仅对未完成的组合进行补测，使用同一部署包、原场景、原种子和原时间限制。"
             "结果按每组首次成功结算汇总，完整结算均分不反映首次超时损失。", "",
             "| 场景 | 种子 | 超时拍号 | 本地时限（秒） | 后续完整结算分 |",
             "| --- | ---: | ---: | ---: | ---: |"]
    lookup = index(fresh)
    for row in failures:
        scene, seed = row["scenario"], row["seed"]
        game = lookup.get((scene, seed))
        score = f'{game["utility"]:.4f}' if game else "待补测"
        notes.append(f"| {short(scene)} | {seed} | {row['decision_tick']} | "
                     f"{row['timeout_seconds']:.1f} | {score} |")
    notes.extend(["", "本地裁判的时限包含进程通信和 HTTP 往返。"
                  "下方复核只将超时前已接收的请求按原顺序送入独立服务，恢复会话后重放当拍请求。"
                  "处理时间来自服务日志，往返时间还包含本机通信。回放不计分，也不能单独判定最初超时原因。", "",
                  "| 系统 | 场景 | 种子 | 拍号 | 历史严格一致 / 仅浮点差异 | 服务处理（毫秒） | 本机往返（毫秒） | 有动作 |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |"])
    originals = {f["result_sha256"]: f for f in failures}
    for system in ("Windows", "Linux"):
        path = out / ("timeout-" + system.lower() + ".jsonl")
        if not path.is_file():
            continue
        seen = set()
        for row in read_lines(path):
            key = row["result_sha256"]
            if key in seen or key not in originals:
                raise ValueError("unrelated or repeated timeout probe")
            validate_probe(row, originals[key], archive, system)
            seen.add(key)
            notes.append(f"| [{system}]({path.name}) | {short(row['scenario'])} | {row['seed']} | "
                         f"{row['decision_tick']} | {row['prefix_matched']} / {row['prefix_roundoff']} | "
                         f"{row['handler_ms']:.2f} | {row['reply_ms']:.3f} | "
                         f"{'是' if row['batch_nonempty'] else '否'} |")
    return notes + [""]


def short(scene):
    return "-".join(scene.split("-")[:2])


def write_table(path, groups):
    columns = ["group", "scenario", "seed", "status", "final_tick", "task_success", "utility",
               "decision_timeouts", "algorithm_seconds", "elapsed_wall_seconds", "decisions",
               "nonempty", "p95_ms", "max_ms", "runtime_sha256", "result_sha256",
               "resolved_hash", "evaluator_sha256", "submission_sha256",
               "decision_tick", "timeout_seconds", "failure_sha256"]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, columns, extrasaction="ignore")
        writer.writeheader()
        for group, cases in groups.items():
            for row in sorted(cases, key=lambda r: (r["scenario"], r["seed"])):
                writer.writerow(dict(row, group=group, **row.get("http", {})))


def rehearsal_note(out):
    note = "表中只列成功完成的连续服务测试。"
    failure = out / "soak-windows-failed.json"
    if failure.is_file():
        diagnostic = read_json(failure)
        if diagnostic.get("status") != "failed":
            raise ValueError("expected separate failure evidence")
        dial = (diagnostic.get("error") == "TimeoutError" and any(
            item.startswith("phase=connect ") for item in diagnostic.get("context", [])))
        reason = "本机建连超时" if dial else "连续测试中断"
        note += f"另有 Windows [失败记录]({failure.name})，显示{reason}。"
    if (out.parent / "docs/review.md").is_file():
        note += "参阅[交付复核记录](../docs/review.md)。"
    return note


def deployment_runs(data, release, manifest, partial=False):
    attempts, submission_ids = {}, {}
    for folder in [data / "holdout", *sorted(data.glob("holdout-retry-*"))]:
        if not folder.is_dir():
            continue
        items = read_http(folder, manifest, None, allow_partial=partial, record_timeouts=True)
        for item in items:
            item["run_folder"] = folder.name
        submission_ids[folder.name] = verify_submission(folder, release, items)
        attempts[folder.name] = items
    return attempts, submission_ids, merge_attempts(attempts, partial)


def validate_http_replay(document, fresh, archive):
    if (document.get("status") != "ok" or document["archive_sha256"] != archive
            or document["scope"] != "loopback" or document["processes"] != 1
            or document["closed"] != len(fresh) or document["warnings"]):
        raise ValueError("invalid HTTP replay evidence")
    ref = index(fresh)
    games = index(document["games"])
    if not games or games.keys() != ref.keys():
        raise ValueError("HTTP replay games differ")
    for key, row in games.items():
        if ("utility" in row or row["result_sha256"] != ref[key]["result_sha256"]
                or row["requests"] != ref[key]["http"]["decisions"]
                or row["matched"] + row["roundoff_only"] != row["requests"]
                or min(row["matched"], row["roundoff_only"]) < 0
                or not 0 <= row["max_payload_delta"] <= 1e-9
                or not 0 <= row["p95_ms"] <= row["max_ms"] < 30000):
            raise ValueError("HTTP replay difference or unverified timing")
    return sum(r["matched"] for r in games.values()), sum(r["roundoff_only"] for r in games.values())


def build_report(data, out, release, partial=False):
    tests = read_json(out / "pack-check.json")
    archive, manifest = release_evidence(release, tests)
    reference = {}
    for mode in ("coordinated", "adaptive"):
        cases = []
        for path in sorted((data / "reference" / mode).glob("*/*/result.json")):
            row = read_json(path)
            if row.get("policy") != mode or row.get("resource_group") != "cpu":
                raise ValueError(f"unexpected reference policy at {path}")
            cases.append(dict(row, result_sha256=digest(path.read_bytes())))
        reference[mode] = cases
    default, adaptive = reference["coordinated"], reference["adaptive"]
    higher, equal, lower = compare(adaptive, default)
    extras = data / "extra-ie01"
    ie01 = ie01_comparison(extras, reference, partial) if extras.is_dir() else {}
    baseline = index(adaptive)
    replays = index(read_lines(out / "replay.jsonl"))
    if (baseline.keys() != replays.keys()
            or any(not r["ok"] or r["trace_sha256"] != baseline[k]["trace_sha256"]
                   or r["matched"] != r["requests"] or r["source_manifest_sha256"] != manifest
                   for k, r in replays.items())):
        raise ValueError("replay check failed or missing")
    smoke = read_http(data / "smoke-rc1", manifest, 60)
    smoke_id = verify_submission(data / "smoke-rc1", release, smoke)
    attempts, submission_ids, fresh = deployment_runs(data, release, manifest, partial)
    initial = attempts["holdout"]
    failures = [r for group in attempts.values() for r in group if r["status"] != "completed"]
    plan = read_json(data / "holdout/plan.json")
    scenes, seeds = plan["scenarios"], plan["seeds"]
    reference_seeds = sorted({r["seed"] for r in adaptive})
    if (len(reference_seeds) != 2 or len(seeds) != 2 or len(scenes) != 6
            or set(reference_seeds) & set(seeds)
            or set(index(adaptive)) != {(s, n) for s in scenes for n in reference_seeds}
            or set(scenes) != {r["scenario"] for r in smoke} or len(smoke) != len(scenes)
            or len({r["runtime_sha256"] for r in [*adaptive, *smoke, *fresh, *initial]}) != 1):
        raise ValueError("inconsistent test matrix")
    official_ids = {row["submission_sha256"] for row in default}
    if len(official_ids) != 1:
        raise ValueError("multiple default submissions")
    control = []
    if (data / "control/plan.json").exists():
        control = read_control(data / "control", fresh, official_ids.pop(), partial=partial)

    def avg(records):
        return f'{mean(r["utility"] for r in records):.4f}' if records else "—"

    def subset(records, scene):
        return [r for r in records if r["scenario"] == scene]

    def score(records, scene, seed):
        found = index(records).get((scene, seed))
        if found is None:
            return "—"
        return f'{found["utility"]:.4f}' + (" ✓" if found["task_success"] else "")

    def duration(records):
        return f'{max(r["http"]["max_ms"] for r in records):.1f}' if records else "—"

    requests = sum(r["http"]["decisions"] for r in fresh)
    matches = sum(r["matched"] for r in replays.values())
    success = sum(r["task_success"] for r in fresh)
    lines = ["# 弈境杯主赛道 · 本地验证", "",
             "以下结果来自本机的官方公开仿真。官网连通性、Delta 实机时延和线上成绩均未验证。", "",
             "## 发布包在新种子上的完整对局", "",
             f"首次尝试已结束 **{len(initial)}/12** 局。其中 **{sum(r['status'] != 'completed' for r in initial)}** 局超时。"
             f"按本地裁判原始结果计入超时零分，首次尝试平均效用为 **{avg(initial)}**。", "",
             f"含补测在内，已完整结算 **{len(fresh)}/12** 组，任务达成 **{success}/{len(fresh)}**，"
             f"完整结算均分 **{avg(fresh)}**。下表只列正常结算的场次，"
             f"共记录 **{requests:,}** 次 HTTP 决策，无回退警告。", "",
             "✓ 表示引擎确认任务达成。分数为 0 到 1 的效用值。对局正常结算时也可能未达到任务要求。", "",
             f"| 公开场景 | {seeds[0]} | {seeds[1]} | 均分 | 最长 HTTP 耗时（毫秒） |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for scene in scenes:
        games = subset(fresh, scene)
        lines.append(f"| {short(scene)} | {score(fresh, scene, seeds[0])} | "
                     f"{score(fresh, scene, seeds[1])} | {avg(games)} | {duration(games)} |")
    lines.extend(["", "官方评测器通过本地桥接程序调用解压包的 HTTP 接口。响应耗时包括本机通信，"
                  "不含 Delta 公网延迟。回合结算阶段可能停止请求，因此决策次数可以少于总步数。", ""])
    if failures:
        lines.extend(interruption_notes(out, failures, fresh, archive))
    if (out / "http-replay.json").is_file():
        replay = read_json(out / "http-replay.json")
        exact, floating = validate_http_replay(replay, fresh, archive)
        cpus = replay.get("cpu_affinity_count")
        environment = f"{replay['platform']} · Python {replay['python']}"
        if cpus:
            environment += f" · 进程可用 {cpus} 个逻辑 CPU"
        high = max(g["max_ms"] for g in replay["games"])
        delta = max(g["max_payload_delta"] for g in replay["games"])
        lines.extend(["## 同一服务进程的完整 HTTP 回放", "", environment, "",
                      f"同一份 CPU 压缩包解压后用单个服务进程连续处理 {len(fresh)} 局，"
                      f"收到 {replay['closed']} 次关局确认。共 {exact + floating:,} 次回复，"
                      f"{exact:,} 次逐字段相同，{floating:,} 次仅为连续数值末位差异，"
                      f"最大绝对差 {delta:.3g}。最长本机往返 {high:.2f} 毫秒。", "",
                      "本次使用已记录的选手请求，按顺序重放每局并在局间清理状态。"
                      "不重新推进仿真，也不产生新成绩。[逐局 HTTP 复核](http-replay.json)", ""])
    if control:
        deployed = index(fresh)
        paired = [deployed[key] for key in index(control)]
        up, tie, down = compare(paired, control)
        lines.extend(["## 新种子配对复核", "",
                      "发布包确定后，再用同样的场景与种子运行官方默认策略 coordinated。"
                      f"已完成 {len(control)}/12 对。以完整结算结果配对，发布包在 {up} 对效用更高，"
                      f"{tie} 对持平，{down} 对更低。", "",
                      f"若将首次尝试的超时按原始零分计入，同一批配对中首次均分为 "
                      f"{avg([index(initial)[k] for k in index(control)])}，默认策略为 {avg(control)}。", "",
                      "| 公开场景 | 配对数 | 默认均分 | 发布包均分 | 平均差值 | 任务达成（默认 / 发布包） |",
                      "| --- | ---: | ---: | ---: | ---: | ---: |"])
        for scene in scenes + [None]:
            a = subset(paired, scene) if scene else paired
            b = subset(control, scene) if scene else control
            if not a:
                continue
            diff = mean(r["utility"] for r in a) - mean(r["utility"] for r in b)
            lines.append(f'| {short(scene) if scene else "全部"} | {len(a)} | {avg(b)} | {avg(a)} | '
                         f'{diff:+.4f} | {sum(r["task_success"] for r in b)} / '
                         f'{sum(r["task_success"] for r in a)} |')
        lines.append("")
    lines.extend(["## 选版对照", "",
                  f"选版使用 {reference_seeds[0]} 和 {reference_seeds[1]}。每组匹配同一场景、种子和仿真配置。"
                  f"相对默认策略，adaptive 在 {higher} 组分数更高、{equal} 组持平、{lower} 组更低。"
                  "新种子的结果单独列出，避免跨种子比较得出错误结论。", "",
                  "| 公开场景 | coordinated 均分 | adaptive 均分 | 同种子均差 |",
                  "| --- | ---: | ---: | ---: |"])
    for scene in scenes + [None]:
        a = subset(adaptive, scene) if scene else adaptive
        b = subset(default, scene) if scene else default
        delta = mean(r["utility"] for r in a) - mean(r["utility"] for r in b)
        lines.append(f'| {short(scene) if scene else "全部"} | {avg(b)} | {avg(a)} | {delta:+.4f} |')
    lines.extend(["", f"coordinated 达成 {sum(r['task_success'] for r in default)}/{len(default)} 局任务，"
                  f"adaptive 达成 {sum(r['task_success'] for r in adaptive)}/{len(adaptive)} 局任务。"
                  "选用 adaptive 的依据是同种子平均效用。"])
    if ie01:
        lines.extend(["", "### IE-01 官方基线补测", "",
                      "在同一批选版种子上加跑 greedy 和 naive，复用上表 IE-01 的两组结果。"
                      "下表共 8 局，其中新增 4 局，均不纳入新种子验证。", "",
                      f"| 官方基线 | {reference_seeds[0]} | {reference_seeds[1]} | 均分 | 任务达成 |",
                      "| --- | ---: | ---: | ---: | ---: |"])
        for mode, cases in ie01.items():
            scene = cases[0]["scenario"]
            values = [score(cases, scene, seed) for seed in reference_seeds]
            lines.append(f"| {mode} | {values[0]} | {values[1]} | {avg(cases)} | "
                         f"{sum(r['task_success'] for r in cases)}/2 |")
        lines.extend(["", "[IE-01 四组逐局数据](extra-ie01.csv)"])
    versions = "、".join(c["version"].split()[-1] for c in tests["checks"])
    lines.extend(["", "## 接口与复现", "",
                  f"- 六场各跑 60 步，共 {sum(r['http']['decisions'] for r in smoke)} 次本地 HTTP 决策，"
                  f"均有动作，最长 {duration(smoke)} 毫秒。检查在指定步数结束，不计分。",
                  f"- 将 12 局 adaptive 轨迹中的选手请求单独送入部署包，共 {matches:,} 次输出与原记录一致。回放不增加计分局数。",
                  f"- 在 {tests['platform']} 独立目录下禁用第三方包，用 Python {versions} 分别运行了 60 步自检。",
                  "- 每场仅有两个新种子。样本有限，无法据此预测隐藏场景、线上排名或正式权重。", "",
                  f"[逐局数据](matches.csv) · [回放校验](replay.jsonl) · [解压验证](pack-check.json) · "
                  f"[官方示例版本](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/{COMMIT})", "",
                  "## 怎样确认实际运行的程序", "",
                  "官方工具的 policy 字段记录命令行模式，自定义提交也可能保留默认值 coordinated。"
                  "本报告核对了每场返回的 submission_sha256、提交清单、HTTP 桥接程序和发布包内的选手文件。"
                  "测试仅通过本机回环连接，程序只接收选手请求。", "",
                  f"- 部署包 SHA-256 为 `{archive}`。",
                  f"- 60 步检查的提交摘要为 `{smoke_id}`。",
                  *[f"- {name} 的提交摘要为 `{code}`。" for name, code in submission_ids.items()], ""])
    if (out / "linux-differences.jsonl").is_file():
        linux_checks = read_json(out / "pack-linux.json")
        release_evidence(release, linux_checks)
        identical, near, peak = platform_summary(replays, index(read_lines(out / "linux-differences.jsonl")))
        linux_version = linux_checks["checks"][0]["version"]
        lines.extend([f"## {tests['platform']} 与 Linux 复核", "",
                      f"Linux 环境使用 {linux_version}，解压包的 60 步 HTTP 自检通过。"
                      f"在相同的 {matches:,} 个记录请求中，{identical:,} 个回复逐字段相同，"
                      f"{near:,} 个仅连续数值末位不同，最大绝对差为 {peak:.3g}。"
                      "动作类型、顺序、对象、编号和步数均一致。", "",
                      "严格相同的计数保留原值。另以绝对差不超过 1e-9 统计角度、速度和高度的浮点偏差。"
                      "这是固定请求下的比较，未在 Linux 重跑整套仿真。", "",
                      "[Linux 自检](pack-linux.json) · [逐局差异](linux-differences.jsonl)", ""])
    rehearsals = [out / name for name in ("soak-linux.json", "soak-windows.json", "soak-recovery.json")
                  if (out / name).is_file()]
    if rehearsals:
        lines.extend(["## 单进程连续服务", "",
                      "解压同一份发布包，启动独立服务进程。每轮并发运行两个 IE-01 会话，"
                      "每个会话回放 60 拍并重复请求第 0、1 和 59 拍，最后按会话关闭。"
                      "下表只统计决策与重试耗时，不参与计分。", "",
                      "| 系统 | 已关闭会话 | 决策 | 重复请求 | 发送前重连 | 匹配回复 | P95 毫秒 | 最长毫秒 |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for path in rehearsals:
            row = read_json(path)
            validate_soak(row, archive)
            label = " · 允许重连" if row.get("connect_recovery") else ""
            lines.append(f"| [{row['platform']} · Python {row['python']}{label}]({path.name}) | "
                         f"{row['closed']} | {row['decisions']:,} | {row['retries']} | "
                         f"{row.get('connect_retries', 0)} | "
                         f"{row['matched']:,} | {row['p95_ms']:.2f} | {row['max_ms']:.2f} |")
        lines.append("")
        lines.extend([rehearsal_note(out), ""])
    if partial and len(fresh) < 12:
        lines.insert(2, "**测试仍在进行。** 破折号表示该对局尚无结算结果。\n")
    elif partial and (data / "control/plan.json").exists() and len(control) < len(fresh):
        lines.insert(2, "**发布包已完成 12 局，默认策略的配对复核仍在进行。**\n")
    if ie01:
        write_table(out / "extra-ie01.csv", ie01)
    write_table(out / "matches.csv", {**reference, "smoke": smoke, **attempts, "control": control})
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(out / "report.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / ".runtime")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--partial", action="store_true", help="allow unfinished holdout matrix")
    args = parser.parse_args()
    build_report(args.data, args.output, args.release, args.partial)
