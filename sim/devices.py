"""What each device reader reports from the plant: values at device resolution.

Values are integers scaled by the decimals in the registry. Besides the three
devices, the bank reports the controller's own readings (group "plc"), which
are always installed. The inputs "ac_on" and "inverter_cmd" are not device
values and are not here. Values marked [A] are assumptions.
"""
from typing import NamedTuple, Optional

from sim.fixedpoint import clamp, div_round
from sim.model import DAY_S, FULL_PPM, ORION_OFF
from telemetry import registry

PERIOD_MS = {"shunt": 1000, "orion": 1000, "solar": 5000, "plc": 1000}
DEVICES = ("shunt", "orion", "solar")
FAULTS = ("shunt_lost", "orion_lost", "solar_lost", "shunt_unsynced")

# Values an unsynchronized shunt sends as "---".
NEEDS_SYNC = ("soc_pct", "consumed_ah", "time_to_go_min")
# Never received: the HEX poll is not in use and no battery probe is fitted [A].
NOT_SENT = ("orion_temp_c", "solar_battery_temp_c")

OFF_NO_INPUT = 1  # Victron off reason: no input power
WIFI_DBM = -60  # [A]
FREE_KB = 140  # [A]
UWS_PER_WH = 3600 * 1000000  # mV times mA is microwatts


class Sample(NamedTuple):
    state: str  # "never", "valid", or "unavailable"
    value: Optional[int]  # None unless valid
    age_ms: Optional[int]  # since the last frame; None if never


class Bank:
    """The device readers. Call update() once per plant step."""

    def __init__(self, config):
        unknown = set(config) - set(DEVICES)
        if unknown:
            raise ValueError("unknown device: " + ", ".join(sorted(unknown)))
        reg = registry.load()
        self._capacity_ah = reg.capacity_ah
        groups = [g for g in DEVICES if config[g]] + ["plc"]
        self._fields = {g: [f for f in reg.fields.values() if f.group == g]
                        for g in groups}
        self._frames = {}  # group: (time received, {field name: value})
        self._faults = set()
        # Counters kept inside the devices. They run while the link is lost.
        self._last_t_s = None
        self._since_full_s = 0
        self._charged_uws = 0
        self._discharged_uws = 0
        self._today_uws = 0

    def set_fault(self, name, on):
        """Set or clear a fault. It takes effect with the next frame."""
        if name not in FAULTS:
            raise ValueError("unknown fault: " + name)
        if on:
            self._faults.add(name)
        else:
            self._faults.discard(name)

    def update(self, state, now_ms):
        """Take the plant state and refresh every device that is due."""
        self._count(state)
        for group, fields in self._fields.items():
            if group + "_lost" in self._faults:
                continue
            age_ms = self.link_age_ms(group, now_ms)
            if age_ms is not None and age_ms < PERIOD_MS[group]:
                continue
            raw = getattr(self, "_read_" + group)(state)
            self._frames[group] = (now_ms, {
                f.name: None if raw[f.name] is None
                else clamp(raw[f.name], f.lo, f.hi)
                for f in fields if f.name not in NOT_SENT})

    def sample(self, now_ms):
        """Return {field name: Sample} for every installed device."""
        out = {}
        for group, fields in self._fields.items():
            age_ms = self.link_age_ms(group, now_ms)
            values = self._frames[group][1] if age_ms is not None else {}
            for f in fields:
                if f.name not in values:
                    out[f.name] = Sample("never", None, None)
                elif values[f.name] is None:
                    out[f.name] = Sample("unavailable", None, age_ms)
                else:
                    out[f.name] = Sample("valid", values[f.name], age_ms)
        return out

    def link_age_ms(self, group, now_ms):
        """Time since the group's last frame, or None if there was none."""
        if group not in PERIOD_MS:
            raise ValueError("unknown group: " + group)
        if group not in self._frames:
            return None
        return now_ms - self._frames[group][0]

    def _count(self, s):
        last = s.t_s if self._last_t_s is None else self._last_t_s
        dt_s = s.t_s - last
        self._last_t_s = s.t_s
        self._since_full_s += dt_s
        if _soc_pct(s) == 1000:
            self._since_full_s = 0
        uws = s.batt_mv * s.batt_ma * dt_s
        if uws > 0:
            self._charged_uws += uws
        else:
            self._discharged_uws -= uws
        if s.t_s // DAY_S != last // DAY_S:
            self._today_uws = 0
        self._today_uws += s.batt_mv * s.sol_ma * dt_s

    def _read_shunt(self, s):
        to_go_min = -1
        if s.batt_ma < 0:
            # Charge left in mAh, over the present current.
            left_mah = s.soc_ppm * self._capacity_ah // 1000
            to_go_min = left_mah * 60 // -s.batt_ma
        out = {
            "battery_v": s.batt_mv,
            "battery_a": div_round(s.batt_ma, 10),
            "battery_w": div_round(s.batt_mv * s.batt_ma, 1000000),
            "soc_pct": _soc_pct(s),
            "consumed_ah": div_round(
                (s.soc_ppm - FULL_PPM) * self._capacity_ah * 10, FULL_PPM),
            "time_to_go_min": to_go_min,
            "battery_temp_c": div_round(s.batt_mc, 1000),
            "shunt_alarm_bits": 0,
            "since_full_charge_min": self._since_full_s // 60,
            "shunt_discharged_wh": self._discharged_uws // UWS_PER_WH,
            "shunt_charged_wh": self._charged_uws // UWS_PER_WH,
        }
        if "shunt_unsynced" in self._faults:
            out.update(dict.fromkeys(NEEDS_SYNC))
        return out

    def _read_orion(self, s):
        return {
            "orion_in_v": div_round(s.orion_in_mv, 10),
            "orion_in_a": div_round(s.orion_in_ma, 100),
            "orion_in_w": div_round(s.orion_in_mv * s.orion_in_ma, 1000000),
            "orion_out_v": s.batt_mv,
            "orion_out_a": div_round(s.orion_out_ma, 10),
            "orion_state": s.orion_cs,
            "orion_off_bits": OFF_NO_INPUT if s.orion_cs == ORION_OFF else 0,
            "orion_error": 0,
        }

    def _read_solar(self, s):
        return {
            "pv_v": div_round(s.pv_mv, 100),
            "pv_a": div_round(s.pv_ma, 10),
            "pv_w": s.pv_w,
            "solar_a": div_round(s.sol_ma, 10),
            "solar_state": s.sol_cs,
            "solar_fault_bits": 0,
            # Warmer than the enclosure by 1 degree per 50 W [A].
            "solar_temp_c": div_round(s.encl_mc + s.pv_w * 20, 1000),
            "solar_today_wh": self._today_uws // UWS_PER_WH,
        }

    def _read_plc(self, s):
        return {
            "plc_v": div_round(s.plc_mv, 10),
            "enclosure_temp_c": div_round(s.encl_mc, 100),
            "wifi_dbm": WIFI_DBM,
            "free_kb": FREE_KB,
        }


def _soc_pct(s):
    return div_round(s.soc_ppm, 1000)
