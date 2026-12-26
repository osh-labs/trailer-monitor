// The Now view: the present state of the trailer. app.js polls /api/now for all views.
import { poll } from "../api.js";

const LIVE_CHECK_MS = 5000;
const LIVE_EVERY_MS = 240000;
const LIVE_RETRY_MS = 30000;
const LIVE_OLD_S = 15;
// A status comes every 5 minutes, or every 15 at most. After this time it is stale.
const STATUS_OLD_S = 1200;

// Name: group in `status`, decimals, unit. `live` has the same names without groups.
const FIELDS = {
  soc_pct: ["shunt", 1, "%"],
  battery_v: ["shunt", 3, "V"],
  battery_a: ["shunt", 2, "A"],
  orion_in_v: ["orion", 2, "V"],
  orion_out_a: ["orion", 2, "A"],
  pv_w: ["solar", 0, "W"],
  solar_a: ["solar", 2, "A"],
  load_a: ["derived", 2, "A"],
  runtime_15_min: ["derived", 0, "min"],
  time_to_full_min: ["derived", 0, "min"],
  ac_source: ["derived"],
  ac_on: ["inputs"],
  inverter_cmd: ["inputs"],
};

let session = null;

export function mount(element, context) {
  const mine = { context, liveMs: 0 };
  element.replaceChildren("Loading");
  const stopWatch = context.watchNow((now) => {
    if (now.answer) {
      element.replaceChildren(...content(context.format, now));
    }
  });
  const stopPoll = poll(() => askLive(mine), LIVE_CHECK_MS);
  session = {
    stop() {
      stopWatch();
      stopPoll();
    },
  };
}

export function unmount() {
  session?.stop();
  session = null;
}

// Ask the trailer for live messages. Without them the page shows the last status.
async function askLive(mine) {
  if (Date.now() < mine.liveMs) {
    return;
  }
  mine.liveMs = Date.now() + LIVE_EVERY_MS;
  try {
    await mine.context.api.post("/api/live", {});
  } catch {
    mine.liveMs = Date.now() + LIVE_RETRY_MS;
  }
}

function content(format, { answer, receivedMs }) {
  const make = format.element;
  const elapsedS = Math.max(0, Math.floor((Date.now() - receivedMs) / 1000));
  const since = (seconds) => (seconds === null ? null : seconds + elapsedS);
  const statusAgeS = since(answer.status_age_s);
  const linkAgeS = since(answer.link.age_s);
  const snapshot = {
    format,
    live: elapsedS <= LIVE_OLD_S ? answer.live : null,
    status: answer.status ?? {},
    statusAgeS,
    old: answer.link.offline || statusAgeS === null || statusAgeS > STATUS_OLD_S,
  };
  const show = (name, text) => read(snapshot, name, text);
  const tile = (name, { text, note }) => make("div", { className: "tile" },
    make("div", { className: "muted" }, name),
    make("div", { className: "figure" }, text),
    note ? make("div", { className: "muted" }, note) : null);
  const extra = (main, label, other) => ({
    text: main.text,
    note: [main.note, `${label}: ${other.text}`].filter(Boolean).join("; "),
  });
  const onOff = (on) => (on ? "on" : "off");
  const minutes = (word) => (number) => (number < 0 ? word : format.age(number * 60));
  let source = "no status received";
  if (snapshot.live) {
    source = "live values";
  } else if (statusAgeS !== null) {
    source = `values from the status, ${format.age(statusAgeS)} old`;
  }
  return [
    make("h2", {}, "Open alarms"),
    alarmList(format, answer.alarms, answer.now_s + elapsedS),
    make("h2", {}, "Battery"),
    make("div", { className: "tiles" },
      tile("State of charge", soc(show("soc_pct"), format.UNKNOWN)),
      tile("Runtime at the present load", show("runtime_15_min", minutes("no load"))),
      tile("Load", show("load_a")),
      tile("Battery voltage", show("battery_v")),
      tile("Battery current (+ is charging)", show("battery_a"))),
    make("h2", {}, "Charging"),
    make("div", { className: "tiles" },
      tile("Solar", extra(show("solar_a"), "panels", show("pv_w"))),
      tile("Orion DC-DC charger", extra(show("orion_out_a"), "input", show("orion_in_v"))),
      tile("Time to full", show("time_to_full_min", minutes("not charging")))),
    make("h2", {}, "AC and system"),
    make("div", { className: "tiles" },
      tile("AC source", show("ac_source", format.words)),
      tile("AC circuit", show("ac_on", onOff)),
      tile("Inverter switch", show("inverter_cmd", onOff)),
      tile("Mode", {
        text: format.words(answer.mode),
        note: answer.link.offline ? "last known" : null,
      }),
      tile("Last message", {
        text: linkAgeS === null ? "never" : `${format.age(linkAgeS)} ago`,
        note: source,
      })),
  ];
}

// The text of one value, and a note. `text` turns a valid value into words.
function read({ format, live, status, statusAgeS, old }, name, text) {
  const [group, decimals, unit] = FIELDS[name];
  const isLive = Boolean(live) && name in live;
  const found = isLive ? live[name] : status[group]?.[name];
  const entry = (isLive ? live : status).not_valid?.[name];
  if (!isLive && status[group]?.state === "not_installed") {
    return { text: "not installed" };
  }
  if (entry) {
    // The age in a status was true when the status was sent.
    const ageS = (entry.age_s ?? 0) + (isLive ? 0 : statusAgeS ?? 0);
    return {
      text: format.words(entry.state),
      state: entry.state,
      note: entry.age_s === undefined ? null : `last valid ${format.age(ageS)} ago`,
    };
  }
  if (found === null || found === undefined) {
    return { text: format.UNKNOWN };
  }
  const shown = text ? text(found) : format.reading(found, decimals, unit);
  if (!isLive && old) {
    return {
      text: format.UNKNOWN,
      note: statusAgeS === null ? `last ${shown}` : `last ${shown}, ${format.age(statusAgeS)} ago`,
    };
  }
  // Beside live values, a value that only a status holds shows its age.
  return {
    text: shown,
    note: live && !isLive ? `from the status, ${format.age(statusAgeS)} old` : null,
  };
}

// A state of charge that is not valid is always "unknown". Its state goes to the note.
function soc(main, unknown) {
  if (!main.state) {
    return main;
  }
  return { text: unknown, note: [main.text, main.note].filter(Boolean).join(", ") };
}

function alarmList(format, alarms, nowS) {
  const make = format.element;
  if (alarms.length === 0) {
    return make("p", { className: "panel" }, "None");
  }
  return make("div", { className: "panel" },
    ...alarms.map((alarm) => make("p", { className: alarm.level ?? "" },
      make("strong", {}, format.words(alarm.name)),
      ` (${format.words(alarm.level)}), `,
      alarm.raised_s === null ? "start time unknown"
        : `for ${format.age(nowS - alarm.raised_s)}`,
      alarm.ack_s === null ? null : ", acknowledged")),
    make("a", { href: "#alarms" }, "Show the alarms"));
}
