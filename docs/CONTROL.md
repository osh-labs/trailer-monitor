# Power Control Design

Covers roadmap phase 3, plus two earlier items: the Orion stored limits, which are set on the bench in phase 1, and the charger relay, which is installed in phase 2 and switched by local rules only (section 9). Phase 2 has no remote control path.

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual.

## 1. Who controls what

| Function | Owner |
|---|---|
| Shore/inverter transfer | Trained user, existing manual procedure |
| Vehicle connection | Trained user |
| 40 A supply on/off | StamPLC relay in series with the existing 15 A switch |
| Inverter off | StamPLC, remote or local, plus the existing wired switch |
| Inverter on | Person at the trailer: existing switch on, then arm button |
| Orion on/off and current reduction | StamPLC over VE.Direct |
| Battery heater | StamPLC only, as part of a charge request |
| Status, advisories, history | StamPLC and cloud |

## 2. Charger/inverter interlock

Two rules:

1. **Charger off while the inverter runs.** Prevents the inverter from powering the supply that charges its own battery.
2. **No inverter start while the AC circuit is energized.** Adds a layer to the inverter's own protection.

Proposed implementation: one external changeover relay and the two existing switches, which stay in place as local off controls.

| Load | Path to turn on | Result |
|---|---|---|
| 40 A supply | Existing 15 A switch closed **and** relay in "charger" position | Either one can turn it off |
| Inverter | Existing SPST remote switch closed **and** relay in "inverter" position | Either one can turn it off |

One relay cannot be in both positions, so the two loads cannot be commanded on together, whatever the firmware does. A second channel can inhibit the charger, giving a both-off state for storage.

The inverter relay contact must be in series with the SPST switch. In parallel, a closed switch would defeat remote off.

Limits:

- If the inverter has its own power button, that button may bypass the remote circuit [V].
- The SPST switch must be left on for an armed start to work. A closed control circuit shows that the inverter is commanded on, not that it is producing AC.
- With the controller dead, the relay rests in "charger" position and the inverter is unavailable. The bypass must restore it, and must keep the charger and heater off while it does.
- **A dead AC circuit does not prove shore is unplugged.** After a utility outage the cord may still be connected, and starting the inverter would energize it. The arm step must include a "shore cord unplugged" confirmation.
- The inverter's built-in protection is known to block a start with shore connected. Its response when shore is plugged in while it is already running is unknown [V]. The existing procedure (inverter off first) remains the control.
- The voltage and current on the SPST switch circuit must be measured before selecting the relay contact [V]. The switch is assumed to be maintained, not momentary [A].

## 3. Relay assignment

| Channel | Use | De-energized state |
|---|---|---|
| R1 | Interlock changeover | Charger permitted, inverter not commanded |
| R2 | Charger inhibit | Not inhibited |
| R3 | LTE modem power cycle | Modem on |
| R4 | Battery heater pilot | Heater off |

- Phase 2 installs R2 and the external supply relay only. R1, R3, and R4 follow in phase 3 (decided 2026-12-25).
- A controller reset must never start the inverter.
- With the controller dead, shore charging works as it does now. Inverter use requires the bypass in section 2.
- The 40 A supply draws an estimated 5.5 A at 120 VAC (560 W output, 85% efficiency [A]), more with poor power factor, plus inrush. Use an external relay rated for at least 15 A at 120 VAC and for the supply's inrush, with a coil the StamPLC can drive.
- Enforce minimum on and off times for each relay.
- The inverter is switched through its remote input, not by breaking its DC feed.

## 4. Remote actuation (decided)

- **Off:** always allowed remotely for the inverter and charger.
- **Charger on:** allowed remotely when interlock and vehicle checks pass.
- **Inverter on:** never without local action. A person presses a momentary arm button and confirms the shore cord is unplugged. This opens a short window, 5 minutes (accepted 2026-12-25 as a starting value), for one start command.
- Arming clears on use, timeout, controller reset, or detection of an energized AC circuit. It cannot be set from the cloud.
- The inverter never starts automatically, including on shore loss or in Emergency mode.

Every remote command has an ID, expiry, acknowledgement, and audit record. Expired commands are dropped, never queued. The StamPLC accepts or rejects each one with a reason. View and control are separate user roles.

**Automatic inverter shutdown (accepted 2026-12-25 as a starting value):** at 20% SOC, or 10% in Emergency mode. An unavailable or stale SOC must not trigger it; fall back to battery voltage. SOC is also cross-checked against voltage, because it drifts between full charges.

## 5. Orion XS

### Shared input

A vehicle and the 40 A supply must not feed the Orion input together.

- **Firmware check (decided):** if the Orion reports input voltage while the supply is off, a vehicle is connected. Keep the supply off until that voltage is gone.
- **Accepted residual risk (decided):** a vehicle connected while the supply is already on is not reliably detected. This is considered very unlikely, because it requires a vehicle beside the trailer and shore power at the same time. No added hardware.
- **Bench check:** confirm that the unpowered supply tolerates vehicle voltage on its output [V].

### Current limit

The Orion XS can deliver 50 A, which can overload the 40 A supply.

- Set the *stored* limits to the supply-safe value (about 32 A). This is the fail-safe. It also caps vehicle charging at that value.
- Victron documents a temporary charge-current limit over VE.Direct (register 0x2015 with network mode 0x200E). It expires after 1 minute without refresh and can only reduce current below the stored limit.
- Firmware may therefore reduce current, for example for a small vehicle alternator or limited campground circuit. It must not depend on the temporary limit to protect the 40 A supply.
- Do not write stored settings from a control loop; Victron warns of early memory failure.
- Engine-shutdown detection must be tested with both the fixed-voltage supply and a real vehicle through the full cable length.

## 6. Advisories for the manual transfer

The system infers the AC source from circuit voltage and inverter state. It advises only.

| Condition | Advisory |
|---|---|
| AC circuit live, inverter off | "On shore power" |
| Inverter running | "On battery power: turn inverter off before plugging in shore" |
| Shore lost | "Shore power lost: unplug shore cord before starting inverter" |
| Inputs conflict or are stale | "AC source unknown" |

## 7. Battery heater (120 VAC, shore only)

Purpose (decided): warm the bank so it can be charged from shore while the trailer is stored in low temperatures. The heater runs on 120 VAC and only on shore power. It never uses battery energy.

The Renogy manuals reviewed show the BMS blocking charge at or below 0 °C and restoring it at 5 °C. The heater therefore makes charging possible; it is not what protects the cells.

### Shore-only by wiring

The inverter feeds the same AC circuit, so "AC present" does not mean "shore present". Feed the heater from the branch that is live only when the interlock relay is in the "charger" position. The inverter cannot be commanded on in that position, so it cannot power the heater.

Take the feed ahead of the separate charger-inhibit contact, so the heater can run before charging starts. Drive it through its own external relay, piloted by R4. This keeps 120 VAC out of the controller enclosure and leaves the heater off if the controller fails.

### Sizing estimate [A]

| Quantity | Estimate | Basis |
|---|---|---|
| Heat to warm the bank | about 15 Wh per °C | 55 kg at 1.0 kJ/kg-K |
| Warm from -10 to 8 °C | about 270 Wh | No heat loss |
| Time with a 150 W heater | about 2 h, longer in practice | No heat loss; insulation matters |
| Current at 120 VAC | about 1.3 A | 150 W |

The heater adds to the 40 A supply's estimated 5.5 A or more. Check the total against the existing 15 A switch if both share it.

### Sequence [P]

1. Charging is wanted: the storage rules in section 8 call for it, or a user requests a charge.
2. Shore is present and the inverter is off.
3. If any known pack temperature is below 5 °C, and charging can no longer wait, hold the 40 A supply off and heat to 8 °C.
4. Start charging. Reheat as needed to stay above 5 °C.
5. When charging ends, turn off both. Do not keep the bank warm between charges.

The user requests a *charge*, locally or remotely. There is no direct remote command to turn on the heater.

Stop and raise an alarm if temperature is missing or older than 60 s, does not rise as expected, or a maximum run time is reached.

### Unattended operation

The heater will run in storage with nobody present, so protection must not depend on the StamPLC:

- A thermal cutoff at the heater, wired in series, that works even if the relay sticks on
- Correct overcurrent and ground-fault protection for the branch
- A listed heater suitable for battery contact, with low surface temperature and even coverage of all five packs

Place the temperature measurement away from the heater surface. Otherwise it reads the heater, not the cells.

### Built-in pack heating

Some Renogy packs heat themselves when charge current is available. Identify the models first. With mixed models, some packs may have it and others not.

## 8. Storage: ready reserve

Normal storage condition (decided): shore connected, solar disconnected, bank mostly charged and available as emergency backup power. Reserve target (decided): 80% in summer, 90% in winter. Storage mode is therefore a standby mode, not a shutdown mode.

### Holding the reserve (in phase 2; values accepted 2026-12-25 as starting values)

| Item | Value |
|---|---|
| Summer | Stop charging at 80%, restart at 75% |
| Winter | Stop charging at 90%, restart at 85% |
| Season setting | User setting, with a reminder; not automatic by date |
| Cold weather | If a pack is below 5 °C, wait for warmer conditions until SOC is 5 points below the restart level; then heat and charge. Phase 2 has no heater: the pack BMS blocks charging at or below 0 °C, and the reserve can fall until the bank warms |
| Expected cycle | One 5% top-up about every 1.5 to 3 days, about 45 min at 32 A [A: 5 to 10 W modem load] |
| Full charge | Every 60 days, to synchronize the shunt SOC and balance cells (phase 3, decided 2026-12-25). In phase 2, leave storage mode by hand when the "SOC not synchronized" notice appears |
| Season change, winter to summer | Hold charging off; the modem draws 10% in about 3 to 5 days |
| Controller failure | Charger stays permitted; the bank charges fully rather than running down |

Renogy recommends 30 to 50% for stored, disconnected packs. Holding 80 to 90% accepts more aging in exchange for backup capacity. High SOC in summer heat costs the most, which is why the summer target is lower.

### Top up before an expected outage

A "charge to 100%" request, local or remote, prepares the bank for a storm. It is a charger-on command, so it is allowed remotely. From the storage band it takes about 2 to 5 h, plus any warming time. It returns to the normal band after 7 days unless renewed. The bank then drifts down slowly under the modem load.

An automatic top-up based on weather alerts is possible later. It is not in the first release.

| Starting SOC | Energy to the 10% emergency floor | Runtime at 100 W average AC load |
|---|---|---|
| 70% | about 3.8 kWh | about 28 h |
| 80% (summer target) | about 4.5 kWh | about 33 h |
| 90% (winter target) | about 5.1 kWh | about 38 h |
| 100% | about 5.8 kWh | about 42 h |

Estimates use 88% inverter efficiency, 12 W inverter idle draw, and a 10 W modem [A].

Starting the inverter in an outage still requires a person at the trailer, the shore cord unplugged, and the local arm button. After shore returns, charging back to the band is automatic once the inverter is off.

Storage alerts are listed in [MONITORING.md](MONITORING.md).

## 9. Charger relay in phase 2 (decided 2026-12-25)

The charger relay is installed in the same step as the StamPLC. Until phase 3 the StamPLC switches it from its own measurements. No remote command switches it.

| Rule | Detail |
|---|---|
| Storage reserve | In storage mode, hold the band in section 8. In every other mode the supply is permitted |
| Vehicle check | Keep the supply off while the Orion reports input voltage with the supply off (section 5) |
| Inverter check | Keep the supply off while the inverter is commanded on. Firmware only; the wired interlock of section 2 comes in phase 3 |
| Data not valid | A decision never uses an unavailable or stale value. If SOC is not valid, the supply stays permitted [P] |
| Failure | With the relay coil off, or the controller reset or dead, the supply is permitted. Shore charging then works as it does now |
| Timing | Minimum on and off times [P]. Each change is reported with its reason |
| Local off | The existing 15 A switch stays in series and always turns the supply off |

- A mode change selects which rule applies, whether made locally or from the dashboard (decided 2026-12-25). Setting storage mode from the dashboard therefore starts the reserve band, and leaving it permits a full charge. It cannot turn the supply on against the vehicle or inverter check.
- "Charge to 100%" in phase 2: leave storage mode. The request with a 7-day expiry (section 8) is a remote command and comes in phase 3.
- Before installation: bench-test the relay state through reset, crash, and brownout (HARDWARE section 5), and confirm the supply's input current and inrush and what else the 15 A switch feeds (DECISIONS section 3).
