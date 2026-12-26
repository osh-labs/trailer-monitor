"""Build, parse, and check the messages in DESIGN sections 5 to 8.

A record is a dict with the names and nesting of the JSON message. Numbers are
integers scaled by the field's decimal count, times are integer UTC seconds,
and a value that is not valid is None with an entry in `not_valid`.

- build() refuses a record of the wrong form: a missing or unknown name, a wrong
  type, or a None that `not_valid` does not explain. It does not check ranges.
- check() reports everything build() refuses, and also ranges and words.
- parse() accepts any JSON object. Unknown names go to `_unknown`, keyed by their
  path. A known name that is missing becomes None. A value that does not fit its
  field (a word for a number, too many decimals) is kept as it came, a decimal
  number as its text, so that check() and the threshold rules can refuse it.
- A device that is not installed has only its `state`. `live` has no groups, so
  there all values of that device are left out together.
- `request` and `result` in `config` are None until a request has been answered.
- Threshold units are in the registry docstring. In events, `value` and
  `threshold` use the scale of the alarm's source field, or seconds for
  device-lost alarms and shore_lost.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from telemetry import registry

KINDS = ("minute", "status", "live", "event", "config", "backfill_minute", "backfill_event",
         "in_live", "in_thresholds", "in_mode")
LIMIT = 2048  # bytes in one message
UNKNOWN = "_unknown"

U32 = 2 ** 32 - 1
MAX_WINDOW_S = 300
MAX_DELAY_S = 3600  # same limit as the alarm engine
MAX_LIVE_S = 600
MAX_TIME = 253402300799  # end of year 9999
MAX_EXPONENT = 20
BACKFILL_A_LIMIT = 32767  # battery_a is 16 bits in the outage buffer
WHOLE_DEGREES = ("battery_temp_c", "enclosure_temp_c")  # in backfill_minute

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
TIME_FORM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

REG = registry.load()

# Severity of a problem: build() refuses only FORM.
FORM, RANGE = "form", "range"


class _Real(str):
    """The text of a JSON number that is not written as an integer."""


def _plain(raw):
    if isinstance(raw, _Real):
        return str(raw)
    if isinstance(raw, dict):
        return {name: _plain(value) for name, value in raw.items()}
    if isinstance(raw, list):
        return [_plain(value) for value in raw]
    return raw


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _scale(raw, decimals):
    """Return a JSON number as a scaled integer, or None if it does not fit."""
    if _is_int(raw):
        return raw * 10 ** decimals
    if not isinstance(raw, _Real):
        return None
    try:
        number = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    sign, digits, exponent = number.as_tuple()
    value = int("".join(map(str, digits)))
    exponent += decimals
    if value and exponent > MAX_EXPONENT or value and -exponent > len(digits):
        return None
    if value and exponent >= 0:
        value *= 10 ** exponent
    elif value:
        value, rest = divmod(value, 10 ** -exponent)
        if rest:
            return None
    return -value if sign else value


def _fixed(value, decimals):
    if not decimals:
        return str(value)
    whole, part = divmod(abs(value), 10 ** decimals)
    return "%s%d.%0*d" % ("-" if value < 0 else "", whole, decimals, part)


# Specifications. Each has read (JSON value to record value), write (the
# reverse; the form is already checked), and problems (severity, text).


class _Leaf:
    def __init__(self, null=False):
        self.null = null

    def read(self, raw, path, unknown):
        return _plain(raw)

    def write(self, value):
        return json.dumps(value)

    def problems(self, value, path):
        if value is None:
            if not self.null:
                yield FORM, "%s: missing" % path
        else:
            yield from self._problems(value, path)


class _Num(_Leaf):
    def __init__(self, decimals, lo, hi, null=False):
        super().__init__(null)
        self.decimals, self.lo, self.hi = decimals, lo, hi

    def read(self, raw, path, unknown):
        value = _scale(raw, self.decimals)
        return _plain(raw) if value is None else value

    def write(self, value):
        return "null" if value is None else _fixed(value, self.decimals)

    def _problems(self, value, path):
        if not _is_int(value):
            yield FORM, "%s: not an integer" % path
        elif not self.lo <= value <= self.hi:
            yield RANGE, "%s: out of range" % path


class _Bool(_Leaf):
    def _problems(self, value, path):
        if not isinstance(value, bool):
            yield FORM, "%s: not true or false" % path


class _True(_Bool):
    def _problems(self, value, path):
        if value is not True:
            yield FORM, "%s: not true" % path


class _Text(_Leaf):
    def _problems(self, value, path):
        if not isinstance(value, str):
            yield FORM, "%s: not a string" % path
        elif not value:
            yield RANGE, "%s: empty" % path


class _Word(_Leaf):
    def __init__(self, words, null=False, severity=RANGE):
        super().__init__(null)
        self.words, self.severity = words, severity

    def _problems(self, value, path):
        if not isinstance(value, str):
            yield FORM, "%s: not a string" % path
        elif value not in self.words:
            yield self.severity, "%s: unknown word" % path


class _Time(_Leaf):
    def read(self, raw, path, unknown):
        if isinstance(raw, str) and TIME_FORM.fullmatch(raw):
            try:
                when = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                return raw
            return (when - EPOCH) // timedelta(seconds=1)
        return _plain(raw)

    def write(self, value):
        if value is None:
            return "null"
        return '"%sZ"' % (EPOCH + timedelta(seconds=value)).replace(tzinfo=None).isoformat()

    def _problems(self, value, path):
        if not _is_int(value) or not 0 <= value <= MAX_TIME:
            yield FORM, "%s: not a time" % path


class _Unreadable(_Leaf):
    """A value whose scale is not known, because its alarm is not known."""

    def _problems(self, value, path):
        yield FORM, "%s: scale not known" % path


class _Obj:
    """An object. `names` maps each name to its specification, in order.

    `other` is the specification for names that are not listed; without it they
    are unknown. `flag` is the problem to report for such a name, if any.
    """

    def __init__(self, names, optional=(), null=False, other=None, flag=None):
        self.names, self.optional, self.null = names, frozenset(optional), null
        self.other, self.flag = other, flag

    def pick(self, value):
        """Return the specification that applies to this value."""
        return self

    def read(self, raw, path, unknown):
        if not isinstance(raw, dict):
            return _plain(raw)
        spec = self.pick(raw)
        out = {}
        for name, part in spec.names.items():
            if name in raw:
                out[name] = part.read(raw[name], path + name + ".", unknown)
            elif name not in spec.optional:
                out[name] = None
        for name in raw:
            if name not in spec.names:
                if spec.other:
                    out[name] = spec.other.read(raw[name], path + name + ".", unknown)
                else:
                    unknown[path + name] = _plain(raw[name])
        return out

    def write(self, value):
        if value is None:
            return "null"
        spec = self.pick(value)
        parts = [(name, part) for name, part in spec.names.items() if name in value]
        if spec.other:
            parts += [(name, spec.other) for name in value if name not in spec.names]
        return "{%s}" % ",".join(
            "%s:%s" % (json.dumps(name), part.write(value[name])) for name, part in parts)

    def problems(self, value, path):
        if value is None and self.null:
            return
        if not isinstance(value, dict):
            yield FORM, "%s: %s" % (path or "record", "missing" if value is None else "not an object")
            return
        spec = self.pick(value)
        prefix = path + "." if path else ""
        for name, part in spec.names.items():
            if name in value:
                yield from part.problems(value[name], prefix + name)
            elif name not in spec.optional:
                yield FORM, "%s: missing" % (prefix + name)
        for name in value:
            if name in spec.names:
                continue
            if not isinstance(name, str) or not spec.other:
                yield FORM, "%s%s: unknown name" % (prefix, name)
                continue
            if spec.flag:
                yield RANGE, "%s%s: %s" % (prefix, name, spec.flag)
            yield from spec.other.problems(value[name], prefix + name)


class _Device(_Obj):
    """A device group. A device that is not installed has only its state."""

    def pick(self, value):
        if value.get("state") == "not_installed":
            return _Obj({"state": self.names["state"]})
        return self


class _Live(_Obj):
    def pick(self, value):
        absent = set()
        for group in registry.DEVICE_GROUPS:
            names = {f.name for f in REG.fields.values() if f.live and f.group == group}
            if not names & set(value):
                absent |= names
        return _Obj({n: part for n, part in self.names.items() if n not in absent})


class _Event(_Obj):
    """An event. Its names depend on event_name, and for alarms on the alarm."""

    def pick(self, value):
        names, optional = dict(self.names), set()
        event = value.get("event_name")
        extra = REG.events.get(event, ()) if isinstance(event, str) else ()
        special = {}
        if event in ("alarm_raised", "alarm_cleared"):
            word = value.get("alarm")
            alarm = REG.alarms.get(word) if isinstance(word, str) else None
            if alarm is None:
                special = dict.fromkeys(("value", "threshold", "fault_code"), _Unreadable())
                optional = {"threshold", "fault_code"}
            else:
                special = dict.fromkeys(("value", "threshold", "fault_code"), _alarm_value(alarm))
                unused = "threshold" if alarm.name.endswith("_fault") else "fault_code"
                extra = [n for n in extra if n != unused]
        elif event == "mode_changed" and value.get("source") != "remote":
            extra = [n for n in extra if n != "request"]
        elif event == "clock_set":
            special = {"source": _Word(REG.clock_sources)}
        elif event == "device_changed":
            special = {"previous": _Word(REG.device_states)}
        for name in extra:
            names[name] = special.get(name) or _EVENT_PARTS[name]
        return _Obj(names, optional)


def _count(lo=0, hi=U32, null=False):
    return _Num(0, lo, hi, null)


def _alarm_value(alarm):
    """`value`, `threshold`, and `fault_code` of an alarm event."""
    field = REG.fields.get(alarm.source)
    if field is None or field.decimals is None:
        return _count()  # seconds
    return _Num(field.decimals, field.lo, field.hi)


def _levels(alarm):
    field = REG.fields.get(alarm.source)
    if field is None or field.decimals is None:
        decimals, lo, hi = 0, alarm.lo, alarm.hi
    else:
        decimals, lo, hi = field.decimals, field.lo, field.hi
    return {"raise": _Num(decimals, alarm.lo, alarm.hi), "clear": _Num(decimals, lo, hi),
            "delay_s": _count(0, MAX_DELAY_S)}


def _field(field, null=True):
    if field.unit == "bool":
        return _Bool(null)
    if field.unit == "word":
        return _Word(REG.ac_sources, null)
    return _Num(field.decimals, field.lo, field.hi, null)


def _backfill_field(field):
    decimals, lo, hi = field.decimals, field.lo, field.hi
    if field.name in WHOLE_DEGREES:
        unit = 10 ** decimals
        decimals, lo, hi = 0, _div_round(lo, unit), _div_round(hi, unit)
    elif field.name == "battery_a":
        lo, hi = max(lo, -BACKFILL_A_LIMIT), min(hi, BACKFILL_A_LIMIT)
    return field._replace(decimals=decimals, lo=lo, hi=hi)


def _div_round(value, unit):
    """Divide by a positive unit, rounding to nearest (halves away from zero)."""
    size = (abs(value) + unit // 2) // unit
    return -size if value < 0 else size


def _group(kind, group):
    names = {}
    if group in registry.DEVICE_GROUPS:
        names["state"] = _Word(REG.device_states)
        if kind != "backfill_minute":
            names["age_s"] = _count(null=True)
        if kind != "status":
            names["coverage_pct"] = _count(0, 100)
    for field in REG.fields.values():
        if field.group != group:
            continue
        if kind == "status":
            names[field.name] = _field(field)
            continue
        parts = field.backfill
        if kind == "minute":
            parts = registry.BACKFILL_KINDS[field.minute]
        else:
            field = _backfill_field(field)
        if parts == ("last",):
            names[field.name] = _field(field)
        elif parts:
            names[field.name] = _Obj({p: _field(field, null=False) for p in parts}, null=True)
    if group == "totals":
        names["reset_count"] = _count()
    return _Device(names) if group in registry.DEVICE_GROUPS else _Obj(names)


def _groups(kind):
    return {g: _group(kind, g) for g in REG.groups if g != "totals" or kind == "status"}


def _outbound(kind, seq=False):
    names = {"v": _count(REG.version, REG.version), "message": _Word((kind,), severity=FORM),
             "boot": _count(1)}
    if seq:
        names["seq"] = _count(1)
    names.update(time=_Time(null=True), time_uncertain=_Bool(), uptime_s=_count())
    return names


def _inbound(kind):
    return {"v": _count(REG.version, REG.version), "message": _Word((kind,), severity=FORM),
            "request": _count(), "time": _Time(), "expires": _Time()}


_MODE = _Word(REG.modes)
_ACTIVE = _Obj({a: _True() for a in REG.alarms}, REG.alarms)
_NOT_VALID = _Obj({f: _Obj({"state": _Word(REG.states), "age_s": _count()}, ("age_s",))
                   for f in REG.fields}, REG.fields)
_SETTABLE = {a.name: a for a in REG.alarms.values() if a.settable}
_PARTS = ("raise", "clear", "delay_s")

_EVENT_PARTS = {
    "alarm": _Word(REG.alarms, severity=FORM),
    "level": _Word(REG.levels),
    "active_s": _count(),
    "mode": _MODE,
    "previous": _MODE,
    "source": _Word(REG.mode_sources),
    "request": _count(),
    "result": _Word(REG.results),
    "group": _Word(registry.DEVICE_GROUPS),
    "state": _Word(REG.device_states),
    "input": _Word(tuple(f.name for f in REG.fields.values() if f.group == "inputs")),
    "value": _Bool(),
    "reset_reason": _Text(),
    "firmware": _Text(),
    "step_s": _count(-U32),
    "outage_s": _count(),
    "waiting": _count(),
    "lost": _count(),
    "revision": _count(),
    "soc_pct": _field(REG.fields["soc_pct"], null=False),
}


def _minute(kind):
    return _Obj(dict(_outbound(kind, seq=True), mode=_MODE, window_s=_count(1, MAX_WINDOW_S),
                     **_groups(kind), alarms=_ACTIVE, not_valid=_NOT_VALID))


def _status():
    alarm = _Obj({"level": _Word(REG.levels), "active_s": _count()})
    system = _Obj({
        "firmware": _Text(), "reset_reason": _Text(), "counter_id": _count(),
        "backfill_waiting": _count(), "backfill_lost": _count(),
        "live_s_left": _count(0, MAX_LIVE_S)})
    return _Obj(dict(_outbound("status"), reason=_Word(REG.reasons), mode=_MODE,
                     **_groups("status"), alarms=_Obj({a: alarm for a in REG.alarms}, REG.alarms),
                     not_valid=_NOT_VALID, system=system))


def _live():
    fields = {f.name: _field(f) for f in REG.fields.values() if f.live}
    return _Live(dict(_outbound("live"), mode=_MODE, **fields,
                      alarms=_ACTIVE, not_valid=_NOT_VALID))


def _event(kind):
    return _Event(dict(_outbound(kind, seq=True),
                       event_name=_Word(REG.events, severity=FORM)))


def _config():
    soc = REG.fields["soc_pct"]
    thresholds = {}
    for name, alarm in _SETTABLE.items():
        used = zip(_PARTS, (alarm.raise_, alarm.clear, alarm.delay_s))
        levels = _levels(alarm)
        thresholds[name] = _Obj({p: levels[p] for p, value in used if value is not None})
    word = _Word(REG.results)
    # A refused request may name an alarm that does not exist.
    rejected = _Obj({a: word for a in REG.alarms}, REG.alarms, other=word)
    return _Obj(dict(_outbound("config"), revision=_count(), request=_count(null=True),
                     result=_Word(REG.results, null=True), rejected=rejected,
                     reserve_target_pct=_Num(soc.decimals, soc.lo, soc.hi),
                     thresholds=_Obj(thresholds)))


def _in_thresholds():
    # Unknown alarms stay in place, so that the device can refuse them by name.
    other = _Obj({p: _count(-U32) for p in _PARTS}, _PARTS)
    thresholds = _Obj({n: _Obj(_levels(a), _PARTS) for n, a in _SETTABLE.items()}, _SETTABLE,
                      other=other, flag="not a settable alarm")
    return _Obj(dict(_inbound("in_thresholds"), thresholds=thresholds))


_SPECS = {
    "minute": _minute("minute"),
    "status": _status(),
    "live": _live(),
    "event": _event("event"),
    "config": _config(),
    "backfill_minute": _minute("backfill_minute"),
    "backfill_event": _event("backfill_event"),
    "in_live": _Obj(_inbound("in_live")),
    "in_thresholds": _in_thresholds(),
    "in_mode": _Obj(dict(_inbound("in_mode"), mode=_MODE)),
}


def _spec(kind):
    if kind not in KINDS:
        raise ValueError("unknown message: %s" % (kind,))
    return _SPECS[kind]


def _values(record):
    """Return the field values in a record, from the groups and the top level."""
    out = {n: v for n, v in record.items() if n in REG.fields}
    for group in REG.groups:
        if isinstance(record.get(group), dict):
            out.update((n, v) for n, v in record[group].items() if n in REG.fields)
    return out


def _validity(kind, record):
    """Compare the values of a record with its `not_valid`."""
    not_valid = record.get("not_valid")
    if not isinstance(not_valid, dict):
        return
    values = _values(record)
    for name, value in values.items():
        if value is None and name not in not_valid:
            yield FORM, "%s: null without a not_valid entry" % name
    for name, entry in not_valid.items():
        if name not in REG.fields or not isinstance(entry, dict):
            continue
        never = entry.get("state") == "never"
        if name not in values:
            yield RANGE, "not_valid.%s: the value is not in this message" % name
        elif values[name] is not None and never:
            yield FORM, "%s: has a value but was never received" % name
        elif values[name] is not None and kind in ("status", "live"):
            yield RANGE, "%s: has a value but is not valid" % name
        if never and "age_s" in entry:
            yield RANGE, "not_valid.%s: age of a value never received" % name
        elif not never and "age_s" not in entry and kind != "backfill_minute":
            yield RANGE, "not_valid.%s: no age" % name


def _problems(kind, record):
    spec = _spec(kind)
    if not isinstance(record, dict):
        yield FORM, "record: not an object"
        return
    record = {n: v for n, v in record.items() if n != UNKNOWN}
    yield from spec.problems(record, "")
    if "not_valid" in spec.names:
        yield from _validity(kind, record)


def check(kind, record):
    """Return a list of problems. An empty list means the record is valid."""
    return [text for _, text in _problems(kind, record)]


def build(kind, record):
    """Return the JSON text of a record. Raise ValueError if its form is wrong."""
    wrong = [text for severity, text in _problems(kind, record) if severity == FORM]
    if wrong:
        raise ValueError("%s: %s" % (kind, "; ".join(wrong)))
    return _spec(kind).write(record)


def _not_json(word):
    raise ValueError("not JSON: " + word)


def parse(kind, text):
    """Return the record in a JSON text. Raise ValueError if it is not an object."""
    spec = _spec(kind)
    try:
        raw = json.loads(text, parse_float=_Real, parse_constant=_not_json)
    except RecursionError:
        raise ValueError("nested too deeply") from None
    if not isinstance(raw, dict):
        raise ValueError("not a JSON object")
    unknown = {}
    record = spec.read(raw, "", unknown)
    if "not_valid" in spec.names and isinstance(record["not_valid"], dict):
        _drop_not_valid(kind, record)
    if unknown:
        record[UNKNOWN] = unknown
    return record


def _drop_not_valid(kind, record):
    """`not_valid` decides: a value listed there is None, whatever arrived.

    A minute value may be valid for part of the window, so there only a value
    that was never received is dropped.
    """
    places = [record] + [record[g] for g in REG.groups if isinstance(record.get(g), dict)]
    for name, entry in record["not_valid"].items():
        never = isinstance(entry, dict) and entry.get("state") == "never"
        if name in REG.fields and (never or kind in ("status", "live")):
            for place in places:
                if name in place:
                    place[name] = None


def topic(label, kind):
    _spec(kind)
    if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", label):
        raise ValueError("bad device label")
    return "tm/%s/%s" % (label, REG.topics[kind].suffix)


def reduce(record):
    """Return the backfill_minute record for a minute record.

    Ages do not survive the outage buffer, including those in `not_valid`.
    """
    if record.get("message") != "minute":
        raise ValueError("not a minute record")
    out = {n: v for n, v in record.items() if n not in REG.groups and n != UNKNOWN}
    out["message"] = "backfill_minute"
    for group in REG.groups:
        if group in record:
            names = _SPECS["backfill_minute"].names[group].names
            out[group] = {n: _reduce_value(n, v, names[n])
                          for n, v in record[group].items() if n in names}
    left = _values(out)
    out["alarms"] = dict(record["alarms"])
    out["not_valid"] = {n: {"state": entry["state"]}
                        for n, entry in record["not_valid"].items() if n in left}
    return out


def _reduce_value(name, value, spec):
    if value is None:
        return None
    if isinstance(spec, _Obj):
        value = {part: value[part] for part in spec.names}
    if name == "battery_a":
        return {part: max(-BACKFILL_A_LIMIT, min(BACKFILL_A_LIMIT, n))
                for part, n in value.items()}
    if name in WHOLE_DEGREES:
        return _div_round(value, 10 ** REG.fields[name].decimals)
    return value
