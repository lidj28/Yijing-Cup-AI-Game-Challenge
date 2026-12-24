from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from zipfile import ZipFile

from test_player import ROOT

sys.path.insert(0, str(ROOT / "tools"))


class KitTest(unittest.TestCase):
    def test_default_delivery_contains_results_with_the_correct_zip_name(self):
        from team_kit import create_kit, PROJECT_FILES, RESULT_FILES
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            optional = ["results/soak-linux.json", "results/extra-ie01.csv"]
            wanted = [*PROJECT_FILES, *RESULT_FILES, *optional]
            for rel in wanted:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(rel.encode())
            archive = create_kit(root)
            self.assertEqual(archive.name, "yijingbei-dev.zip")
            with self.assertRaises(ValueError):
                create_kit(root, "YIJINGBEI-CPU.zip")
            self.assertEqual((root / "release/yijingbei-cpu.zip").read_bytes(), b"release/yijingbei-cpu.zip")
            self.assertTrue((root / "release/yijingbei-dev.zip.sha256").is_file())
            with ZipFile(archive) as bundle:
                self.assertEqual(set(bundle.namelist()), set(wanted))

    def test_archive_is_private_data_free_and_has_all_documented_code(self):
        self.assertTrue((ROOT / "tools/team_kit.py").is_file(), "need a team source and test kit")
        from team_kit import create_kit, PROJECT_FILES
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = secrets.token_bytes(32)
            for rel in PROJECT_FILES:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT / rel).read_bytes())
            for extra in ["player/local.env", "tests/secrets.py", "tools/own-test.py",
                          "official/run.py", "results/other-match.log", "docs/personal.md"]:
                p = root / extra
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(marker)
            archive = create_kit(root, "dev.zip", with_results=False)
            self.assertEqual(archive.read_bytes(), create_kit(root, "dev2.zip", with_results=False).read_bytes())
            with ZipFile(archive) as bundle:
                names = set(bundle.namelist())
                for item in ("README.md", "tests/fixtures/ie01.json.gz", "tools/bench.py",
                             "tools/replay_check.py", "tools/report.py", "player/serve_agent.py",
                             "docs/reproduce.md", "tools/reference.sha256"):
                    self.assertIn(item, names)
                for item in names:
                    self.assertNotIn(marker, bundle.read(item))
                    self.assertEqual((ROOT / item).read_bytes(), bundle.read(item))
                self.assertEqual(names, set(PROJECT_FILES))
                self.assertTrue({p.name for p in (ROOT / "tests").glob("test_*.py")
                                 if p.name in ("test_release.py", "test_http.py", "test_kit.py")}
                                <= {Path(n).name for n in names})
