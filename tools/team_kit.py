"""Create a private, portable development kit with only listed project files."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build import ROOT, digest

PROJECT_FILES = """
README.md .gitignore .gitattributes
docs/deploy.md docs/reproduce.md docs/review.md
player/arena.py player/serve_agent.py player/selftest.py
tools/build.py tools/team_kit.py tools/bench.py tools/check_pack.py tools/loopback.py tools/prepare_fixture.py
tools/replay_check.py tools/report.py tools/reference.sha256 tools/soak.py tools/timeout_probe.py tools/local_connect.py tools/http_replay.py
tools/suite_report.py tests/test_suite_report.py
tests/test_player.py tests/test_http.py tests/test_bench.py tests/test_release.py tests/test_prepare_fixture.py
tests/test_replay.py tests/test_report.py tests/test_kit.py tests/test_soak.py tests/fixtures/ie01.json.gz
""".split()

RESULT_FILES = """
release/yijingbei-cpu.zip release/yijingbei-cpu.zip.sha256
results/report.md results/matches.csv results/pack-check.json results/replay.jsonl
""".split()


def create_kit(root, name="yijingbei-dev.zip", *, with_results=True):
    files = PROJECT_FILES.copy()
    if with_results:
        files.extend(RESULT_FILES)
        if (root / "results/linux-differences.jsonl").exists():
            files.extend(["results/pack-linux.json", "results/linux-differences.jsonl"])
        for report in ("extra-ie01.csv", "soak-linux.json", "soak-windows.json",
                       "timeout-windows.jsonl", "timeout-linux.jsonl",
                       "soak-windows-failed.json", "soak-recovery.json", "http-replay.json",
                       "suite-9.md", "suite-9.csv", "nine-added-http.json", "nine-returning-http.json"):
            if (root / "results" / report).is_file():
                files.append("results/" + report)
    target = root / "release" / name
    if (target.is_symlink() or target.parent.is_symlink() or Path(name).name != name
            or target.suffix != ".zip" or target.name.casefold() == "yijingbei-cpu.zip"
            or target.with_suffix(".zip.sha256").is_symlink()):
        raise ValueError("unexpected kit destination")
    target.parent.mkdir(exist_ok=True)
    entries = {}
    for rel in files:
        path = root / rel
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("unexpected file link " + rel)
        entries[rel] = path.read_bytes()
    with ZipFile(target, "w") as z:
        for rel, data in sorted(entries.items()):
            meta = ZipInfo(rel, date_time=(2026, 12, 24, 0, 0, 0))
            meta.create_system = 3
            meta.external_attr = 0o100644 << 16
            z.writestr(meta, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    target.with_suffix(".zip.sha256").write_text(
        digest(target.read_bytes()) + "  " + target.name + "\n", encoding="ascii", newline="\n")
    return target


if __name__ == "__main__":
    print(create_kit(ROOT))
