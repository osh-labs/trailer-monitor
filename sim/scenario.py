"""Scenario files: a JSON timeline of actions for the runner.

{
  "name": "example", "seed": 1, "start_utc": "2027-01-15T00:00:00Z",
  "duration_s": 3600,
  "config": {...},                                  optional, see CONFIG
  "actions": [{"at": 60, "do": "shore", "on": true}, ...],
  "expect": ["what the scenario's test checks", ...]
}

`at` is in seconds from the start, 0 to duration_s. Actions of one second run
in the order of the file, before the plant step of that second. The parts of
each action are in ACTIONS. All numbers are integers; units are in the names.
Threshold numbers and reserve_target_pct are scaled as in the record form
(battery_low at 40.0% is 400).

Notes on some actions:
- mode_request, live_request, thresholds: sent as inbound messages, so they
  are ignored while the link is down. They take effect one second later.
  `request` is the request number (default: 1, 2, ...). The message expires
  after `expires_in_s`.
- charger_relay: on means that the 40 A supply is permitted.
- clock: the clock gets network time at the start, unless the scenario has
  `unset` at second 0, the only second where it is allowed. `sync` sets
  network time.
- restart: the controller restarts and the devices keep running. The totals
  are stored first. With rtc_valid the new boot starts with uncertain time,
  otherwise without time, in both cases until the next `sync`.
- link: `up` false takes the network away. It is there at the start.
- device: `lost` silences a device and `restore` brings it back. A device that
  is not installed is set in the config instead.
- shunt_synced: `on` false makes SOC and related values unavailable.
- duplicate: the next `count` records are sent twice.
"""
import json
import os
import re
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Tuple

from sim.devices import DEVICES
from sim.model import Inputs, Params
from telemetry import messages

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scenarios")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
EXPIRES_IN_S = 300


class Scenario(NamedTuple):
    name: str
    seed: int
    start_utc: int  # UTC seconds
    duration_s: int
    config: dict  # every name in CONFIG
    actions: Tuple[dict, ...]  # in order of time
    expect: tuple


# Checks: each returns whether a value is acceptable.

def _bool(value):
    return isinstance(value, bool)


def _int(low, high):
    return lambda v: (isinstance(v, int) and not isinstance(v, bool)
                      and low <= v <= high)


def _word(*words):
    return lambda v: isinstance(v, str) and v in words


def _text(value):
    return isinstance(value, str) and value != ""


def _object(value):
    return isinstance(value, dict)


_MODE = _word(*messages.REG.modes)
_ON = {"on": _bool}
_WATTS = {"w": _int(0, 20000)}
_REQUEST = {"request": _int(0, 2 ** 32 - 1), "expires_in_s": _int(0, 86400)}

# Action: (required parts, optional parts)
ACTIONS = {
    "mode": ({"mode": _MODE}, {}),
    "mode_request": ({"mode": _text}, _REQUEST),  # a wrong mode is refused later
    "shore": (_ON, {}),
    "supply_switch": (_ON, {}),
    "charger_relay": (_ON, {}),
    "inverter": (_ON, {}),
    "vehicle": (_ON, {}),
    "solar_connected": (_ON, {}),
    "ac_load": (_WATTS, {}),
    "dc_load": (_WATTS, {}),
    "ambient": ({"mc": _int(-60000, 80000)}, {}),
    "cloud": ({"pct": _int(0, 100)}, {}),
    "link": ({"up": _bool}, {}),
    "restart": ({"rtc_valid": _bool}, {"reason": _text}),
    "clock": ({"to": _word("sync", "unset")}, {}),
    "device": ({"device": _word(*DEVICES), "to": _word("lost", "restore")}, {}),
    "shunt_synced": (_ON, {}),
    "packs_online": ({"count": _int(1, 100)}, {}),
    "live_request": ({}, _REQUEST),
    "thresholds": ({"thresholds": _object}, _REQUEST),
    "duplicate": ({"count": _int(1, 1000)}, {}),
}

# Config name: (default, check)
CONFIG = {
    "label": ("demo1", _text),  # device label in the topics
    "mode": ("not_set", _MODE),  # stored mode at the first boot
    "devices": ({}, _object),  # device: installed; default true
    "plant": ({}, _object),  # sim.model.Params, except start_s
    "inputs": ({}, _object),  # sim.model.Inputs at the start
    "buffer_records": (16128, _int(1, 10 ** 6)),
    "reserve_target_pct": (800, _int(0, 1000)),
}


def names():
    """Names of the scenarios that come with the simulator."""
    return sorted(f[:-5] for f in os.listdir(DIR) if f.endswith(".json"))


def load(name_or_path):
    """Read a scenario by name, or by path if it ends in .json."""
    path = name_or_path
    if not path.endswith(".json"):
        if path not in names():
            raise ValueError("unknown scenario: %s (known: %s)" % (
                name_or_path, ", ".join(names())))
        path = os.path.join(DIR, name_or_path + ".json")
    with open(path, encoding="utf-8") as f:
        try:
            return parse(json.load(f, object_pairs_hook=_unique))
        except ValueError as e:
            raise ValueError("%s: %s" % (path, e)) from e


def parse(raw):
    """Return the Scenario for the object in a scenario file."""
    _check_parts("scenario", raw, {
        "name": _text, "seed": _int(0, 2 ** 64 - 1), "start_utc": _text,
        "duration_s": _int(1, 10 ** 9),
        "actions": lambda v: isinstance(v, list),
        "expect": lambda v: isinstance(v, list),
    }, {"config": _object})
    for i, action in enumerate(raw["actions"]):
        _check_action("action %d" % i, action, raw["duration_s"])
    return Scenario(
        name=raw["name"], seed=raw["seed"],
        start_utc=parse_utc(raw["start_utc"]), duration_s=raw["duration_s"],
        config=_config(raw.get("config", {})),
        actions=tuple(sorted(raw["actions"], key=lambda a: a["at"])),
        expect=tuple(raw["expect"]))


def parse_utc(text):
    """Return UTC seconds for a time such as 2027-01-15T00:00:00Z."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", text, re.ASCII):
        raise ValueError("not a time like 2027-01-15T00:00:00Z: " + text)
    when = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    seconds = (when.replace(tzinfo=timezone.utc) - EPOCH) // timedelta(seconds=1)
    if seconds <= 0:
        raise ValueError("time before 1970: " + text)
    return seconds


def inbound(action, number, utc_s):
    """Return (kind, text) of the message for a request action."""
    kind = {"mode_request": "in_mode", "live_request": "in_live",
            "thresholds": "in_thresholds"}[action["do"]]
    record = {
        "v": messages.REG.version, "message": kind,
        "request": action.get("request", number), "time": utc_s,
        "expires": utc_s + action.get("expires_in_s", EXPIRES_IN_S)}
    for part in ("mode", "thresholds"):
        if part in action:
            record[part] = action[part]
    return kind, messages.build(kind, record)


def _unique(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a name is used twice in one object")
    return out


def _check_parts(where, given, required, optional):
    if not isinstance(given, dict):
        raise ValueError("%s: not an object" % where)
    missing = [n for n in required if n not in given]
    if missing:
        raise ValueError("%s: missing %s" % (where, ", ".join(missing)))
    for name, value in given.items():
        check = required.get(name) or optional.get(name)
        if check is None:
            raise ValueError("%s: unknown name %s" % (where, name))
        if not check(value):
            raise ValueError("%s: bad %s: %r" % (where, name, value))


def _check_action(where, action, duration_s):
    do = action.get("do") if isinstance(action, dict) else None
    if not isinstance(do, str) or do not in ACTIONS:
        raise ValueError("%s: unknown action %r" % (where, do))
    where += " (%s)" % do
    required, optional = ACTIONS[do]
    _check_parts(where, action, dict(
        required, at=_int(0, duration_s), do=_text), optional)
    if do == "clock" and action["to"] == "unset" and action["at"] != 0:
        raise ValueError(where + ": a running clock cannot be unset; "
                         "unset is for second 0")
    if do in ("mode_request", "live_request", "thresholds"):
        try:
            inbound(action, 1, 1)
        except ValueError as e:
            raise ValueError("%s: %s" % (where, e)) from e


def _config(given):
    _check_parts("config", given, {}, {n: c for n, (_, c) in CONFIG.items()})
    config = dict({n: default for n, (default, _) in CONFIG.items()}, **given)
    messages.topic(config["label"], "status")  # refuses a bad label
    _check_parts("devices", config["devices"], {}, dict.fromkeys(DEVICES, _bool))
    config["devices"] = dict(dict.fromkeys(DEVICES, True), **config["devices"])
    for name, cls in (("plant", Params), ("inputs", Inputs)):
        checks = {
            f.name: _bool if isinstance(f.default, bool)
            else _int(-10 ** 9, 10 ** 9)
            for f in fields(cls) if f.name != "start_s"}
        _check_parts(name, config[name], {}, checks)
    return config
