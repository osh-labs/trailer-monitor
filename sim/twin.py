"""The firmware's reporting logic: samples in, message records out.

The owner calls tick() once per second. Requests made between ticks (mode,
clock, live view, status) take effect at the next tick, before its samples.
Records use the record form of PLAN.md. Values marked [A] are assumptions.

A window covers the ticks from its start up to, but not including, the tick
that closes it. The closing tick's time is the end of the window.
"""
from collections import deque
from typing import NamedTuple

from sim.fixedpoint import Rng, clamp, div_round
from telemetry.registry import DEVICE_GROUPS

FIRMWARE = "0.3.0"  # [A]
WINDOW_MS = 60000
STORAGE_WINDOW_MS = 300000
STATUS_MS = 300000
STATUS_GAP_MS = 5000
LIVE_MS = 5000
LIVE_FOR_MS = 600000
SAVE_MS = 600000
LOST_MS = 60000
FINAL_SOC = 100  # 10.0%
FINAL_REARM_SOC = 150  # a new final status is possible above this [A]

# A pending status takes the first of these that was asked for.
REASON_ORDER = ("final", "connect", "alarm", "change", "interval")
NOT_LIMITED = ("final", "connect")  # sent without the 5 s gap

ENERGY = ("solar_wh", "orion_wh", "load_wh")
UNITS_PER_WH = 3600 * 100000  # mV times 0.01 A for one second

NEVER = ("never", None, None)


class Out(NamedTuple):
    kind: str  # "minute", "status", "live", or "event"
    record: dict


class _Average:
    """Running sum over the last `size` seconds. None counts as no sample."""

    def __init__(self, size):
        self._size = size
        self._items = deque()
        self.total = 0
        self.count = 0

    def add(self, value):
        self._items.append(value)
        self._count(value, 1)
        if len(self._items) > self._size:
            self._count(self._items.popleft(), -1)

    def _count(self, value, sign):
        if value is not None:
            self.total += sign * value
            self.count += sign


class Twin:
    """One run of the firmware, from boot to restart.

    `nvs` is changed in place: boot, counter_id, mode, reset_count, and the
    energy totals. Other names in it, such as thresholds, are left alone. A
    counter_id already in `nvs` is kept, so the owner can choose it.
    """

    def __init__(self, reg, nvs, rtc_valid):
        self._reg = reg
        self._nvs = nvs
        self._rtc_valid = rtc_valid
        nvs["boot"] = nvs.get("boot", 0) + 1
        nvs.setdefault("counter_id", Rng(1).next_u64() >> 32)
        nvs.setdefault("reset_count", 0)
        nvs.setdefault("mode", "not_set")
        self._energy = {n: nvs.setdefault(n, 0) * UNITS_PER_WH for n in ENERGY}
        self.mode = nvs["mode"]

        # Set by the owner. reset_reason must be set before the first tick.
        self.reset_reason = "power_on"
        self.alarm_hook = lambda now_s, snapshot, mode, device_states: []
        self.active_alarms = lambda: {}  # name: (level, since_s)
        self.link_stats = lambda: {"waiting": 0, "lost": 0}

        self._by_group = {g: [f for f in reg.fields.values() if f.group == g]
                          for g in reg.groups}
        self._live_fields = [f for f in reg.fields.values() if f.live]
        self._amm = [f.name for f in reg.fields.values() if f.minute == "amm"]
        self._last = [f.name for f in reg.fields.values()
                      if f.minute == "last"]

        self._now_ms = None  # time of the last tick
        self._boot_ms = None
        self._seq = 0
        self._utc_offset_s = None
        self._certain = False
        self._new_clock = None
        self._queue = []  # event bodies waiting for the next tick
        self._out = []

        self._view = {}  # field name: (state, value, age_s)
        self._devices = {}  # group: (device state, age_s)
        self._inputs = {}
        self._input_ms = {}  # input: time of the last reading
        self._load_15 = _Average(15 * 60)
        self._load_60 = _Average(60 * 60)
        self._final_sent = False

        self._close_early = False
        self._status_reasons = set()
        self._last_status_ms = None
        self._next_status_ms = None
        self._live_until_ms = None
        self._next_live_ms = None
        self._next_save_ms = None

    # Requests

    def set_mode(self, name, source="local", request=None):
        """Set the operating mode and return a result word."""
        if source not in self._reg.mode_sources:
            raise ValueError("unknown mode source: " + source)
        remote = source == "remote"
        if remote and request is None:
            raise ValueError("a remote request needs its number")
        result = "applied"
        if name not in self._reg.modes:
            result = "unknown_mode"
        elif remote and name == "bypass":
            result = "not_allowed"
        if result != "applied":
            if remote:
                self.post_event("request_rejected", request=request,
                                result=result)
            return result
        previous = self.mode
        if name == previous and not remote:
            return result
        if name != previous:
            self.mode = self._nvs["mode"] = name
            self._close_early = True
        # A remote request is answered even if the mode stays the same.
        extra = {"request": request} if remote else {}
        self.post_event("mode_changed", mode=name, previous=previous,
                        source=source, **extra)
        self.request_status("change")
        return result

    def set_clock(self, utc_s, source):
        """Set the clock. `utc_s` is the time at the next tick.

        Time from the RTC stays uncertain, and is ignored if the RTC was not
        valid at boot or the clock already has network time.
        """
        if source not in self._reg.clock_sources:
            raise ValueError("unknown clock source: " + source)
        if source == "rtc":
            waiting = self._new_clock and self._new_clock[1] != "rtc"
            if not self._rtc_valid or self._certain or waiting:
                return
        self._new_clock = (utc_s, source)

    def request_live(self, now_ms):
        """Start or extend live reporting."""
        if self._live_until_ms is None or now_ms >= self._live_until_ms:
            self._next_live_ms = now_ms
        self._live_until_ms = now_ms + LIVE_FOR_MS

    def request_status(self, reason):
        if reason not in self._reg.reasons:
            raise ValueError("unknown reason: " + reason)
        self._status_reasons.add(reason)

    def post_event(self, event_name, **extra):
        """Queue an event for the next tick.

        The owner uses this for events that start outside the twin, such as
        link_restored and thresholds_changed.
        """
        if event_name not in self._reg.events:
            raise ValueError("unknown event: " + event_name)
        self._queue.append(dict(event_name=event_name, **extra))

    def stop(self):
        """Clean stop: store the energy totals."""
        self._save()

    # Results

    def snapshot(self):
        """Every field at the last tick. None if not valid or not installed."""
        return {n: self._view.get(n, NEVER)[1] for n in self._reg.fields}

    def header(self, message):
        """The common names of a message created at the last tick."""
        now_s = self._now_ms // 1000
        offset = self._utc_offset_s
        return {
            "v": self._reg.version, "message": message,
            "boot": self._nvs["boot"],
            "time": None if offset is None else now_s + offset,
            "time_uncertain": not self._certain,
            "uptime_s": (self._now_ms - self._boot_ms) // 1000,
        }

    def tick(self, now_ms, samples, inputs, link_age):
        """Process one second and return the records it produced.

        `inputs` holds ac_on and inverter_cmd, missing or None if not read.
        `link_age` maps a device group to the milliseconds since
        its last frame, or None. A group without samples is not installed.
        """
        self._out = []
        self._now_ms = now_ms
        if self._boot_ms is None:
            self._start()
        self._apply_clock()

        length = (STORAGE_WINDOW_MS if self._win_mode == "storage"
                  else WINDOW_MS)
        if self._close_early or now_ms - self._win_start_ms >= length:
            if self._win_ticks:
                self._emit_minute()
            self._open_window()
        queued, self._queue = self._queue, []
        for body in queued:
            self._emit_event(body)

        self._read(samples, inputs, link_age)
        self._derive()
        self._count_window()
        self._run_alarms()
        self._check_final()

        if now_ms >= self._next_status_ms:
            self._next_status_ms += STATUS_MS
            self.request_status("interval")
        self._send_status()
        if self._live_until_ms is not None and (
                self._next_live_ms <= now_ms < self._live_until_ms):
            self._next_live_ms = now_ms + LIVE_MS
            self._emit_live()
        if now_ms >= self._next_save_ms:
            self._next_save_ms += SAVE_MS
            self._save()
        return self._out

    # Steps of a tick

    def _start(self):
        self._boot_ms = self._now_ms
        self._next_status_ms = self._now_ms + STATUS_MS
        self._next_save_ms = self._now_ms + SAVE_MS
        self._open_window()
        self._queue.insert(0, {
            "event_name": "boot", "reset_reason": self.reset_reason,
            "firmware": FIRMWARE})

    def _apply_clock(self):
        if self._new_clock is None:
            return
        utc_s, source = self._new_clock
        self._new_clock = None
        offset = utc_s - self._now_ms // 1000
        # Without an earlier time there is no step to report.
        first = self._utc_offset_s is None
        step_s = 0 if first else offset - self._utc_offset_s
        certain = source != "rtc"
        if first or step_s or certain != self._certain:
            self.post_event("clock_set", source=source, step_s=step_s)
        self._utc_offset_s = offset
        self._certain = certain

    def _read(self, samples, inputs, link_age):
        """Take the samples; mark old values stale; report changes."""
        stale_s = self._reg.stale_s
        fields = self._reg.fields
        view = {}
        installed = set()
        for name, s in samples.items():
            group = fields[name].group
            installed.add(group)
            age_s = None if s.age_ms is None else s.age_ms // 1000
            if s.state == "valid" and s.age_ms > stale_s[group] * 1000:
                view[name] = ("stale", None, age_s)
            else:
                view[name] = (s.state, s.value, age_s)
        for f in self._by_group["inputs"]:
            value = inputs.get(f.name)
            if value is not None:
                self._input_ms[f.name] = self._now_ms
                view[f.name] = ("valid", value, 0)
            elif f.name in self._input_ms:
                age_ms = self._now_ms - self._input_ms[f.name]
                view[f.name] = ("unavailable", None, age_ms // 1000)
            else:
                view[f.name] = NEVER
        self._view = view

        self._fresh = []
        for group in DEVICE_GROUPS:
            age_ms = link_age.get(group)
            if group not in installed:
                now = ("not_installed", None)
            elif age_ms is None:
                now = ("lost", None)
            else:
                now = ("online" if age_ms < LOST_MS else "lost",
                       age_ms // 1000)
                if age_ms <= stale_s[group] * 1000:
                    self._fresh.append(group)
            before = self._devices.get(group, now)
            self._devices[group] = now
            if now[0] != before[0]:
                self._emit_event({
                    "event_name": "device_changed", "group": group,
                    "state": now[0], "previous": before[0]})
                self.request_status("change")
        for f in self._by_group["inputs"]:
            value = view[f.name][1]
            if value is None:
                continue
            if self._inputs.get(f.name, value) != value:
                self._emit_event({
                    "event_name": "input_changed", "input": f.name,
                    "value": value})
                self.request_status("change")
            self._inputs[f.name] = value

    def _derive(self):
        """Add the derived values and energy totals to the view."""
        view, reg = self._view, self._reg

        # A charger that is not installed adds no current.
        parts = [view.get("battery_a", NEVER)]
        for group, name in (("solar", "solar_a"), ("orion", "orion_out_a")):
            if self._devices[group][0] != "not_installed":
                parts.append(view[name])
        self._put("load_a", parts, lambda: (
            sum(p[1] for p in parts[1:]) - parts[0][1]))
        load = view["load_a"]
        self._load_15.add(load[1])
        self._load_60.add(load[1])

        soc = view.get("soc_pct", NEVER)
        for name, average in (("runtime_15_min", self._load_15),
                              ("runtime_60_min", self._load_60)):
            self._put(name, (soc, load), lambda: self._runtime(soc[1], average))
        amps = view.get("battery_a", NEVER)
        self._put("time_to_full_min", (soc, amps), lambda: (
            -1 if amps[1] <= 0
            else (1000 - soc[1]) * reg.capacity_ah * 6 // amps[1]))

        ac_on, inverter = view["ac_on"][1], view["inverter_cmd"][1]
        if ac_on is None or (ac_on and inverter is None):
            source = "unknown"
        elif not ac_on:
            source = "none"
        else:
            source = "inverter" if inverter else "shore"
        view["ac_source"] = ("valid", source, 0)

        # The controller sees the battery voltage if the shunt is silent.
        volts = view.get("battery_v", NEVER)[1]
        if volts is None:
            volts = (view.get("plc_v", NEVER)[1] or 0) * 10
        orion_volts = view.get("orion_out_v", NEVER)[1]
        for name, mv, amp_name in (("solar_wh", volts, "solar_a"),
                                   ("orion_wh", orion_volts, "orion_out_a"),
                                   ("load_wh", volts, "load_a")):
            amps = view.get(amp_name, NEVER)[1]
            if amps is not None and mv is not None:
                # Totals never decrease.
                self._energy[name] += max(0, mv * amps)
            view[name] = ("valid", self._energy[name] // UNITS_PER_WH, 0)

    def _put(self, name, parts, compute):
        """Store a derived value, or the worst state of its inputs."""
        bad = [p[0] for p in parts if p[0] != "valid"]
        if not bad:
            f = self._reg.fields[name]
            self._view[name] = ("valid", clamp(compute(), f.lo, f.hi), 0)
            return
        state = min(bad, key=self._reg.states.index)  # listed worst first
        age_s = None
        if state != "never":
            age_s = max(p[2] for p in parts)
        self._view[name] = (state, None, age_s)

    def _runtime(self, soc, average):
        left = soc - self._reg.soc_floors[self.mode]
        if left <= 0:
            return 0
        if average.total <= 0:
            return -1
        # 0.1% of the Ah, over 0.01 A, is in tenths of an hour: 6 minutes.
        return (left * self._reg.capacity_ah * 6 * average.count
                // average.total)

    def _open_window(self):
        self._win_start_ms = self._now_ms
        self._win_mode = self.mode
        self._win_ticks = 0
        self._win_fresh = dict.fromkeys(DEVICE_GROUPS, 0)
        self._win_amm = {}  # name: [sum, count, min, max]
        self._win_last = {}
        self._close_early = False

    def _count_window(self):
        self._win_ticks += 1
        for group in self._fresh:
            self._win_fresh[group] += 1
        for name in self._amm:
            value = self._view.get(name, NEVER)[1]
            if value is None:
                continue
            acc = self._win_amm.get(name)
            if acc is None:
                self._win_amm[name] = [value, 1, value, value]
                continue
            acc[0] += value
            acc[1] += 1
            if value < acc[2]:
                acc[2] = value
            if value > acc[3]:
                acc[3] = value
        for name in self._last:
            value = self._view.get(name, NEVER)[1]
            if value is not None:
                self._win_last[name] = value

    def _run_alarms(self):
        states = {g: d[0] for g, d in self._devices.items()}
        bodies = self.alarm_hook(
            self._now_ms // 1000, self.snapshot(), self.mode, states)
        for body in bodies:
            self._emit_event(body)
            self.request_status("alarm")

    def _check_final(self):
        soc = self._view.get("soc_pct", NEVER)[1]
        if soc is None:
            return
        if soc > FINAL_REARM_SOC:
            self._final_sent = False
        elif soc <= FINAL_SOC and not self._final_sent:
            self._final_sent = True
            self._emit_event({"event_name": "final_status", "soc_pct": soc})
            self.request_status("final")
            self._save()

    def _send_status(self):
        if not self._status_reasons:
            return
        reason = min(self._status_reasons, key=REASON_ORDER.index)
        last = self._last_status_ms
        if (reason not in NOT_LIMITED and last is not None
                and self._now_ms - last < STATUS_GAP_MS):
            return
        self._status_reasons.clear()
        self._last_status_ms = self._now_ms
        self._emit_status(reason)

    def _save(self):
        for name in ENERGY:
            self._nvs[name] = self._energy[name] // UNITS_PER_WH

    # Records

    def _emit_event(self, body):
        self._out.append(Out("event", dict(self._record_header("event"),
                                           **body)))

    def _record_header(self, message):
        self._seq += 1
        return dict(self.header(message), seq=self._seq)

    def _device_head(self, group):
        state, age_s = self._devices[group]
        if state == "not_installed":
            return {"state": state}
        return {"state": state, "age_s": age_s}

    def _not_valid(self, fields):
        out = {}
        for f in fields:
            state, _, age_s = self._view.get(f.name, ("valid", None, None))
            if state != "valid":
                out[f.name] = {"state": state}
                if state != "never":
                    out[f.name]["age_s"] = age_s
        return out

    def _emit_minute(self):
        """Report the window. The view is still that of its last tick."""
        rec = self._record_header("minute")
        rec["mode"] = self._win_mode
        rec["window_s"] = (self._now_ms - self._win_start_ms) // 1000
        sent = []
        for group, fields in self._by_group.items():
            fields = [f for f in fields
                      if f.minute is not None and f.name in self._view]
            if group in DEVICE_GROUPS:
                rec[group] = self._device_head(group)
                if not fields:
                    continue
                rec[group]["coverage_pct"] = (
                    100 * self._win_fresh[group] // self._win_ticks)
            elif fields:
                rec[group] = {}
            for f in fields:
                rec[group][f.name] = self._window_value(f)
            sent += fields
        rec["alarms"] = {n: True for n in self.active_alarms()}
        rec["not_valid"] = self._not_valid(sent)
        self._out.append(Out("minute", rec))

    def _window_value(self, f):
        if f.minute == "last":
            return self._win_last.get(f.name)
        if f.name not in self._win_amm:
            return None
        total, count, low, high = self._win_amm[f.name]
        return {"avg": div_round(total, count), "min": low, "max": high}

    def _emit_status(self, reason):
        rec = self.header("status")
        rec["reason"] = reason
        rec["mode"] = self.mode
        for group, fields in self._by_group.items():
            rec[group] = (self._device_head(group) if group in DEVICE_GROUPS
                          else {})
            for f in fields:
                if f.name in self._view:
                    rec[group][f.name] = self._view[f.name][1]
        rec["totals"]["reset_count"] = self._nvs["reset_count"]
        now_s = self._now_ms // 1000
        rec["alarms"] = {
            name: {"level": level, "active_s": now_s - since_s}
            for name, (level, since_s) in self.active_alarms().items()}
        rec["not_valid"] = self._not_valid(self._reg.fields.values())
        stats = self.link_stats()
        left_ms = (self._live_until_ms or 0) - self._now_ms
        rec["system"] = {
            "firmware": FIRMWARE, "reset_reason": self.reset_reason,
            "counter_id": self._nvs["counter_id"],
            "backfill_waiting": stats["waiting"],
            "backfill_lost": stats["lost"],
            "live_s_left": max(0, left_ms // 1000),
        }
        self._out.append(Out("status", rec))

    def _emit_live(self):
        rec = self.header("live")
        rec["mode"] = self.mode
        for f in self._live_fields:
            if f.name in self._view:
                rec[f.name] = self._view[f.name][1]
        rec["alarms"] = {n: True for n in self.active_alarms()}
        rec["not_valid"] = self._not_valid(self._live_fields)
        self._out.append(Out("live", rec))
