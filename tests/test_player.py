"""Regression tests with authorized public requests from a local OpenMDBench match."""
import copy
import gzip
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLAYER = ROOT / "player" / "serve_agent.py"
PROTOCOL = "openmd-competition@0.1"
CLOSE = {"type": "close", "protocol": PROTOCOL}
FIXTURES = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(PLAYER.parent))


def rows(name="ie01"):
    with gzip.open(FIXTURES / (name + ".json.gz"), "rt", encoding="utf-8") as stream:
        return json.load(stream)


def session_packets(episode="unit.1", slot="controller.team"):
    messages = [x["request"] for x in rows()[:3]]
    for data in messages:
        data["episode_id"] = data["observation"]["session_id"] = episode
        data["controller_slot_id"] = data["observation"]["controller_slot_id"] = slot
    return messages


class ParticipantTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(PLAYER.exists(), "expected the team CPU entry point")

    def test_jsonl_reference_replies_and_close(self):
        packets = rows()
        payload = "".join(json.dumps(p, ensure_ascii=False) + "\n"
                          for p in [*(r["request"] for r in packets), CLOSE])
        proc = subprocess.run(
            [sys.executable, "-B", str(PLAYER), "--stdio"], cwd=ROOT,
            input=payload, capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual([json.loads(line) for line in proc.stdout.splitlines()],
                         [{"protocol": PROTOCOL, "batch": p["response"]} for p in packets])

    def test_independent_episodes_slots_and_scoped_close(self):
        from arena import Sessions
        store = Sessions()
        a, b, c = session_packets(), session_packets("unit.2"), session_packets(slot="other")
        for packet in (a[0], b[0], c[0]):
            result = store.respond(packet)["batch"]
            self.assertEqual(result["session_id"], packet["episode_id"])
            self.assertIn(packet["controller_slot_id"], result["batch_id"])
        close = dict(CLOSE, episode_id=a[0]["episode_id"], controller_slot_id=a[0]["controller_slot_id"])
        self.assertEqual(store.respond(close), {"protocol": PROTOCOL, "batch": None})
        with self.assertRaises(ValueError):
            store.respond(a[1])
        self.assertEqual(store.respond(c[1])["batch"]["based_on_tick"], 1)
        self.assertEqual(store.respond(b[1])["batch"]["based_on_tick"], 1)
        store.respond(CLOSE)
        with self.assertRaises(ValueError):
            store.respond(b[2])

    def test_duplicate_act_idempotent_conflicts_do_not_advance(self):
        from arena import Sessions
        store = Sessions()
        start, one, two = session_packets()
        store.respond(start)
        before = copy.deepcopy(one)
        first = store.respond(one)
        self.assertEqual(before, one)
        self.assertEqual(first, store.respond(dict(reversed(list(before.items())))))
        with self.assertRaises(ValueError):
            store.respond(dict(one, last_receipt=None))
        self.assertEqual(store.respond(two)["batch"]["based_on_tick"], 2)
        with self.assertRaises(ValueError):
            store.respond(one)
        self.assertIsNotNone(store.respond(start)["batch"])

    def test_invalid_request_contract_does_not_poison_state(self):
        from arena import Sessions
        store = Sessions()
        start, one, _ = session_packets()
        for bad in (one, [], dict(start, protocol="0"), dict(start, episode_id="wrong"),
                    dict(start, controller_slot_id="wrong"), dict(start, last_receipt=[]),
                    dict(start, type="other"), dict(start, public_brief=None),
                    dict(start, observation=dict(start["observation"], tick=True)),
                    dict(start, observation=dict(start["observation"], tick=2))):
            with self.subTest(bad=str(bad)[:90]), self.assertRaises(ValueError):
                store.respond(bad)
        self.assertEqual(store.respond(start)["batch"]["based_on_tick"], 0)

    def test_only_permitted_actions_on_controlled_entities(self):
        from arena import Sessions
        start = session_packets()[0]
        start["public_brief"]["available_actions"] = ["hold"]
        reply = Sessions().respond(start)
        self.assertIsNone(reply["batch"])
        start = session_packets()[0]
        start["observation"]["controlled_entity_ids"] = []
        self.assertIsNone(Sessions().respond(start)["batch"])

    def test_new_task_with_unknown_contract_is_safe(self):
        from arena import Sessions
        store = Sessions()
        start, one, _ = session_packets()
        start["public_brief"] = {"track": "future", "available_actions": ["hold"]}
        with self.assertLogs("participant", "WARNING"):
            for msg in (start, one):
                self.assertEqual(store.respond(msg), {"protocol": PROTOCOL, "batch": None})


if __name__ == "__main__":
    unittest.main()
