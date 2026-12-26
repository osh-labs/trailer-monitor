// The Reports view: event reports, and the energy of each day.
import { poll } from "../api.js";

const EVERY_MS = 60000;
const DAYS = 30;
const NAME_MAX = 80;
const REFUSED = {
  bad_name: `A name has 1 to ${NAME_MAX} printable characters.`,
  conflict: "Another user has started or stopped a report.",
};

let session = null;

export function mount(element, context) {
  const make = context.format.element;
  const mine = {
    context,
    turn: 0,
    chosen: null, // the id of the report whose summary is shown
    busy: false,
    reports: [],
    message: make("p", { className: "banner warning", hidden: true }),
    name: make("input", { type: "text", maxLength: NAME_MAX, required: true }),
    begin: make("button", { type: "submit" }, "Start the report"),
    list: make("div", {}, "Loading"),
    summary: make("div"),
    energy: make("div", {}, "Loading"),
  };
  mine.form = make("form", { className: "panel", hidden: true },
    make("label", {}, "Name of the new report ", mine.name), mine.begin);
  mine.form.addEventListener("submit", (event) => {
    event.preventDefault();
    start(mine);
  });
  element.replaceChildren(mine.message, make("h2", {}, "Event reports"), mine.form,
    mine.list, mine.summary, make("h2", {}, `Energy per day, last ${DAYS} days`), mine.energy);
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
  const { chosen } = mine;
  const zone = -new Date().getTimezoneOffset();
  let answers;
  try {
    answers = await Promise.all([
      api.get("/api/reports"),
      api.get(`/api/energy?days=${DAYS}&tz_min=${zone}`),
      chosen === null ? null : api.get(`/api/reports/${chosen}`)]);
  } catch (error) {
    if (turn === mine.turn) {
      say(mine, `${api.describe(error)} The values may be old.`);
    }
    return;
  }
  if (turn !== mine.turn) {
    return; // a newer refresh is on its way
  }
  const [list, energy, summary] = answers;
  say(mine, "");
  mine.reports = list.reports;
  renderList(mine);
  mine.summary.replaceChildren(...(summary ? summaryOf(mine.context.format, summary) : []));
  mine.energy.replaceChildren(energyTable(mine.context.format, energy));
}

function renderList(mine) {
  const { format, me } = mine.context;
  const make = format.element;
  const control = me.role === "control";
  mine.form.hidden = !control || mine.reports.some((report) => report.stop_s === null);
  mine.begin.disabled = mine.busy;
  if (mine.reports.length === 0) {
    mine.list.replaceChildren(make("p", { className: "panel" }, "None"));
    return;
  }
  mine.list.replaceChildren(...mine.reports.map((report) => {
    const isOpen = report.stop_s === null;
    const show = make("button", { type: "button", disabled: report.id === mine.chosen },
      "Show the summary");
    show.addEventListener("click", () => choose(mine, report.id));
    let stop = null;
    if (isOpen && control) {
      stop = make("button", { type: "button", disabled: mine.busy }, "Stop the report");
      stop.addEventListener("click", () => stopReport(mine, report));
    }
    return make("article", { className: "panel" },
      make("p", {}, make("strong", {}, report.name), isOpen ? " (open)" : null),
      make("p", {}, `${format.time(report.start_s)} to ${
        isOpen ? "now" : format.time(report.stop_s)}`),
      make("p", { className: "muted" }, `Started by ${report.started_by}${
        isOpen ? "" : `, stopped by ${report.stopped_by}`}`),
      show, " ", stop);
  }));
}

function choose(mine, id) {
  mine.chosen = id;
  renderList(mine);
  mine.summary.replaceChildren(
    mine.context.format.element("p", { className: "panel" }, "Loading"));
  refresh(mine);
}

function start(mine) {
  return change(mine, "/api/reports", { name: mine.name.value }, "Not started.", (answer) => {
    mine.name.value = "";
    mine.chosen = answer.id;
  });
}

function stopReport(mine, report) {
  // A stopped report cannot be opened again.
  if (!window.confirm(`Stop the report "${report.name}"?`)) {
    return;
  }
  change(mine, `/api/reports/${report.id}/stop`, {}, "Not stopped.", () => {
    mine.chosen = report.id;
  });
}

// Send one change, then show the new state. The server decides who may do it.
async function change(mine, path, body, failed, done) {
  if (mine.busy) {
    return;
  }
  const { api } = mine.context;
  mine.busy = true;
  renderList(mine);
  let failure = null;
  try {
    done(await api.post(path, body));
  } catch (error) {
    failure = error.word === "no_answer"
      ? "No answer from the server. Look at the list before you try again."
      : `${failed} ${REFUSED[error.word] ?? api.describe(error)}`;
  }
  mine.busy = false;
  await refresh(mine);
  if (failure) {
    say(mine, failure);
  }
  renderList(mine); // the buttons must work again, even if the refresh failed
}

function summaryOf(format, report) {
  const make = format.element;
  const measured = (name, unit) => format.value(report[name], report.decimals[name], unit);
  return [
    make("h3", {}, `Summary: ${report.name}`),
    format.table([
      ["Start", format.time(report.start_s)],
      ["Stop", report.open ? "open, values until now" : format.time(report.stop_s)],
      ["Duration", format.age(report.duration_s)],
      ["Load energy", measured("load_wh", "Wh")],
      ["Solar energy", measured("solar_wh", "Wh")],
      ["Orion energy", measured("orion_wh", "Wh")],
      ["Load, average", `${measured("load_a_avg", "A")}, ${measured("load_w_avg", "W")}`],
      ["Load, peak", measured("load_a_peak", "A")],
      ["State of charge at the start", measured("soc_start", "%")],
      [report.open ? "State of charge now" : "State of charge at the stop",
        measured("soc_end", "%")],
      ["Minutes with data", `${report.minutes_present} of ${report.minutes_expected}`],
    ]),
    report.estimated ? make("p", { className: "muted" },
      "The energy is estimated: records near the start or the stop are missing.") : null,
  ].filter(Boolean);
}

function energyTable(format, { days, decimals }) {
  const make = format.element;
  const names = ["solar_wh", "orion_wh", "load_wh"];
  const head = ["Day", "Solar", "Orion", "Load", "Note"];
  return make("table", {},
    make("thead", {}, make("tr", {}, ...head.map((text) => make("th", { scope: "col" }, text)))),
    make("tbody", {}, ...[...days].reverse().map((day) => {
      const known = names.some((name) => day[name] !== null);
      return make("tr", {}, make("th", { scope: "row" }, day.day),
        ...names.map((name) => make("td", {}, format.value(day[name], decimals[name], "Wh"))),
        make("td", {}, known && day.estimated ? "estimated" : ""));
    })));
}
