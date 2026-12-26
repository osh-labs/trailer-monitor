// The Settings view: the mode and the alarm limits of the trailer.
//
// A change is a request to the trailer. The page shows the trailer's answer to it.
import { poll } from "../api.js";

const EVERY_MS = 5000;
const REQUESTS_READ = 100; // most of them ask for live values and are not shown
const REQUESTS_SHOWN = 10;
const DELAY_MAX_S = 3600;
const LOCAL_ONLY_MODE = "bypass"; // can be set at the trailer only
const PARTS = { raise: "Raise at", clear: "Clear at", delay_s: "Delay" };
const RESULTS = {
  applied: "applied",
  no_answer: "no answer from the trailer",
  not_sent: "not sent: the service has no connection to the message broker",
};

let session = null;

export function mount(element, context) {
  const make = context.format.element;
  const mine = {
    context,
    turn: 0,
    busy: false,
    sent: null, // the number of the last request of this page
    config: null,
    inputs: new Map(), // alarm name to its inputs by part
    message: make("p", { className: "banner warning", hidden: true }),
    outcome: make("div", { className: "panel", hidden: true }),
    readOnly: make("p", { className: "muted", hidden: true },
      "This login can read the settings but not change them."),
    mode: make("p", {}, "Loading"),
    choice: make("select", { required: true }),
    alarms: make("div", { className: "tiles" }),
    alarmNote: make("p", { className: "muted" }, "Loading"),
    requests: make("div", {}, "Loading"),
  };
  mine.outcome.setAttribute("role", "status");
  mine.modeSend = make("button", { type: "submit" }, "Send the mode");
  mine.modeSet = make("fieldset", { disabled: true },
    make("label", {}, "New mode ", mine.choice), mine.modeSend);
  mine.limitSend = make("button", { type: "submit" }, "Send the changed limits");
  mine.limitSet = make("fieldset", { disabled: true }, mine.alarms, mine.limitSend);
  const form = (fields, send) => {
    const node = make("form", {}, fields);
    node.addEventListener("submit", (event) => {
      event.preventDefault();
      send(mine);
    });
    return node;
  };
  element.replaceChildren(mine.message, mine.outcome, mine.readOnly,
    make("h2", {}, "Mode"), mine.mode, form(mine.modeSet, sendMode),
    make("h2", {}, "Alarm limits"), mine.alarmNote, form(mine.limitSet, sendLimits),
    make("h2", {}, "Recent requests"), mine.requests);
  mine.stop = poll(() => refresh(mine), EVERY_MS);
  session = mine;
}

export function unmount() {
  session?.stop();
  session = null;
}

function say(mine, text) {
  mine.message.textContent = text;
  mine.message.hidden = !text;
}

async function refresh(mine) {
  const { api } = mine.context;
  const turn = ++mine.turn;
  let answers;
  try {
    answers = await Promise.all([
      api.get("/api/now"),
      api.get("/api/config"),
      api.get(`/api/requests?limit=${REQUESTS_READ}`)]);
  } catch (error) {
    if (turn === mine.turn) {
      say(mine, `${api.describe(error)} The settings may be old.`);
    }
    return;
  }
  if (turn !== mine.turn) {
    return; // a newer refresh is on its way
  }
  const [now, config, { requests }] = answers;
  say(mine, "");
  mine.config = config;
  renderMode(mine, now);
  renderLimits(mine);
  renderRequests(mine, requests);
  allow(mine);
}

// Who may use the forms, and when.
function allow(mine) {
  const control = mine.context.me.role === "control";
  mine.readOnly.hidden = control;
  mine.modeSend.hidden = !control;
  mine.limitSend.hidden = !control;
  mine.modeSet.disabled = !control || mine.busy || !mine.config;
  mine.limitSet.disabled = !control || mine.busy || mine.inputs.size === 0;
}

function renderMode(mine, now) {
  const { format } = mine.context;
  mine.mode.textContent = `Present mode: ${format.words(now.mode)}${
    now.link.offline ? " (last known, the trailer is offline)" : ""}`;
  if (mine.choice.options.length === 0) {
    const option = (value, text) => format.element("option", { value }, text);
    mine.choice.append(option("", "Choose a mode"),
      ...mine.config.modes.filter((mode) => mode !== LOCAL_ONLY_MODE)
        .map((mode) => option(mode, format.words(mode))));
  }
}

// The default value of an input is what the trailer has. The value is what the user wants.
function renderLimits(mine) {
  const { format } = mine.context;
  const { config, alarms, config_received_s: receivedS } = mine.config;
  mine.alarmNote.textContent = config
    ? `From the trailer, received ${format.time(receivedS)}.`
    : "The trailer has not sent its settings yet, so the limits cannot be changed.";
  if (mine.alarms.children.length === 0 || (config && mine.inputs.size === 0)) {
    mine.alarms.replaceChildren(...Object.entries(alarms)
      .filter(([, alarm]) => alarm.settable)
      .map(([name, alarm]) => tile(mine, name, alarm, config?.thresholds?.[name])));
  }
  for (const [name, inputs] of mine.inputs) {
    for (const [part, input] of Object.entries(inputs)) {
      const number = config?.thresholds?.[name]?.[part];
      if (number === null || number === undefined) {
        continue;
      }
      const edited = isEdited(input);
      const text = number.toFixed(part === "delay_s" ? 0 : alarms[name].decimals);
      if (input.defaultValue !== text) {
        input.defaultValue = text;
      }
      if (!edited) {
        input.value = text;
      }
    }
  }
}

function isEdited(input) {
  return input.value === "" ? input.defaultValue !== ""
    : Number(input.value) !== Number(input.defaultValue);
}

function tile(mine, name, alarm, levels) {
  const { format } = mine.context;
  const make = format.element;
  const measured = (number) => format.value(number, alarm.decimals, alarm.unit);
  const inputs = {};
  const rows = Object.keys(PARTS).filter((part) => part in (levels ?? {})).map((part) => {
    const input = make("input", { type: "number", required: true, step: "1" });
    if (part === "delay_s") {
      input.min = "0";
      input.max = String(DELAY_MAX_S);
    } else {
      const text = (number) => (number / 10 ** alarm.decimals).toFixed(alarm.decimals);
      input.step = text(1);
      if (part === "raise") {
        input.min = text(alarm.lo);
        input.max = text(alarm.hi);
      }
    }
    inputs[part] = input;
    const unit = part === "delay_s" ? "s" : (alarm.unit === "C" ? "\u00b0C" : alarm.unit);
    return make("label", {}, `${PARTS[part]} (${unit}) `, input);
  });
  if (rows.length) {
    mine.inputs.set(name, inputs);
  }
  return make("div", { className: "tile" },
    make("strong", {}, format.words(name)),
    make("div", { className: "muted" }, format.words(alarm.level)),
    make("div", { className: "muted" },
      `Raise at ${measured(alarm.lo)} to ${measured(alarm.hi)}`,
      name === "reserve_low" ? " below the reserve target" : null),
    ...rows);
}

function sendMode(mine) {
  return send(mine, "/api/mode", { mode: mine.choice.value }, () => {
    mine.choice.value = "";
  });
}

// Send every part of each changed alarm: the trailer checks them together.
function sendLimits(mine) {
  const thresholds = {};
  for (const [name, inputs] of mine.inputs) {
    if (Object.values(inputs).some(isEdited)) {
      thresholds[name] = Object.fromEntries(Object.entries(inputs)
        .map(([part, input]) => [part, Number(input.value)]));
    }
  }
  if (Object.keys(thresholds).length === 0) {
    report(mine, "No limit was changed.");
    return undefined;
  }
  return send(mine, "/api/thresholds", { thresholds });
}

async function send(mine, path, body, done = () => {}) {
  if (mine.busy) {
    return;
  }
  const { api } = mine.context;
  mine.busy = true;
  mine.sent = null;
  allow(mine);
  report(mine, "Sending");
  try {
    mine.sent = (await api.post(path, body)).request;
    report(mine, `Request ${mine.sent}: waiting for the trailer.`);
    done();
  } catch (error) {
    if (error.word === "no_answer") {
      report(mine, "No answer from the server. Look at the recent requests before you try again.");
    } else if (error.word === "not_allowed") {
      report(mine, "Not sent. This mode cannot be set from here.");
    } else if (error.data?.problems) {
      report(mine, "Not sent. The limits are not accepted:", error.data.problems);
    } else {
      report(mine, `Not sent. ${api.describe(error)}`);
    }
  }
  mine.busy = false;
  allow(mine);
  await refresh(mine);
}

function report(mine, text, details = []) {
  const make = mine.context.format.element;
  const lines = [text, ...details];
  mine.outcome.hidden = false;
  // The text is read aloud when it changes, so the same text is not set again.
  if (mine.outcome.dataset.text !== lines.join("\n")) {
    mine.outcome.dataset.text = lines.join("\n");
    mine.outcome.replaceChildren(...lines.map((line) => make("p", {}, line)));
  }
}

function resultText(format, result) {
  if (result === null) {
    return "waiting for the trailer";
  }
  return RESULTS[result] ?? `refused: ${format.words(result)}`;
}

function renderRequests(mine, requests) {
  const { format } = mine.context;
  const make = format.element;
  const own = requests.find((item) => item.request === mine.sent);
  if (own) {
    const answer = mine.config.config;
    const refused = answer?.request === own.request ? Object.entries(answer.rejected ?? {}) : [];
    report(mine, `Request ${own.request}: ${resultText(format, own.result)}.`,
      refused.map(([name, word]) => `${format.words(name)}: ${format.words(word)}`));
  }
  const shown = requests.filter((item) => item.kind !== "in_live").slice(0, REQUESTS_SHOWN);
  mine.requests.replaceChildren(...(shown.length ? shown.map((item) =>
    make("article", { className: "panel" },
      make("p", {}, make("strong", {}, resultText(format, item.result))),
      make("p", {}, content(format, item)),
      make("p", { className: "muted" },
        `Request ${item.request}, ${format.time(item.sent_s)}, ${item.by}`)))
    : [make("p", { className: "panel" }, "None")]));
}

// What a request asks for, in words.
function content(format, { kind, body }) {
  if (kind === "in_mode") {
    return `Mode: ${format.words(body?.mode)}`;
  }
  const limits = Object.entries(body?.thresholds ?? {}).map(([name, levels]) => {
    const parts = Object.entries(levels)
      .map(([part, number]) => `${(PARTS[part] ?? part).toLowerCase()} ${number}`);
    return `${format.words(name)}: ${parts.join(", ")}`;
  });
  return `Limits: ${limits.join("; ")}`;
}
