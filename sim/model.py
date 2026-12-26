"""Integer model of the trailer power system, stepped one second at a time.

Units are in the names: mv, ma, w, mw, mc (thousandths of a degree C), ppm,
mas (milliamp-seconds). Battery current is positive when charging.
Values marked [A] are assumptions, not measurements.
"""
from dataclasses import dataclass

from sim.fixedpoint import Rng, clamp, div_round, interp

FULL_PPM = 1000000
DAY_S = 86400

# Charge states as each device numbers them.
ORION_OFF, ORION_BULK, ORION_ABSORB, ORION_HOLD = 0, 3, 4, 5  # Victron
SOLAR_OFF, SOLAR_MPPT, SOLAR_BOOST, SOLAR_HOLD = 0, 2, 4, 5  # SRNE

# Rest voltage by state of charge, mV by ppm [A].
OCV = (
    (0, 10500), (20000, 11800), (50000, 12400), (100000, 12800),
    (200000, 12950), (400000, 13100), (700000, 13250), (900000, 13320),
    (950000, 13380), (1000000, 13600),
)

# Clear-day sun, thousandths of full by second of day [A]. The area is 4.0
# sun-hours; with the derate, 600 W gives 1.8 kWh/day (HARDWARE.md section 2).
DAYLIGHT = (
    (6 * 3600, 0), (8 * 3600, 150), (10 * 3600, 430), (12 * 3600, 840),
    (14 * 3600, 430), (16 * 3600, 150), (18 * 3600, 0),
)


@dataclass(frozen=True)
class Params:
    packs: int = 5
    pack_ah: int = 100
    orion_max_ma: int = 32000
    solar_w: int = 600
    solar_derate_pct: int = 75  # [A]
    inverter_eff_pct: int = 88
    inverter_idle_w: int = 12
    modem_w: int = 7
    controller_ma: int = 48
    supply_eff_pct: int = 85  # [A]
    orion_eff_pct: int = 95  # [A]
    solar_eff_pct: int = 96  # [A]
    supply_mv: int = 13800
    vehicle_mv: int = 13600  # [A]
    input_uohm: int = 10000  # Orion input wiring [A]
    pack_uohm: int = 15000  # per pack, with its wiring [A]
    taper_start_ppm: int = 950000
    taper_max_ma: int = 80000  # accepted where the taper starts [A]
    taper_min_ma: int = 500
    cold_block_mc: int = 0
    cold_release_mc: int = 5000
    empty_release_ppm: int = 20000  # discharge resumes here after empty [A]
    batt_tau_s: int = 21600  # [A]
    encl_tau_s: int = 1800  # [A]
    # Starting conditions
    start_s: int = 0  # t_s at the start; second of day is t_s modulo one day
    start_soc_ppm: int = 700000
    start_batt_mc: int = 20000
    start_encl_mc: int = 20000


@dataclass
class Inputs:
    shore: bool = False
    supply_switch: bool = True
    charger_relay: bool = True  # True: supply permitted (coil off)
    inverter_cmd: bool = False
    vehicle: bool = False
    solar_connected: bool = True
    ac_load_w: int = 0
    dc_load_w: int = 0  # on top of the modem and controller
    ambient_mc: int = 20000
    cloud_pct: int = 0
    packs_online: int = 5


@dataclass(frozen=True)
class State:
    t_s: int
    batt_mv: int
    batt_ma: int
    soc_ppm: int  # shunt-style: counts current against the full bank
    true_soc_ppm: int  # charge in the online packs over their capacity
    batt_mc: int
    ac_on: bool
    inverter_on: bool
    supply_on: bool
    orion_in_mv: int
    orion_in_ma: int
    orion_out_ma: int
    orion_cs: int
    pv_mv: int
    pv_ma: int
    pv_w: int
    sol_ma: int
    sol_cs: int
    encl_mc: int
    plc_mv: int


class Plant:
    """The trailer. Equal params, seed, and inputs give equal states."""

    def __init__(self, params, seed):
        self.params = p = params
        self._rng = Rng(seed)
        self._pack_mas = p.pack_ah * 3600 * 1000
        self._bank_mas = self._pack_mas * p.packs
        self._packs = p.packs
        self._online_mas = self._bank_mas * p.start_soc_ppm // FULL_PPM
        self._offline_mas = 0
        self._counted_mas = self._online_mas
        self._empty = self._online_mas == 0
        self._cold = p.start_batt_mc <= p.cold_block_mc
        self._batt_uc = p.start_batt_mc * 1000
        self._encl_uc = p.start_encl_mc * 1000
        mv = self._terminal_mv(0)
        self.state = State(
            t_s=p.start_s, batt_mv=mv, batt_ma=0, soc_ppm=self._soc_ppm(),
            true_soc_ppm=self._true_soc_ppm(), batt_mc=p.start_batt_mc,
            ac_on=False, inverter_on=False, supply_on=False,
            orion_in_mv=0, orion_in_ma=0, orion_out_ma=0, orion_cs=ORION_OFF,
            pv_mv=0, pv_ma=0, pv_w=0, sol_ma=0, sol_cs=SOLAR_OFF,
            encl_mc=p.start_encl_mc, plc_mv=mv,
        )

    @property
    def stored_mas(self):
        """Charge in all packs, online or not, in milliamp-seconds."""
        return self._online_mas + self._offline_mas

    def step(self, inputs):
        """Advance one second under the given inputs."""
        p, i = self.params, inputs
        if not 1 <= i.packs_online <= p.packs:
            raise ValueError("packs_online must be 1 to %d" % p.packs)
        t_s = self.state.t_s + 1
        # Power converts to current at the last voltage; it moves slowly.
        mv = self.state.batt_mv
        self._set_packs(i.packs_online)

        self._batt_uc += (i.ambient_mc * 1000 - self._batt_uc) // p.batt_tau_s
        batt_mc = div_round(self._batt_uc, 1000)
        if batt_mc <= p.cold_block_mc:
            self._cold = True
        elif batt_mc >= p.cold_release_mc:
            self._cold = False

        # AC side
        shore = bool(i.shore)
        inverter_on = bool(i.inverter_cmd) and not shore and not self._empty
        ac_on = shore or inverter_on
        supply_on = ac_on and bool(i.supply_switch) and bool(i.charger_relay)
        fed = supply_on or bool(i.vehicle)

        # Loads on the battery bus, without any charger fed by the inverter.
        # Both noise draws happen every step so that inputs do not shift them.
        dc_noise = self._rng.between(-50, 50)
        sun_noise = self._rng.between(-10, 10)
        base_mw = p.modem_w * 1000 + p.controller_ma * 12
        dc_mw = base_mw * (1000 + dc_noise) // 1000 + i.dc_load_w * 1000
        inv_mw = 0
        if inverter_on:
            inv_mw = (p.inverter_idle_w * 1000
                      + i.ac_load_w * 1000 * 100 // p.inverter_eff_pct)
        load_ma = div_round((dc_mw + inv_mw) * 1000, mv)

        # Chargers hold the bank at what it accepts and carry the loads.
        accept_ma = self._accept_ma()
        want_ma = load_ma + accept_ma
        pv_mv, pv_avail_mw = self._panel(t_s, i, sun_noise)
        sol_avail_ma = pv_avail_mw * p.solar_eff_pct * 10 // mv
        sol_ma = min(sol_avail_ma, want_ma)
        rest_ma = want_ma - sol_ma
        if not fed or rest_ma <= 0:
            orion_ma = 0
        elif supply_on and inverter_on:
            # Each amp out costs the inverter more than an amp, so the bank
            # never reaches its target and the charger runs at its limit.
            orion_ma = p.orion_max_ma
        else:
            orion_ma = min(p.orion_max_ma, rest_ma)

        orion_in_mw = div_round(orion_ma * mv, p.orion_eff_pct * 10)
        if supply_on and inverter_on:
            extra_mw = (orion_in_mw * 100 * 100
                        // (p.supply_eff_pct * p.inverter_eff_pct))
            inv_mw += extra_mw
            load_ma += div_round(extra_mw * 1000, mv)
        batt_ma = min(sol_ma + orion_ma - load_ma, accept_ma)
        batt_ma = self._store(batt_ma)

        orion_in_mv = orion_in_ma = 0
        if fed:
            source_mv = p.supply_mv if supply_on else p.vehicle_mv
            orion_in_ma = div_round(orion_in_mw * 1000, source_mv)
            orion_in_mv = source_mv - div_round(
                orion_in_ma * p.input_uohm, 1000000)
            orion_in_ma = div_round(orion_in_mw * 1000, orion_in_mv)

        pv_mw = div_round(sol_ma * mv, p.solar_eff_pct * 10)
        pv_ma = div_round(pv_mw * 1000, pv_mv) if pv_mv else 0

        # Enclosure: 3 degrees over ambient, plus 0.02 per watt of losses [A].
        loss_mw = inv_mw * (100 - p.inverter_eff_pct) // 100
        loss_mw += orion_in_mw * (100 - p.orion_eff_pct) // 100
        warm_mc = i.ambient_mc + 3000 + loss_mw * 20 // 1000
        self._encl_uc += (warm_mc * 1000 - self._encl_uc) // p.encl_tau_s

        batt_mv = self._terminal_mv(batt_ma)
        self.state = State(
            t_s=t_s, batt_mv=batt_mv, batt_ma=batt_ma,
            soc_ppm=self._soc_ppm(), true_soc_ppm=self._true_soc_ppm(),
            batt_mc=batt_mc, ac_on=ac_on, inverter_on=inverter_on,
            supply_on=supply_on, orion_in_mv=orion_in_mv,
            orion_in_ma=orion_in_ma, orion_out_ma=orion_ma,
            orion_cs=self._phase(
                fed, ORION_OFF, ORION_BULK, ORION_ABSORB, ORION_HOLD),
            pv_mv=pv_mv, pv_ma=pv_ma, pv_w=div_round(pv_mw, 1000),
            sol_ma=sol_ma,
            sol_cs=self._phase(
                pv_mv > 0, SOLAR_OFF, SOLAR_MPPT, SOLAR_BOOST, SOLAR_HOLD),
            encl_mc=div_round(self._encl_uc, 1000), plc_mv=batt_mv,
        )
        return self.state

    def _set_packs(self, online):
        """Move charge between the online and offline packs. None is lost."""
        if online < self._packs:
            moved = self._online_mas * (self._packs - online) // self._packs
        elif online > self._packs:
            offline = self.params.packs - self._packs
            back = online - self._packs
            moved = -(self._offline_mas * back // offline)
        else:
            return
        self._online_mas -= moved
        self._offline_mas += moved
        self._packs = online

    def _capacity_mas(self):
        return self._pack_mas * self._packs

    def _true_soc_ppm(self):
        return self._online_mas * FULL_PPM // self._capacity_mas()

    def _soc_ppm(self):
        return self._counted_mas * FULL_PPM // self._bank_mas

    def _terminal_mv(self, batt_ma):
        rest = interp(OCV, self._true_soc_ppm())
        drop = div_round(batt_ma * self.params.pack_uohm,
                         self._packs * 1000000)
        return max(8000, rest + drop)

    def _accept_ma(self):
        """Largest charge current the bank takes now."""
        if self._cold:
            return 0
        p = self.params
        room_mas = self._capacity_mas() - self._online_mas
        span_ppm = FULL_PPM - p.taper_start_ppm
        left_ppm = min(FULL_PPM - self._true_soc_ppm(), span_ppm)
        limit = p.taper_max_ma * left_ppm // span_ppm
        return min(max(limit, p.taper_min_ma), room_mas)

    def _panel(self, t_s, inputs, noise):
        """Panel voltage and the power it could give, in mV and mW."""
        if not inputs.solar_connected:
            return 0, 0
        sun = interp(DAYLIGHT, t_s % DAY_S)
        # Full cloud leaves a fifth of the output [A].
        sun = sun * (500 - 4 * clamp(inputs.cloud_pct, 0, 100)) // 500
        if sun <= 0:
            return 0, 0
        p = self.params
        mw = p.solar_w * sun * p.solar_derate_pct // 100
        mw = mw * (1000 + noise) // 1000
        return 30000 + 6 * sun, mw

    def _store(self, batt_ma):
        """Apply one second of current; return what the bank really passed."""
        if self._empty:
            batt_ma = max(batt_ma, 0)
        elif batt_ma < -self._online_mas:
            batt_ma = -self._online_mas
        self._online_mas += batt_ma
        self._counted_mas = clamp(
            self._counted_mas + batt_ma, 0, self._bank_mas)
        if self._online_mas == 0:
            self._empty = True
        elif self._true_soc_ppm() >= self.params.empty_release_ppm:
            self._empty = False
        return batt_ma

    def _phase(self, running, off, bulk, absorb, hold):
        if not running:
            return off
        if self._online_mas == self._capacity_mas():
            return hold
        # A cold-blocked bank takes no current, so chargers sit at voltage.
        if self._cold or self._true_soc_ppm() >= self.params.taper_start_ppm:
            return absorb
        return bulk
