"""Validate the team's zip in a temporary directory, without installed packages."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from build import ROOT, digest


@contextmanager
def unpack(release):
    archive = release / "yijingbei-cpu.zip"
    expected = (release / "yijingbei-cpu.zip.sha256").read_text("ascii").split()[0]
    if digest(archive.read_bytes()) != expected:
        raise ValueError("archive SHA-256 mismatch")
    with tempfile.TemporaryDirectory(prefix="弈境杯 自检 ") as tmp:
        with ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if (name != "README.md" and not name.startswith("cpu_agent/")) or (
                        "\\" in name or ":" in name or any(p in ("", ".", "..") for p in name.split("/"))):
                    raise ValueError("unexpected archive path")
            if bundle.testzip() is not None:
                raise ValueError("file CRC mismatch")
            bundle.extractall(tmp)
        yield Path(tmp), expected


def check(release, interpreters):
    reports = []
    with unpack(release) as (tmp, expected):
        for program in interpreters:
            version = subprocess.check_output([program, "--version"], text=True, timeout=15).strip()
            call = subprocess.run([program, "-E", "-S", "-B", "cpu_agent/serve_agent.py", "--check"],
                                  cwd=tmp, capture_output=True, encoding="utf-8", timeout=40,
                                  errors="replace")
            if call.returncode or call.stderr.strip():
                raise RuntimeError(f"{version}: {call.stderr[:500]}")
            report = json.loads(call.stdout)
            if report["status"] != "ok" or not report["requests"] == report["matched"] == 60:
                raise ValueError(f"{version} self-test failed")
            reports.append(dict(version=version, **report))
    return dict(platform=platform.system(), archive_sha256=expected, isolated=True, checks=reports)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "release")
    parser.add_argument("--output", type=Path, default=ROOT / "results/pack-check.json")
    parser.add_argument("--python", nargs="+", default=[sys.executable], help="trusted Python paths")
    args = parser.parse_args()
    result = check(args.release, args.python)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(args.output)
