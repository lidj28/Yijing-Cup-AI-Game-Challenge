"""Build a deterministic private team bundle from an explicit source allowlist."""
import argparse
import ast
import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OFFICIAL = ROOT / "official/omd_competition"
COMMIT = "441ebcbda3c5b98ffbabceca46dbba35446e77d1"
PUBLIC_MODULES = """
__init__ agent intercept_planner contact_selection wave_schedule contact_aliases
surface_patrol multirole_support buoy_baselines trajectory_judgment action_feedback
surface_safety coastal_navigation
""".split()
TEAM_FILES = ("arena.py", "selftest.py", "serve_agent.py")
NOTICE = f"""本包用于弈境杯参赛队内部的 CPU 评测和联调。

vendor/omd_competition 来自组委会选手示例
https://github.com/yijingbei/demo-of-Yijingbei-Competition-/tree/{COMMIT}
仅包含选手策略用到的模块。planning.py 只保留 navigate，
surface_identification.py 只保留 public_receipt，以排除引擎和评分依赖。
其余选手参考模块保持原文件内容。仅按赛事用途使用，未另行授予上游代码许可。

sample.json.gz 为本地公开样例 IE-01 的前 60 个选手请求及预期响应，
由同一版本模拟器生成，只供 --check 回归检查，不向比赛策略提供数据。
服务不需要模型密钥，不从网络下载代码，不包含引擎、裁判、对手或账号资料。
"""


def public_function(module, name, imports=""):
    text = (OFFICIAL / (module + ".py")).read_text(encoding="utf-8")
    matches = [f for f in ast.parse(text).body if isinstance(f, ast.FunctionDef) and f.name == name]
    if len(matches) != 1:
        raise ValueError("expected one public function " + name)
    fn = ast.get_source_segment(text, matches[0])
    return (imports + fn + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_reference(folder):
    lines = (ROOT / "tools/reference.sha256").read_text("ascii").splitlines()
    expected = {row.split("  ")[1]: row.split("  ")[0] for row in lines}
    names = {m + ".py" for m in (*PUBLIC_MODULES, "planning", "surface_identification")}
    if set(expected) != names:
        raise ValueError("reference lock does not cover every selected module")
    for name, checksum in expected.items():
        path = folder / name
        if not path.is_file() or path.is_symlink() or digest(path.read_bytes()) != checksum:
            raise ValueError(f"unexpected upstream {name}, expected revision {COMMIT}")


def payload():
    check_reference(OFFICIAL)
    files = {name: (ROOT / "player" / name).read_bytes() for name in TEAM_FILES}
    files["sample.json.gz"] = (ROOT / "tests/fixtures/ie01.json.gz").read_bytes()
    files["ORIGIN.txt"] = NOTICE.encode("utf-8")
    prefix = "vendor/omd_competition/"
    for module in PUBLIC_MODULES:
        path = OFFICIAL / (module + ".py")
        files[prefix + path.name] = path.read_bytes()
    files[prefix + "planning.py"] = public_function("planning", "navigate", "import math\n\n")
    files[prefix + "surface_identification.py"] = public_function("surface_identification", "public_receipt")
    files["SHA256SUMS"] = "".join(f"{digest(files[key])}  {key}\n" for key in sorted(files)).encode()
    return files


def build(output):
    output.mkdir(exist_ok=True, parents=True)
    folder = output / "cpu_agent"
    files = payload()
    notes = (ROOT / "docs/deploy.md").read_bytes()
    readme = output / "README.md"
    if readme.is_symlink() or (readme.exists() and readme.read_bytes() != notes):
        raise ValueError("existing README.md differs, choose a new --output directory")
    for target in (output / "yijingbei-cpu.zip", output / "yijingbei-cpu.zip.sha256"):
        if target.is_symlink():
            raise ValueError("output must not contain linked files")
    # Refuse to upload extra local files via a directory created in a previous run.
    if folder.is_symlink() or any(p.is_symlink() or (
            p.is_file() and p.relative_to(folder).as_posix() not in files)
            for p in folder.rglob("*")):
        raise ValueError("unexpected files in output, choose a clean --output directory")
    archive = output / "yijingbei-cpu.zip"
    with ZipFile(archive, "w") as bundle:
        contents = {"cpu_agent/" + name: data for name, data in files.items()}
        contents["README.md"] = notes
        for name, data in sorted(contents.items()):
            path = output / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            info = ZipInfo(name, date_time=(2026, 12, 4, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    sha = digest(archive.read_bytes())
    (output / "yijingbei-cpu.zip.sha256").write_text(sha + "  " + archive.name + "\n",
                                                   encoding="ascii", newline="\n")
    return archive


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "release")
    built = build(parser.parse_args().output)
    print(digest(built.read_bytes()), built)
