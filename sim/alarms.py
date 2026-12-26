"""Alarm engine: raises and clears the alarms in the registry.

Call Engine.update once per second. Values and levels are scaled integers.

- The raise condition must hold for the delay. An alarm clears as soon as the
  clear condition is met; only device-lost alarms wait before they clear.
- An alarm whose source is None keeps its state, and its delay pauses.
- An active alarm clears when the mode, or a device that is not installed,
  makes it not apply.
- In an event, `value` is the source field and `threshold` is in the same scale:
  minutes for soc_not_synced, a state of charge for reserve_low. For device-lost
  alarms and shore_lost both are seconds. Device faults have `fault_code` and no
  `threshold`. `value` is never None.
- Every device fault is a warning.

Values marked [A] are assumptions, not measurements.
"""
from telemetry.registry import DEVICE_GROUPS

DAY_S = 86400
DAY_MIN = 1440
STORAGE_SYNC_DAYS = 75
NO_LOAD = -1  # runtime_15_min without a load: longer than any level
MAX_DELAY_S = 3600  # longest delay a request may set [A]

# Dusk and dawn from PV voltage, in the scale of pv_v [A].
DARK_BELOW = 100
LIGHT_FROM = 150
LIGHT_HOLD_S = 600

FAULT_LEVEL = "warning"  # every device fault; the registry leaves the level open

PARTS = ("raise", "clear", "delay_s")
LOST = {g + "_lost": g for g in DEVICE_GROUPS}
FAULTS = {g + "_fault": g for g in DEVICE_GROUPS}
NEVER_RAISED = ("pack_offline", "not_charging")


class _Timer:
    """Seconds for which a condition has held. None pauses the count."""

    def __init__(self):
        self.held = None
        self._last = None

    def update(self, now_s, condition):
        if condition is not None:
            if not condition:
                self.held = None
            elif self.held is None:
                self.held = 0
            else:
                self.held += now_s - self._last
        self._last = now_s

    def reached(self, seconds):
        return self.held is not None and self.held >= seconds


class _Daylight:
    """Finds dusk and dawn from PV voltage."""

    def __init__(self):
        self.light = None  # unknown until one state has held
        self._bright = _Timer()
        self._dark = _Timer()
        self._checked_s = 0  # dark time already covered by a dusk check

    def update(self, now_s, pv_v):
        """Return True once at dusk, and once per further day without light."""
        known = pv_v is not None
        self._bright.update(now_s, pv_v >= LIGHT_FROM if known else None)
        self._dark.update(now_s, pv_v < DARK_BELOW if known else None)
        if self._dark.held is None:
            self._checked_s = 0
        if self._bright.reached(LIGHT_HOLD_S):
            self.light = True
        elif self.light and self._dark.reached(LIGHT_HOLD_S):
            self.light = False
            self._checked_s = self._dark.held
            return True
        elif self._dark.reached(self._checked_s + DAY_S):
            # A dead or disconnected panel never shows a dusk.
            self._checked_s = self._dark.held
            return True
        return False


class _Reading:
    """What one alarm sees now. A condition of None means not known."""

    def __init__(self, raise_if, clear_if, value, threshold=None, delay_s=0, clear_s=0):
        self.raise_if = raise_if
        self.clear_if = clear_if
        self.value = value  # None: the seconds for which raise_if has held
        self.threshold = threshold
        self.delay_s = delay_s
        self.clear_s = clear_s


UNKNOWN = _Reading(None, None, None)


class _State:
    def __init__(self):
        self.level = None  # None: not active
        self.since_s = None
        self.value = None
        self.raising = _Timer()
        self.clearing = _Timer()


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class Engine:
    def __init__(self, reg, thresholds=None, reserve_target=800):
        """`thresholds` holds stored settings, in the form thresholds() returns."""
        self._reg = reg
        self._reserve_target = reserve_target
        self._levels = {}
        for a in reg.alarms.values():
            if a.settable:
                parts = zip(PARTS, (a.raise_, a.clear, a.delay_s))
                self._levels[a.name] = {p: n for p, n in parts if n is not None}
        self._states = {n: _State() for n in reg.alarms if n not in NEVER_RAISED}
        self._daylight = _Daylight()
        if thresholds:
            result, rejected = self.apply({"thresholds": thresholds})
            if result != "applied":
                raise ValueError("stored thresholds: %s %s" % (result, rejected))

    def active(self):
        """Active alarms: name to (level, time raised)."""
        return {n: (s.level, s.since_s) for n, s in self._states.items() if s.level}

    def thresholds(self):
        return {name: dict(parts) for name, parts in self._levels.items()}

    # Evaluation

    def update(self, now_s, snapshot, mode, device_states):
        """Evaluate every alarm; return the bodies of the events to send."""
        events = []
        for name, state in self._states.items():
            if not self._applies(name, mode, device_states):
                if name == "no_solar":
                    self._daylight = _Daylight()
                if state.level:
                    events.append(self._clear(name, state, now_s))
                state.raising, state.clearing = _Timer(), _Timer()
                continue
            r = self._read(name, now_s, snapshot, mode, device_states)
            state.raising.update(now_s, r.raise_if)
            state.clearing.update(now_s, r.clear_if)
            if r.value is not None:
                state.value = r.value
            elif r.raise_if is not None:
                state.value = state.raising.held or 0
            if state.level:
                if r.clear_if and state.clearing.reached(r.clear_s):
                    events.append(self._clear(name, state, now_s))
            elif r.raise_if and state.raising.reached(r.delay_s):
                events.append(self._raise(name, state, now_s, r.threshold))
        return events

    def _applies(self, name, mode, device_states):
        alarm = self._reg.alarms[name]
        group = LOST.get(name) or self._reg.fields[alarm.source].group
        return mode in alarm.modes and device_states.get(group) != "not_installed"

    def _raise(self, name, state, now_s, threshold):
        state.level = self._reg.alarms[name].level or FAULT_LEVEL
        state.since_s = now_s
        event = {"event_name": "alarm_raised", "alarm": name,
                 "level": state.level, "value": state.value}
        if name in FAULTS:
            event["fault_code"] = state.value
        else:
            event["threshold"] = threshold
        return event

    def _clear(self, name, state, now_s):
        event = {"event_name": "alarm_cleared", "alarm": name, "level": state.level,
                 "value": state.value, "active_s": now_s - state.since_s}
        state.level = state.since_s = None
        return event

    def _read(self, name, now_s, snapshot, mode, device_states):
        if name in LOST:
            return self._read_lost(name, snapshot, device_states)
        if name == "shore_lost":
            return self._read_shore(snapshot)
        value = snapshot.get(self._reg.alarms[name].source)
        if name == "no_solar":
            return self._read_solar(now_s, value, snapshot.get("pv_v"))
        if value is None:
            return UNKNOWN
        if name in FAULTS:
            return _Reading(value != 0, value == 0, value)
        levels = self._levels[name]
        if name == "soc_not_synced":
            days = STORAGE_SYNC_DAYS if mode == "storage" else levels["raise"]
            limit = days * DAY_MIN
            return _Reading(value > limit, value <= limit, value, limit)
        start, stop = levels["raise"], levels["clear"]
        if name == "reserve_low":
            start, stop = self._reserve_target - start, self._reserve_target - stop
        if name == "runtime_short" and value == NO_LOAD:
            return _Reading(False, True, value)
        if stop > start:
            return _Reading(value < start, value > stop, value, start, levels["delay_s"])
        return _Reading(value > start, value < stop, value, start, levels["delay_s"])

    def _read_lost(self, name, snapshot, device_states):
        """A device is heard while it is online and any of its values is fresh.

        The device state alone turns to lost only after 60 s, which would add to
        the delay of the alarm.
        """
        group = LOST[name]
        if group not in device_states:
            return UNKNOWN
        values = [snapshot[f.name] for f in self._reg.fields.values()
                  if f.group == group and f.name in snapshot]
        heard = device_states[group] == "online" and (
            not values or any(v is not None for v in values))
        levels = self._levels[name]
        return _Reading(not heard, heard, None, levels["raise"], levels["raise"], levels["clear"])

    def _read_shore(self, snapshot):
        ac_on, inverter = snapshot.get("ac_on"), snapshot.get("inverter_cmd")
        if ac_on:
            off = False
        elif ac_on is None or inverter is None:
            off = None
        else:
            off = not inverter
        seconds = self._levels["shore_lost"]["raise"]
        return _Reading(off, ac_on, None, seconds, seconds)

    def _read_solar(self, now_s, today_wh, pv_v):
        dusk = self._daylight.update(now_s, pv_v)
        if today_wh is None or pv_v is None:
            return UNKNOWN
        limit = self._levels["no_solar"]["raise"]
        return _Reading(dusk and today_wh < limit, self._daylight.light is True, today_wh, limit)

    # Threshold requests

    def apply(self, request):
        """Apply an in_thresholds record, whole or not at all.

        Return (result, rejected). `rejected` maps each refused alarm to its
        reason; the result is the first of them. A part that is missing or None
        keeps its present setting.
        """
        wanted = request.get("thresholds") if isinstance(request, dict) else None
        if not isinstance(wanted, dict) or not wanted:
            return "malformed", {}
        merged, rejected = {}, {}
        for name, parts in wanted.items():
            problem = self._problem(name, parts)
            if problem:
                rejected[name] = problem
            else:
                merged[name] = self._merge(name, parts)
        if rejected:
            return next(iter(rejected.values())), rejected
        self._levels.update(merged)
        return "applied", {}

    def _merge(self, name, parts):
        return dict(self._levels[name], **{p: n for p, n in parts.items() if n is not None})

    def _problem(self, name, parts):
        """Return the reason to refuse new levels for one alarm, or None."""
        if name not in self._reg.alarms:
            return "unknown_alarm"
        alarm = self._reg.alarms[name]
        if not alarm.settable:
            return "not_allowed"
        if not isinstance(parts, dict):
            return "malformed"
        given = {p: n for p, n in parts.items() if n is not None}
        if not given or not set(given) <= set(self._levels[name]) \
                or not all(map(_is_int, given.values())):
            return "malformed"
        new = self._merge(name, parts)
        if not alarm.lo <= new["raise"] <= alarm.hi or not 0 <= new.get("delay_s", 0) <= MAX_DELAY_S:
            return "out_of_range"
        if "clear" not in new:
            return None
        start, stop = new["raise"], new["clear"]
        if name in LOST:  # two durations, in no order
            return None if alarm.lo <= stop <= alarm.hi else "out_of_range"
        if start == stop or (stop > start) != (alarm.clear > alarm.raise_):
            return "wrong_order"
        # The source must be able to pass the clear level, or the alarm never clears.
        field = self._reg.fields[alarm.source]
        if name == "reserve_low":
            reachable = stop >= 0 and self._reserve_target - stop < field.hi
        else:
            reachable = field.lo < stop < field.hi
        return None if reachable else "out_of_range"
