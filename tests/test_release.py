import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from test_player import ROOT, rows


class ReleaseTest(unittest.TestCase):
    def test_clean_machine_check_can_be_repeated_from_cli(self):
        script = ROOT / "tools/check_pack.py"
        self.assertTrue(script.exists(), "need the operator's isolated unpack check")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results/check.json"
            subprocess.run([sys.executable, str(ROOT / "tools/build.py"), "--output", tmp],
                           check=True, capture_output=True, timeout=15)
            cmd = [sys.executable, str(script), "--release", tmp, "--output", str(out)]
            result = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=35)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(out.read_text("utf8"))
            self.assertTrue(data["isolated"])
            self.assertEqual(data["checks"][0]["matched"], 60)
            self.assertEqual(data["archive_sha256"], hashlib.sha256(
                (Path(tmp) / "yijingbei-cpu.zip").read_bytes()).hexdigest())
            (Path(tmp) / "yijingbei-cpu.zip.sha256").write_text("0" * 64, encoding="ascii")
            result = subprocess.run(cmd, capture_output=True, encoding="utf8", timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("mismatch", result.stderr)

    def test_build_catches_inadvertent_upstream_version_changes(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build
        self.assertTrue(hasattr(build, "check_reference"), "verify upstream files before packaging")
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            for name in (*build.PUBLIC_MODULES, "planning", "surface_identification"):
                source = build.OFFICIAL / (name + ".py")
                (copy / source.name).write_bytes(source.read_bytes())
            build.check_reference(copy)
            (copy / "planning.py").write_bytes(b"# different version")
            with self.assertRaisesRegex(ValueError, "planning.py"):
                build.check_reference(copy)

    def test_avoid_overwriting_a_project_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("Existing project", encoding="utf-8")
            proc = subprocess.run([sys.executable, str(ROOT / "tools/build.py"), "--output", tmp],
                                  capture_output=True, encoding="utf-8", timeout=20)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual((root / "README.md").read_text("utf-8"), "Existing project")

    def test_offline_bundle_reproducible_and_isolated(self):
        build = ROOT / "tools" / "build.py"
        self.assertTrue(build.exists(), "need a reproducible release builder")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            for name in ("a", "b"):
                cmd = [sys.executable, str(build), "--output", str(target / name)]
                proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=20)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            archive = target / "a" / "yijingbei-cpu.zip"
            self.assertEqual(archive.read_bytes(), (target / "b" / archive.name).read_bytes())
            with ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                for name in z.namelist():
                    self.assertNotRegex(name, r"(?:\.git|\.env|__pycache__|\.pyc|submission\.json|engine/|opponent|referee)")
                    self.assertNotIn(b":\\\\Users", z.read(name))
                z.extractall(target / "unpacked")
            cpu = target / "unpacked" / "cpu_agent"
            sums = (cpu / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
            checked = {}
            for line in sums:
                digest, filename = line.split("  ")
                checked[filename] = digest
                self.assertEqual(hashlib.sha256((cpu / filename).read_bytes()).hexdigest(), digest)
            self.assertEqual(set(checked), {p.relative_to(cpu).as_posix() for p in cpu.rglob("*")
                                            if p.is_file() and p.name != "SHA256SUMS"})
            # No project PYTHONPATH, user site, or third-party engine packages.
            cmd = [sys.executable, "-E", "-S", "-B", str(cpu / "serve_agent.py")]
            check = subprocess.run(cmd + ["--check"], capture_output=True, cwd=folder,
                                   encoding="utf-8", timeout=40)
            self.assertEqual(check.returncode, 0, check.stderr)
            report = json.loads(check.stdout)
            self.assertEqual(report["matched"], 60)
            self.assertEqual(report["requests"], 60)
            self.assertEqual(report["status"], "ok")
            self.assertGreater(report["max_ms"], 0)
            self.assertGreater(report["nonempty"], 0)
            self.assertNotIn("fallback", check.stderr)
            self.assertEqual(len(rows()), 60)
            test_file = cpu / "ORIGIN.txt"
            test_file.write_bytes(test_file.read_bytes() + b"corruption")
            check = subprocess.run(cmd + ["--check"], capture_output=True, cwd=folder,
                                   encoding="utf-8", timeout=15)
            self.assertNotEqual(check.returncode, 0)
            self.assertIn("ORIGIN.txt", check.stderr)

    def test_bundle_includes_operator_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = subprocess.run([sys.executable, str(ROOT / "tools/build.py"), "--output", folder],
                                  capture_output=True, encoding="utf-8", timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with ZipFile(Path(folder) / "yijingbei-cpu.zip") as z:
                self.assertIn("README.md", z.namelist())
                self.assertIn("联调", z.read("README.md").decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
