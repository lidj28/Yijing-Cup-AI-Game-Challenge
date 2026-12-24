"""OpenMD competition participant. All decisions use the public request only."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import logging
from pathlib import Path
import sys
from threading import Lock

# The private deployment bundle carries only participant-side reference modules.
# In a development checkout use the unmodified upstream tree.
HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
if VENDOR.is_dir():
    sys.path.insert(0, str(VENDOR))
else:
    sys.path[:0] = [str(HERE.parent / "official"),
                    str(HERE.parent / "official/engine/source_codes")]

from omd_competition.agent import PROTOCOL, AirLanePlanner
from omd_competition.buoy_baselines import contact_policy

LOG = logging.getLogger("participant")


def validate_request(msg):
    if not isinstance(msg, dict) or msg.get("protocol") != PROTOCOL:
        raise ValueError("unsupported protocol")
    kind = msg.get("type")
    if kind not in ("reset", "act", "close"):
        raise ValueError("unknown message type")
    episode, slot = msg.get("episode_id"), msg.get("controller_slot_id")
    if kind == "close" and episode is None and slot is None:
        return None, None
    if not isinstance(episode, str) or not episode.strip():
        raise ValueError("invalid episode_id")
    if kind == "close" and slot is None:
        return (episode, None), None
    if not isinstance(slot, str) or not slot.strip():
        raise ValueError("invalid controller_slot_id")
    if kind == "close":
        return (episode, slot), None
    obs = msg.get("observation")
    if (not isinstance(obs, dict) or obs.get("session_id") != episode
            or obs.get("controller_slot_id") != slot):
        raise ValueError("inconsistent observation identity")
    if "faction_convention" not in msg or "last_receipt" not in msg:
        raise ValueError("missing faction_convention or last_receipt")
    if msg["last_receipt"] is not None and not isinstance(msg["last_receipt"], dict):
        raise ValueError("invalid last_receipt")
    tick = obs.get("tick")
    if type(tick) is not int or tick < 0:
        raise ValueError("invalid tick")
    if kind == "reset" and (tick != 0 or not isinstance(msg.get("public_brief"), dict)):
        raise ValueError("reset requires tick zero and public_brief")
    return (episode, slot), tick


def make_policy(brief):
    """Match the public adaptive baselines by capabilities, independent of scenario ID."""
    if brief.get("track") != "interception":
        return None
    if "contact_judgment_contract" in brief:
        return contact_policy(brief, "adaptive")
    return AirLanePlanner(brief, "adaptive")


def permitted_batch(batch, obs, brief):
    """A policy proposal cannot override this tick's control and action grants."""
    if not batch:
        return None
    tick = obs["tick"]
    faction = obs.get("observer_faction_id")
    if (batch.get("session_id") != obs["session_id"] or not faction
            or batch.get("faction_id") != faction or batch.get("based_on_tick") != tick
            or batch.get("valid_until_tick", -1) < tick + 1):
        return None
    allowed = set(brief.get("available_actions") or ())
    controls = set(obs.get("controlled_entity_ids") or ())
    contacts = {c.get("contact_id") for group in ("organic_contacts", "shared_contacts")
                for c in obs.get(group) or () if c.get("contact_id")}
    result = dict(batch)
    for group, field in (("persistent_commands", "command_type"),
                         ("discrete_actions", "action_type")):
        accepted = []
        for cmd in batch.get(group, []):
            actor, kind = cmd.get("entity_id"), cmd.get(field)
            if (actor not in controls or kind not in allowed or cmd.get("faction_id") != faction
                    or cmd.get("based_on_tick") != tick or cmd.get("valid_until_tick", -1) < tick + 1):
                continue
            payload = cmd["payload"]
            if kind == "fire_weapon":
                options = brief.get("own_weapon_options", {}).get(actor)
                if options is None:
                    options = [brief.get("own_weapon_policies", {}).get(actor, {})]
                declared = {option["weapon_ref"] for option in options if option.get("weapon_ref")}
                if (payload.get("contact_id") not in contacts or payload.get("weapon_ref") not in declared):
                    continue
            accepted.append(cmd)
        result[group] = accepted
    if result["persistent_commands"] or result["discrete_actions"]:
        return result
    return None


@dataclass
class Slot:
    brief: dict
    policy: object = None
    tick: int = -1
    fingerprint: bytes = b""
    batch: object = None

    def decide(self, msg):
        obs = msg["observation"]
        if self.policy is None or not obs.get("controlled_entity_ids"):
            return None
        if hasattr(self.policy, "observe_receipt"):
            self.policy.observe_receipt(msg["last_receipt"])
        return permitted_batch(self.policy.act(obs), obs, self.brief)


class Sessions:
    """Serialize decisions per service and bound the number of abandoned slots."""

    def __init__(self, capacity=64):
        self.slots = OrderedDict()
        self.capacity = capacity
        self.lock = Lock()

    def close(self, key):
        if key is None:
            self.slots.clear()
        elif key[1] is None:
            for item in list(self.slots):
                if item[0] == key[0]:
                    del self.slots[item]
        else:
            self.slots.pop(key, None)

    def respond(self, msg):
        key, tick = validate_request(msg)
        reply = {"protocol": PROTOCOL, "batch": None}
        if msg["type"] == "close":
            with self.lock:
                self.close(key)
            return reply
        raw = json.dumps(msg, separators=(",", ":"), sort_keys=True, allow_nan=False)
        fingerprint = hashlib.sha256(raw.encode("ascii")).digest()
        with self.lock:
            state = self.slots.get(key)
            if state and tick == state.tick and fingerprint == state.fingerprint:
                return dict(reply, batch=state.batch)
            if msg["type"] == "reset":
                state = Slot(msg["public_brief"])
            elif state is None or tick <= state.tick:
                raise ValueError("act requires reset and an increasing tick")
            try:
                if state.policy is None:
                    state.policy = make_policy(state.brief)
                    if state.policy is None and tick == 0:
                        LOG.warning("unknown task contract, returning null batch")
                batch = state.decide(msg)
                json.dumps(batch, allow_nan=False)
            except Exception as exc:
                # A new public brief may differ from the demo. Preserve the protocol,
                # drop partial planner state, and log no raw observations or payloads.
                LOG.warning("policy fallback tick=%d error=%s", tick, type(exc).__name__)
                state.policy, batch = None, None
            state.tick, state.fingerprint, state.batch = tick, fingerprint, batch
            self.slots[key] = state
            self.slots.move_to_end(key)
            if len(self.slots) > self.capacity:
                self.slots.popitem(last=False)
            return dict(reply, batch=batch)
