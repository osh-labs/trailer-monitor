// The Health view: devices, the controller, and what arrived in the last 24 hours.
import { poll } from "../api.js";

const EVERY_MS = 30000;
const DEVICES = { shunt: "SmartShunt", orion: "Orion", solar: "Solar controller" };

let session = null;

export function mount(element, context) {
  const make = context.format.element;
  const message = make("p", { className: "banner warning", hidden: true });
  const body = make("div", {}, "Loading");
  element.replaceChildren(message, body);
  const stop = poll(async () => {
    try {
      const health = await context.api.get("/api/health");
      body.replaceChildren(...content(context.format, health));
      message.hidden = true;
    } catch (error) {
      message.textContent = `${context.api.describe(error)} The values may be old.`;
      message.hidden = false;
    }
  }, EVERY_MS);
  session = { stop };
}

export function unmount() {
  session?.stop();
  session = null;
}

function content(format, health) {
  const make = format.element;
  const ago = (seconds) => (seconds === null ? "never" : `${format.age(seconds)} ago`);
  const count = (number) => format.value(number, 0, null);
  const plc = health.plc ?? {};
  const system = health.system ?? {};
  const day = health.last_24h;
  const rejects = Object.entries(day.rejects);
  return [
    make("p", { className: "muted" }, `As of ${format.time(health.now_s)}`),
    make("h2", {}, "Devices"),
    ...Object.entries(health.devices).map(([group, device]) =>
      make("div", {}, make("h3", {}, DEVICES[group] ?? group), format.table([
        ["State", format.words(device.state)],
        ["Coverage of the newest minute record", format.value(device.coverage_pct, 0, "%")],
        ["Age of its data in the last status", format.age(device.age_s)],
      ]))),
    make("h2", {}, "Messages"),
    format.table([
      ["Newest minute record", health.minute_age_s === null ? "never"
        : `${ago(health.minute_age_s)} (${format.time(health.minute_time_s)})`],
      ["Last status", ago(health.status_age_s)],
    ]),
    make("h2", {}, "Controller, at the last status"),
    format.table([
      ["Supply voltage", format.reading(plc.plc_v, 2, "V")],
      ["Enclosure temperature", format.reading(plc.enclosure_temp_c, 1, "C")],
      ["WiFi signal", format.reading(plc.wifi_dbm, 0, "dBm")],
      ["Free memory", format.reading(plc.free_kb, 0, "KB")],
      ["Firmware", system.firmware ?? format.UNKNOWN],
      ["Reason of the last restart", format.words(system.reset_reason)],
      ["Boot number", count(health.boot)],
      ["Boot first seen", format.time(health.boot_seen_s)],
      ["Uptime", format.age(health.uptime_s)],
      ["Counter ID", count(system.counter_id)],
      ["Records waiting to be sent", count(system.backfill_waiting)],
      ["Records lost", count(system.backfill_lost)],
      ["Live messages end in", format.age(system.live_s_left)],
    ]),
    make("h2", {}, "Last 24 hours"),
    format.table([
      ["Minute records", count(day.rows.minute)],
      ["Events", count(day.rows.event)],
      ["Missing records", count(day.missing_seq)],
      ["Rejected messages", rejects.length === 0 ? "none"
        : rejects.map(([reason, number]) => `${format.words(reason)}: ${number}`).join(", ")],
    ]),
  ];
}
