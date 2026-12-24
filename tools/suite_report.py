"""Verify the nine-scenario release independently of the earlier paired experiment."""
import argparse
from pathlib import Path
from statistics import mean

from build import ROOT
from report import (deployment_runs, read_http, read_json, release_evidence, short,
                    validate_http_replay, verify_submission, write_table)

REVISION = "7151075cd61d047b7a528d47d562cb4dd841d527"
SUITE_HASH = "562f64efcf2b52bb89905388ec59dc80cb4377afbb88b7b0b69c9aa96b0b5e6a"
RUNNER_HASH = "112dfc73083442d9a2da791a9ac3a50e5759c91f79a3bae9122b3ce5fc128052"
RUNTIME_HASH = "5a77846ef877f4cca285c9a87efbe7b7e778b69b09d8ece64069c8ea88298202"
ADDED = ("IE-02-DUAL-THREAT", "IE-03-SURFACE-RAID", "IE-S1-FEINT")
RETURNING = ("IE-01-SINGLE-TARGET", "IE-05-MULTI-AXIS", "IE-13-DEEP-STRIKE",
             "IE-S2-LURE", "IE-S10-TWO-AXIS", "IE-15-BUOY-IDENTIFICATION")


def validate_plan(plan, scenes, seeds, limit):
    if (plan["suite_sha256"] != SUITE_HASH or plan["runner_sha256"] != RUNNER_HASH
            or plan["modes"] != ["http"] or plan["max_ticks"] != limit
            or sorted(plan["scenarios"]) != sorted(scenes) or sorted(plan["seeds"]) != sorted(seeds)):
        raise ValueError("wrong suite, seeds, transport or horizon")


def check_conditions(smoke, outcomes):
    probes = {r["scenario"]: r for r in smoke}
    if len(probes) != len(smoke) or any(r["runtime_sha256"] != RUNTIME_HASH for r in smoke):
        raise ValueError("duplicate scene or different runtime in connectivity checks")
    for row in outcomes:
        source = probes.get(row["scenario"])
        if not source or any(not row.get(k) or row[k] != source[k] for k in
                             ("resolved_hash", "runtime_sha256", "evaluator_sha256")):
            raise ValueError("unmatched suite conditions")


def score_row(label, first, complete, scheduled):
    def average(rows):
        return f'{mean(r["utility"] for r in rows):.4f}' if rows else "—"

    achieved = f'{sum(r["task_success"] for r in complete)}/{len(complete)}' if complete else "—"
    lost = sum(r["status"] != "completed" for r in first)
    return (f"| {label} | {len(first)}/{scheduled} | {lost} | {average(first)} | "
            f"{len(complete)}/{scheduled} | {average(complete)} | {achieved} |")


def build(data, out, release, partial=False):
    archive, manifest = release_evidence(release, read_json(out / "pack-check.json"))
    folder = data / "nine-smoke"
    plan = read_json(folder / "plan.json")
    if len(plan["seeds"]) != 1:
        raise ValueError("one connectivity seed required")
    validate_plan(plan, ADDED + RETURNING, plan["seeds"], 60)
    smoke = read_http(folder, manifest, 60)
    smoke_id = verify_submission(folder, release, smoke)
    check_conditions(smoke, [])
    submissions = {"nine-smoke": smoke_id}
    groups = {"nine-smoke": smoke}
    first, complete, failures, platform = [], [], [], []
    seeds = None
    for name, scenes in (("nine-added", ADDED), ("nine-returning", RETURNING)):
        base = data / name
        if not (base / "holdout/plan.json").is_file():
            if partial:
                continue
            raise ValueError(f"missing run {name}")
        trial = read_json(base / "holdout/plan.json")
        if seeds is None:
            seeds = trial["seeds"]
        if len(set(seeds)) != 2 or set(seeds) & set(plan["seeds"]):
            raise ValueError("need two full-match seeds separate from smoke")
        validate_plan(trial, scenes, seeds, None)
        attempts, ids, done = deployment_runs(base, release, manifest, partial)
        for label, records in attempts.items():
            retry = read_json(base / label / "plan.json")
            if not set(retry["scenarios"]) <= set(scenes) or not set(retry["seeds"]) <= set(seeds):
                raise ValueError("unplanned retry")
            validate_plan(retry, retry["scenarios"], retry["seeds"], None)
            check_conditions(smoke, records)
            groups[name + "/" + label] = records
            submissions[name + "/" + label] = ids[label]
            failures.extend(r for r in records if r["status"] != "completed")
        first.extend(attempts["holdout"])
        complete.extend(done)
        path = out / (name + "-http.json")
        if path.is_file():
            proof = read_json(path)
            exact, near = validate_http_replay(proof, done, archive)
            peak = max(r["max_ms"] for r in proof["games"])
            platform.append(f"- [{'新增三场' if name == 'nine-added' else '原有六场'}]({path.name})"
                            f"在 {proof['platform']} 完成 {len(done)} 局回放。{exact:,} 次回复完全一致，"
                            f"{near:,} 次仅浮点尾数变化，最长本机往返 {peak:.2f} 毫秒。")
    if not partial and (len(complete) != 18 or len(first) != 18):
        raise ValueError("incomplete nine-scenario run")
    lines = ["# 弈境杯主赛道 · 九场景验证", "",
             f"采用[组委会 12 月 24 日版本](https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/{REVISION})。"
             "本版新增 IE-02、IE-03 和 IE-S1，目录、运行时与场景配置摘要已变更。"
             "本报告独立计算，不将早期六场景对照计入当前均分。", "",
             "## 本机联调", "",
             f"种子 {plan['seeds'][0]}。九场各 60 步，共 "
             f"{sum(r['http']['decisions'] for r in smoke)} 次 HTTP 决策，均有动作。"
             f"最长本机往返 {max(r['http']['max_ms'] for r in smoke):.2f} 毫秒，无超时或回退。"
             "限步检查不产生比赛分数，官网和 Delta 实机仍需独立联调。", "",
             "## 整局得分", ""]
    if len(complete) != 18:
        lines.extend(["**测试仍在进行。** 只统计已返回结果的场次，破折号表示暂无数据。", ""])
    if seeds:
        lines.extend([f"使用种子 {seeds[0]} 和 {seeds[1]}。首轮按本地裁判原始效用计分，含超时零分。"
                      "完整局只统计每组首个正常结算结果，任务达成以裁判标记为准。", ""])
    lines.extend(["| 场景 | 首轮进度 | 首轮超时 | 首轮均分 | 完整局 | 完整局均分 | 任务达成 |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for scene in ADDED + RETURNING:
        lines.append(score_row(short(scene), [r for r in first if r["scenario"] == scene],
                               [r for r in complete if r["scenario"] == scene], 2))
    lines.extend([score_row("全部", first, complete, 18), ""])
    if complete:
        count = sum(r["http"]["decisions"] for r in complete)
        active = sum(r["http"]["nonempty"] for r in complete)
        lines.extend([f"完整对局累计 {count:,} 次 HTTP 决策，其中 {active:,} 次有动作。"
                      f"最长本机往返 {max(r['http']['max_ms'] for r in complete):.2f} 毫秒。"
                      "每个场景仅两个种子，无法预测官网排名。", ""])
    if failures:
        lines.extend(["### 中断记录", ""])
        for item in failures:
            lines.append(f"- {short(item['scenario'])}，种子 {item['seed']}，第 {item['decision_tick']} 拍，"
                         f"本地时限 {item['timeout_seconds']} 秒。")
        lines.append("")
    if platform:
        lines.extend(["## 同一服务进程逐局回放", "", *platform, "",
                      "回放使用各组完整局的原始选手请求，不追加对局得分。", ""])
    lines.extend(["## 文件核验", "", f"- 压缩包 SHA-256 为 `{archive}`。",
                  f"- 仿真运行时 SHA-256 为 `{RUNTIME_HASH}`。",
                  *[f"- {name} 的提交摘要为 `{value}`。" for name, value in submissions.items()],
                  "", "[逐局数据](suite-9.csv) · [解压自检](pack-check.json)", ""])
    write_table(out / "suite-9.csv", groups)
    (out / "suite-9.md").write_text("\n".join(lines), encoding="utf-8")
    print(out / "suite-9.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / ".runtime")
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--partial", action="store_true")
    flags = parser.parse_args()
    build(flags.data, flags.output, flags.release, flags.partial)
