"""Load and check the telemetry registry (schema/registry.json).

Numbers are integers scaled by the field's decimal count: 13.012 V with three
decimals is 13012. An alarm's raise, clear, lo, and hi use the scale of its
source field, with these exceptions:

  <group>_lost, shore_lost   seconds
  soc_not_synced             days
  reserve_low                SOC points below the reserve target, scaled like soc_pct

An alarm source is None when no field drives the alarm: device-lost alarms use
the device state of the group in their name, and pack_offline and not_charging
are not defined yet. A level of None means that the device fault sets the level
(or, for not_charging, that it is not defined yet).
"""
import json
import os
from typing import Dict, NamedTuple, Optional, Tuple

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema", "registry.json")

UNIT_SUFFIX = {"V": "_v", "A": "_a", "W": "_w", "Wh": "_wh", "Ah": "_ah", "%": "_pct", "C": "_c",
               "s": "_s", "min": "_min", "dBm": "_dbm", "KB": "_kb"}
# Fields without a physical unit. Bits must end in _bits; the others are states or codes.
UNITLESS = ("bool", "word", "code", "bits")
MINUTE_KINDS = ("amm", "last", None)
BACKFILL_KINDS = {"amm": ("avg", "min", "max"), "last": ("last",), None: ()}
DEVICE_GROUPS = ("shunt", "orion", "solar")
SOURCELESS_ALARMS = tuple(g + "_lost" for g in DEVICE_GROUPS) + ("pack_offline", "not_charging")
MAX_NOTEFILES = 25

# Top-level names of messages, besides groups, live fields, and the extra names of events.
TOP_LEVEL_NAMES = (
    "v", "message", "boot", "seq", "time", "time_uncertain", "uptime_s", "request", "expires",
    "mode", "window_s", "reason", "alarms", "not_valid", "system", "event_name",
    "revision", "result", "rejected", "reserve_target_pct", "thresholds")


class Field(NamedTuple):
    name: str
    group: str
    unit: str
    decimals: Optional[int]  # None for bool and word fields, as are lo and hi
    lo: Optional[int]
    hi: Optional[int]
    minute: Optional[str]
    live: bool
    backfill: Tuple[str, ...]


class Alarm(NamedTuple):
    name: str
    source: Optional[str]
    level: Optional[str]
    raise_: Optional[int]
    clear: Optional[int]
    delay_s: Optional[int]
    lo: Optional[int]  # accepted range of the raise level
    hi: Optional[int]
    settable: bool
    modes: Tuple[str, ...]  # modes in which the alarm is evaluated


class Topic(NamedTuple):
    name: str
    suffix: str
    qos: int
    retained: bool
    notefile: str


class Registry(NamedTuple):
    version: int
    fields: Dict[str, Field]
    groups: Tuple[str, ...]
    modes: Tuple[str, ...]
    levels: Tuple[str, ...]
    states: Tuple[str, ...]
    device_states: Tuple[str, ...]
    reasons: Tuple[str, ...]
    results: Tuple[str, ...]
    ac_sources: Tuple[str, ...]
    mode_sources: Tuple[str, ...]
    clock_sources: Tuple[str, ...]
    events: Dict[str, Tuple[str, ...]]
    alarms: Dict[str, Alarm]
    topics: Dict[str, Topic]
    reserved_names: Tuple[str, ...]
    stale_s: Dict[str, int]
    soc_floors: Dict[str, int]
    capacity_ah: int


WORD_LISTS = ("groups", "modes", "levels", "states", "device_states", "reasons", "results",
              "ac_sources", "mode_sources", "clock_sources", "reserved_names")


def _unique(pairs):
    out = {}
    for name, value in pairs:
        if name in out:
            raise ValueError("name used twice: " + name)
        out[name] = value
    return out


def _no_float(text):
    raise ValueError("number is not an integer: " + text)


def _build(raw):
    raw = dict(raw)
    for name in WORD_LISTS:
        raw[name] = tuple(raw[name])
    raw["fields"] = {n: Field(name=n, **dict(f, backfill=tuple(f["backfill"])))
                     for n, f in raw["fields"].items()}
    alarms = {}
    for n, a in raw["alarms"].items():
        a = dict(a)
        a["raise_"] = a.pop("raise")
        a["modes"] = raw["modes"] if a["modes"] is None else tuple(a["modes"])
        alarms[n] = Alarm(name=n, **a)
    raw["alarms"] = alarms
    raw["events"] = {n: tuple(extra) for n, extra in raw["events"].items()}
    raw["topics"] = {n: Topic(name=n, **t) for n, t in raw["topics"].items()}
    return Registry(**raw)


def load(path=None):
    """Return the checked registry. Raise ValueError if the file is not valid."""
    with open(PATH if path is None else path, encoding="utf-8") as f:
        raw = json.load(f, object_pairs_hook=_unique, parse_float=_no_float)
    try:
        reg = _build(raw)
        problems = check(reg)
    except (AttributeError, KeyError, TypeError) as e:
        raise ValueError("registry structure: %r" % (e,)) from e
    if problems:
        raise ValueError("registry: " + "; ".join(problems))
    return reg


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_field(reg, f):
    if f.group not in reg.groups:
        yield "unknown group"
    if f.unit in UNIT_SUFFIX:
        if not f.name.endswith(UNIT_SUFFIX[f.unit]):
            yield "name does not end in its unit"
    elif f.unit not in UNITLESS:
        yield "unknown unit"
    elif f.name.endswith(tuple(UNIT_SUFFIX.values())):
        yield "name ends in a unit but the field has none"
    if (f.unit == "bits") != f.name.endswith("_bits"):
        yield "only bit fields end in _bits"
    if f.unit in ("bool", "word"):
        if (f.decimals, f.lo, f.hi) != (None, None, None):
            yield "decimals and range must be null"
    elif not all(map(_is_int, (f.decimals, f.lo, f.hi))):
        yield "decimals and range must be integers"
    elif f.decimals < 0 or f.lo >= f.hi:
        yield "bad decimals or range"
    if f.minute not in MINUTE_KINDS:
        yield "unknown minute kind"
    elif not set(f.backfill) <= set(BACKFILL_KINDS[f.minute]):
        yield "backfill value is not in the minute record"
    if len(set(f.backfill)) != len(f.backfill):
        yield "backfill value listed twice"


def _check_alarm(reg, a):
    if a.source is None:
        if a.name not in SOURCELESS_ALARMS:
            yield "no source"
    elif a.source not in reg.fields:
        yield "source is not a field"
    if a.level is not None and a.level not in reg.levels:
        yield "unknown level"
    if not a.modes or not set(a.modes) <= set(reg.modes):
        yield "bad modes"
    numbers = (a.raise_, a.clear, a.delay_s, a.lo, a.hi)
    if not all(n is None or _is_int(n) for n in numbers):
        yield "levels, delay, and range must be integers or null"
    elif a.settable:
        if None in (a.raise_, a.lo, a.hi):
            yield "settable without a raise level and range"
        elif not a.lo <= a.raise_ <= a.hi:
            yield "default is outside the accepted range"
    elif (a.lo, a.hi) != (None, None):
        yield "range on an alarm that is not settable"
    if _is_int(a.delay_s) and a.delay_s < 0:
        yield "negative delay"


def _check_topic(t):
    inbound = t.name.startswith("in_")
    if t.suffix != ("in/" + t.name[3:] if inbound else t.name):
        yield "suffix does not match the message name"
    if t.notefile != t.name + (".qi" if inbound else ".qo"):
        yield "Notefile does not match the message name"
    if t.qos not in (0, 1) or not isinstance(t.retained, bool):
        yield "bad QoS or retained flag"


def check(reg):
    """Return a list of problems. An empty list means the registry is valid."""
    out = []
    if reg.version != 1:
        out.append("version is not 1")
    for name in WORD_LISTS:
        words = getattr(reg, name)
        if not words or len(set(words)) != len(words):
            out.append("%s: empty or has a word twice" % name)
    for what in ("fields", "alarms", "topics"):
        for name, item in getattr(reg, what).items():
            if item.name != name:
                out.append("%s: %s is stored under another name" % (what, name))
    for f in reg.fields.values():
        out += ["field %s: %s" % (f.name, p) for p in _check_field(reg, f)]
    for a in reg.alarms.values():
        out += ["alarm %s: %s" % (a.name, p) for p in _check_alarm(reg, a)]
    for t in reg.topics.values():
        out += ["topic %s: %s" % (t.name, p) for p in _check_topic(t)]
    if len({t.notefile for t in reg.topics.values()}) > MAX_NOTEFILES:
        out.append("more than %d Notefiles" % MAX_NOTEFILES)

    body = set(reg.groups) | set(TOP_LEVEL_NAMES)
    out += ["name used twice: " + n for n in sorted(body & set(reg.fields))]
    out += ["name used twice: " + n for n in sorted(set(reg.alarms) & (body | set(reg.fields)))]

    # Message names are values of "message", not names, so "event" is allowed there.
    top = body | set(reg.events)
    top |= {n for extra in reg.events.values() for n in extra}
    top |= {f.name for f in reg.fields.values() if f.live}
    out += ["reserved by Notehub: " + n for n in sorted(top & set(reg.reserved_names))]

    if not set(reg.stale_s) <= set(reg.groups) or not all(
            _is_int(s) and s > 0 for s in reg.stale_s.values()):
        out.append("stale_s: unknown group or bad limit")
    if set(reg.soc_floors) != set(reg.modes) or not all(
            _is_int(s) and 0 <= s <= 500 for s in reg.soc_floors.values()):
        out.append("soc_floors: every mode needs a floor between 0 and 500")
    if not _is_int(reg.capacity_ah) or reg.capacity_ah <= 0:
        out.append("capacity_ah: not a positive integer")
    return out
