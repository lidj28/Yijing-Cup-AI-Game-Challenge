import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_player import ROOT, rows

sys.path.insert(0, str(ROOT / "tools"))


class PrepareFixtureTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "tools/prepare_fixture.py").is_file())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.result = self.folder / "result.json"
        self.target = self.folder / "fixture.json.gz"
        self.packets = rows()

    def write_trace(self, **overrides):
        frames = [dict(tick=i + 1, referee_data="never-export", participants=[
            dict(packet, internal="never-export")]) for i, packet in enumerate(self.packets)]
        raw = b"".join(json.dumps(r).encode() + b"\n" for r in frames)
        f = self.folder / "trace.jsonl.gz"
        f.write_bytes(gzip.compress(raw, mtime=0))
        data = dict(scenario="IE-01-SINGLE-TARGET", seed=2026122901, policy="adaptive",
                    status="bounded_probe", decision_timeouts=0, final_tick=len(frames),
                    resource_group="cpu", trace_file=f.name,
                    trace_storage_sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
                    trace_sha256=hashlib.sha256(raw).hexdigest())
        self.result.write_text(json.dumps(dict(data, **overrides)), encoding="utf8")

    def test_extracts_only_first_sixty_public_pairs_and_is_repeatable(self):
        from prepare_fixture import extract
        self.packets.append(self.packets[-1])
        self.write_trace()
        extract(self.result, self.target)
        first = self.target.read_bytes()
        self.assertEqual(json.loads(gzip.decompress(first)), rows())
        self.assertNotIn(b"never-export", gzip.decompress(first))
        extract(self.result, self.target)
        self.assertEqual(first, self.target.read_bytes())
        self.target.write_bytes(b"local data")
        with self.assertRaises(ValueError):
            extract(self.result, self.target)
        self.assertEqual(self.target.read_bytes(), b"local data")

    def test_rejects_mismatched_truncated_or_reordered_records(self):
        from prepare_fixture import extract
        for change in (dict(policy="naive"), dict(seed=12), dict(trace_sha256="changed"),
                       dict(trace_storage_sha256="changed"), dict(decision_timeouts=1)):
            self.write_trace(**change)
            with self.assertRaises(ValueError):
                extract(self.result, self.target)
        self.packets[1], self.packets[2] = self.packets[2], self.packets[1]
        self.write_trace()
        with self.assertRaises(ValueError):
            extract(self.result, self.target)
        self.packets = rows()[:59]
        self.write_trace()
        with self.assertRaises(ValueError):
            extract(self.result, self.target)
        self.assertFalse(self.target.exists())
