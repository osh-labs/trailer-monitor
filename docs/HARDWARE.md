# Hardware

Equipment facts and limits. For how it is controlled, see [CONTROL.md](CONTROL.md).

Labels: [A] assumption, [P] proposal not yet confirmed, [V] needs verification on the hardware or in the vendor manual.

## 1. Inventory

| Item | Status | Data path |
|---|---|---|
| 500 Ah 12 V LiFePO4 bank, Renogy 100 Ah packs in parallel, each with a BMS | Existing | SmartShunt; per-pack data possible later |
| Renogy 1000 W inverter | Existing | Wired SPST remote switch; no internal transfer switch; exact model to be read from the label |
| SRNE solar controller, up to 600 W PV | Existing | Modbus RTU, 9600 8N1; RS232 or RS485 depends on model [V] |
| 120 VAC to 12 VDC supply, 40 A | Existing | None; hardwired; AC side switched |
| Renogy DC-DC charger | To be removed | None |
| LTE modem / WiFi AP | Existing, always on | Primary uplink |
| Victron SmartShunt | To add | VE.Direct |
| Victron Orion XS 12/12-50A | To add | VE.Direct; hardware remote on/off terminals |
| External Anderson inlet | To add | Vehicle charging source; shares the Orion input |
| SmartShunt temperature sensor (ASS000100000) | To add; ordered with the SmartShunt | Through the SmartShunt |
| Battery heater, 120 VAC, with thermal cutoff | To add, phase 3 | Relay output |
| External charger relay for the 40 A supply | To add, phase 2, with the StamPLC | Relay output |
| External relays: interlock, heater | To add, phase 3 | Relay outputs |
| VE.Direct isolators, isolated AC sensing | To add | Digital inputs and UARTs |
| M5Stack StamPLC (ESP32-S3) | To add | Controller |

**Orion selection:** the Orion-Tr Smart Isolated has no VE.Direct port, according to its manual. The non-isolated version was not confirmed. Order the Orion XS 12/12-50A.

## 2. Planning numbers

| Quantity | Estimate | Basis |
|---|---|---|
| Nominal energy | 6.4 kWh | 500 Ah x 12.8 V |
| Usable energy | 5.1 kWh | 80% depth of discharge [A] |
| Runtime at 1000 W AC | about 4.5 h | 88% inverter efficiency [A] |
| DC current at 1000 W AC | about 89 A | Same; check cable ratings [V] |
| Shore charge, 0 to 100% | about 16 h | Supply held to 32 A (80% of 40 A); no loads or taper |
| Solar yield | about 1.8 kWh/day | 600 W, 4 sun-hours, 75% derate [A] |
| StamPLC draw | about 14 Wh/day | 48 mA at 12 V, vendor working figure |
| LTE modem draw | about 120 to 240 Wh/day | 5 to 10 W [A]; measure it |

The modem, not the controller, is likely the dominant monitoring load. At 10 W it would use the usable bank in about 3 weeks without charging.

## 3. Battery bank

The bank is made of Renogy 100 Ah packs, each with its own BMS. Four have RS485 ports and one does not, so at least two models are in use. Exact models are not yet known [V]. Limits below come from two Renogy 12 V 100 Ah manuals, the Smart self-heating (RBT100LFP12SH) and the Core Mini self-heating:

| Item | Smart | Core Mini |
|---|---|---|
| Charging blocked | At or below 0 °C, until 5 °C | At or below 0 °C, until 5 °C |
| Charging blocked, hot | At or above 55 °C | At or above 55 °C |
| Continuous discharge, per pack | 100 A | 100 A |
| Charge current needed for built-in heating, per pack | Above 4 A | Above 10 A |
| RS485 data port | Yes | Not listed in the manual text searched |

Consequences:

- If the installed model has the same protection, cold charging is already blocked from every source, including solar.
- Current is not a concern: about 89 A at full inverter load is about 18 A per pack.
- **One pack can disconnect without an obvious sign.** The shunt sees only the total. If one BMS trips, the bank loses 20% of its capacity, but SOC and runtime still assume 500 Ah.
- Mixed models may have different protection limits and share current unequally. Use the most restrictive limits of the models installed.

## 4. Battery temperature sensor

The Orion XS does not measure battery temperature:

- Its protocol document reports battery temperature as "not available", and its *estimated* battery temperature is the charger's own temperature.
- Its manual states that the low-temperature cutoff works only when another device shares battery temperature, such as a SmartShunt on Victron's Bluetooth network (VE.Smart Networking).

Without a sensor, the Orion cutoff is therefore ineffective, and a battery heater has no measurement to control from. The battery BMS is then the only cold-charge protection.

The SmartShunt accepts Victron's optional "Temperature sensor for BMV-712 Smart and BMV-702" (ASS000100000). It uses the shunt's single auxiliary input and mounts on the positive battery terminal. It provides temperature to the StamPLC over VE.Direct and to the Orion over Bluetooth.

The sensor reads one pack. Mount it on the pack that has no data port; the other four may report their own temperatures.

The sensor does not control solar charging. Cold protection on that path depends on the pack BMS, or on the SRNE if it has its own battery probe [V].

## 5. StamPLC controller

### Serial ports

The ESP32-S3 has three hardware UARTs, and this design uses all three.

| UART use | Proposed connection |
|---|---|
| SmartShunt VE.Direct | Grove Port C (G4, G5) |
| Orion XS VE.Direct | Grove Port A (G1, G2) |
| SRNE Modbus | Onboard RS485, or RS232 transceiver on the expansion pins |

Debug output goes over native USB. A fourth serial device, such as a BMS or inverter link, needs a bus or expander; CAN remains free. Use galvanic isolation on both VE.Direct links [A], because connected grounds around a shunt can create unintended current paths.

If pack data is added later, the packs would share the RS485 bus with the SRNE; see MONITORING.md.

### Digital inputs

- AC circuit energized
- Inverter commanded on
- Charger relay feedback
- Momentary arm button
- Bypass position

AC sensing needs isolated interface devices, because the inputs accept 5 to 36 VDC only. Feedback matters: a commanded relay is not proof of a changed state.

### Relays

Four channels, rated 5 A at 250 VAC or 28 VDC. All four are assigned; see CONTROL.md.

They sit behind an I2C I/O expander. Their state through controller reset, crash, and brownout is not documented on the product page. Bench-test it before connecting real loads.

### Temperature

The StamPLC is rated 0 to 40 °C. A closed trailer in a Georgia summer can plausibly exceed that, and winter can go below it. Log the installed location's temperature before committing, and plan for ventilation, placement, or a wider-range controller.

## 6. VE.Direct library

Source reviewed: `osh-labs/VE.Direct_mppt_arduino`, v0.1.0. The framing and HEX layers are reusable, but the library is MPPT-specific and its README lists hardware validation as pending.

| Gap | Consequence |
|---|---|
| No SOC, consumed Ah, time-to-go, alarm, or aux fields | The main SmartShunt values are discarded |
| Each valid frame replaces the full data record | Victron sends multiple blocks with different fields; each block erases the other's values |
| `---` (value unavailable) is read as 0 | An unsynchronized shunt would show 0% SOC and could cause a false shutdown |
| Orion XS Text fields are ignored | The Orion does send Text data, but its DC input, power, mode, and off-reason values are discarded |
| `setChargeCurrentLimit()` writes the stored setting | Not suitable for dynamic control; use the temporary register |
| HEX calls block for up to 500 ms, then retry | Needs a separate task so control logic is not delayed |

These gaps apply to v0.1.0. An extension for the SmartShunt and Orion XS is in progress in the library repository. Pin a tagged release here when it is ready.
