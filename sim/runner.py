"""Runs a scenario: plant, devices, twin, alarms, and link, into a sink.

The run has one tick per second, from second 0 up to and including
duration_s, so that the last window closes. Each tick does, in this order:
actions, link up or down, plant, devices, twin, link, sink, controller,
inbound messages. Inbound messages therefore act on the next tick.
"""
import time
from typing import Dict, NamedTuple

from sim import scenario
from sim.alarms import Engine
from sim.devices import Bank, Sample
from sim.fixedpoint import Rng
from sim.link import Link
from sim.model import Inputs, Params, Plant
from sim.twin import Twin
from telemetry import messages, registry
from telemetry.registry import DEVICE_GROUPS

EMIT = ("messages", "samples", "both")
NS = 10 ** 9
NEVER = Sample("never", None, None)

# Actions that set one plant input: (name in Inputs, part of the action)
INPUTS = {
    "shore": ("shore", "on"),
    "supply_switch": ("supply_switch", "on"),
    "charger_relay": ("charger_relay", "on"),
    "inverter": ("inverter_cmd", "on"),
    "vehicle": ("vehicle", "on"),
    "solar_connected": ("solar_connected", "on"),
    "ac_load": ("ac_load_w", "w"),
    "dc_load": ("dc_load_w", "w"),
    "ambient": ("ambient_mc", "mc"),
    "cloud": ("cloud_pct", "pct"),
    "packs_online": ("packs_online", "count"),
}


class Summary(NamedTuple):
    frames: int
    bytes: int
    topics: Dict[str, int]  # frames by topic
    max_bytes: int  # largest message


def run(scn, sink, seed=None, speed="max", emit="messages", start=None,
        controller=None):
    """Run a scenario and return a Summary. The caller closes the sink.

    speed: "max", or how many times real time, a whole number.
    start: UTC seconds or "now"; default: the scenario's start. The sun
        follows it.
    controller: called once per second after the twin, as
        controller(now_s, snapshot, mode). True or False sets the charger
        relay for the next plant step; None leaves it. With a controller,
        charger_relay actions are ignored.
    """
    if emit not in EMIT:
        raise ValueError("emit must be one of " + ", ".join(EMIT))
    if speed != "max" and (not isinstance(speed, int) or speed < 1):
        raise ValueError("speed must be max or a whole number from 1")
    if start is None:
        start = scn.start_utc
    elif start == "now":
        start = time.time_ns() // NS
    trailer = _Run(scn, sink, scn.seed if seed is None else seed, emit, start,
                   controller)
    began_ns = time.monotonic_ns()
    for t in range(scn.duration_s + 1):
        if speed != "max":
            wait_ns = began_ns + t * NS // speed - time.monotonic_ns()
            if wait_ns > 0:
                time.sleep(wait_ns / NS)  # a float, but only for pacing
        trailer.tick(t)
    trailer.twin.stop()
    return trailer.summary()


class _Run:
    def __init__(self, scn, sink, seed, emit, start, controller):
        self._sink = sink
        self._start = start
        self._controller = controller
        self._emit_messages = emit != "samples"
        self._emit_samples = emit != "messages"
        config = scn.config
        self._reserve_target = config["reserve_target_pct"]
        self._actions = list(reversed(scn.actions))  # the next one is last

        self._reg = registry.load()
        # The first step, in second 0, brings the plant to the start time.
        self._plant = Plant(Params(start_s=start - 1, **config["plant"]), seed)
        self._inputs = Inputs(**config["inputs"])
        self._bank = Bank(config["devices"])
        self._link = Link(self._reg, config["label"],
                          buffer_records=config["buffer_records"])
        self._topics = {k: messages.topic(config["label"], k)
                        for k in messages.KINDS}
        # What the controller stores: the twin's names, thresholds, revision.
        self._nvs = {"mode": config["mode"], "revision": 0,
                     "counter_id": Rng(~seed).next_u64() >> 32}

        self._network = True  # LTE is there
        self._connected = False
        self._down_since_s = 0
        self._requests = 0
        self._inbox = []  # (topic, text)
        self._counts = {}
        self._bytes = 0
        self._max_bytes = 0

        self._boot(0, "power_on")
        if not any(a["do"] == "clock" and a["to"] == "unset"
                   for a in scn.actions):
            self.twin.set_clock(start, "network")

    def summary(self):
        return Summary(sum(self._counts.values()), self._bytes,
                       dict(self._counts), self._max_bytes)

    def _boot(self, t, reset_reason):
        """Start the firmware. Only the stored values survive."""
        self.twin = twin = Twin(self._reg, self._nvs, rtc_valid=True)
        self._engine = Engine(self._reg, self._nvs.get("thresholds"),
                              self._reserve_target)
        twin.reset_reason = reset_reason
        twin.alarm_hook = self._engine.update
        twin.active_alarms = self._engine.active
        twin.link_stats = self._link.stats
        self._link.post_event = twin.post_event
        self._boot_s = t
        self._answer = (None, None, {})  # request, result, rejected
        self._config_due = True

    def tick(self, t):
        now_ms = t * 1000
        while self._actions and self._actions[-1]["at"] == t:
            self._act(t, self._actions.pop())
        if self._network != self._connected:
            self._switch_link(t)

        state = self._plant.step(self._inputs)
        self._bank.update(state, now_ms)
        samples, link_age = self._heard(t, now_ms)
        inputs = {"ac_on": state.ac_on,
                  "inverter_cmd": self._inputs.inverter_cmd}
        if self._emit_samples:
            self._sink.sample(t, dict(samples, **{
                n: Sample("valid", v, 0) for n, v in inputs.items()}))

        for kind, record in self.twin.tick(now_ms, samples, inputs, link_age):
            self._link.offer(t, kind, record)
        if self._config_due:
            # Before poll, so that a new boot never sends the old config.
            self._offer_config(t)
        for frame in self._link.poll(t):
            if self._emit_messages:
                self._publish(t, frame)

        if self._controller is not None:
            relay = self._controller(t, self.twin.snapshot(), self.twin.mode)
            if relay is not None:
                self._inputs.charger_relay = bool(relay)

        inbox, self._inbox = self._inbox, []
        for topic, text in inbox + self._sink.poll():
            self._receive(t, topic, text)

    def _heard(self, t, now_ms):
        """Samples and link ages, without frames from before this boot."""
        samples = self._bank.sample(now_ms)
        link_age = {g: self._bank.link_age_ms(g, now_ms)
                    for g in DEVICE_GROUPS}
        up_ms = (t - self._boot_s) * 1000
        for group, age_ms in link_age.items():
            if age_ms is not None and age_ms > up_ms:
                link_age[group] = None
                for name in samples:
                    if self._reg.fields[name].group == group:
                        samples[name] = NEVER
        return samples, link_age

    def _publish(self, t, frame):
        self._sink.publish(t, *frame)
        size = len(frame.text.encode("utf-8"))
        self._counts[frame.topic] = self._counts.get(frame.topic, 0) + 1
        self._bytes += size
        self._max_bytes = max(self._max_bytes, size)

    def _switch_link(self, t):
        self._connected = self._network
        self._link.set_up(t, self._connected)
        if not self._connected:
            self._down_since_s = t
            return
        # The link is up before the status exists, or it would drop it.
        self.twin.request_status("connect")
        outage_s = t - self._down_since_s
        if outage_s:
            self.twin.post_event("link_restored", outage_s=outage_s,
                                 waiting=self._link.stats()["waiting"])

    def _offer_config(self, t):
        self._config_due = False
        request, result, rejected = self._answer
        self._link.offer(t, "config", dict(
            self.twin.header("config"), revision=self._nvs["revision"],
            request=request, result=result, rejected=rejected,
            reserve_target_pct=self._reserve_target,
            thresholds=self._engine.thresholds()))

    # Actions

    def _act(self, t, action):
        do = action["do"]
        if do in INPUTS:
            if do != "charger_relay" or self._controller is None:
                name, part = INPUTS[do]
                setattr(self._inputs, name, action[part])
        elif do in ("mode_request", "live_request", "thresholds"):
            self._requests += 1
            kind, text = scenario.inbound(
                action, self._requests, self._start + t)
            self._inbox.append((self._topics[kind], text))
        elif do == "mode":
            self.twin.set_mode(action["mode"])
        elif do == "link":
            self._network = action["up"]
        elif do == "restart":
            self._restart(t, action)
        elif do == "clock":
            if action["to"] == "sync":
                self.twin.set_clock(self._start + t, "network")
        elif do == "device":
            self._bank.set_fault(action["device"] + "_lost",
                                 action["to"] == "lost")
        elif do == "shunt_synced":
            self._bank.set_fault("shunt_unsynced", not action["on"])
        elif do == "duplicate":
            self._link.inject_duplicate(action["count"])
        else:
            raise ValueError("unknown action: " + do)

    def _restart(self, t, action):
        self.twin.stop()  # the totals must not go back
        if self._connected:  # the connection ends with the boot
            self._link.set_up(t, False)
            self._connected = False
            self._down_since_s = t
        self._boot(t, action.get("reason", "watchdog"))
        if action["rtc_valid"]:
            self.twin.set_clock(self._start + t, "rtc")

    # Inbound messages

    def _receive(self, t, topic, text):
        got = self._link.deliver(topic, text)
        if got is None:
            return
        kind, record = got
        request, result = record["request"], record.get("result")
        rejected = {}
        if kind == "in_mode" and result is None:
            mode = record.get("mode")
            if isinstance(mode, str):
                # The twin answers, also if it refuses the mode.
                self.twin.set_mode(mode, "remote", request)
                return
            result = "malformed"
        elif kind == "in_live" and result is None:
            self.twin.request_live(t * 1000)
            return
        elif kind == "in_thresholds":
            if result is None:
                result, rejected = self._engine.apply(record)
            if result == "applied":
                self._nvs["revision"] += 1
                self._nvs["thresholds"] = self._engine.thresholds()
                self.twin.post_event("thresholds_changed", request=request,
                                     revision=self._nvs["revision"])
            self._answer = (request, result, rejected)
            self._config_due = True
        if result != "applied":
            self.twin.post_event("request_rejected", request=request,
                                 result=result)
