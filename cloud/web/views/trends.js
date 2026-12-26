// The Trends view: charts of the minute records.
import { poll } from "../api.js";
import { draw } from "../chart.js";

const EVERY_MS = 60000;
const RANGES = [["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]];
const CHARTS = [
  ["soc_pct", "State of charge"],
  ["battery_v", "Battery voltage"],
  ["battery_a", "Battery current (+ is charging)"],
  ["load_a", "Load"],
  ["pv_w", "Solar power"],
  ["orion_out_a", "Orion output"],
  ["battery_temp_c", "Battery temperature"],
  ["enclosure_temp_c", "Enclosure temperature"],
  ["solar_temp_c", "Solar charger temperature"],
];

let session = null;

export function mount(element, context) {
  const make = context.format.element;
  const mine = {
    context,
    range: RANGES[0][0],
    turn: 0,
    answer: null,
    message: make("p", { className: "banner warning", hidden: true }),
    buttons: RANGES.map(([range, text]) => {
      const button = make("button", { type: "button" }, text);
      button.dataset.range = range;
      button.addEventListener("click", () => choose(mine, range));
      return button;
    }),
    charts: CHARTS.map(([name, title]) => {
      const canvas = make("canvas");
      canvas.setAttribute("role", "img");
      canvas.setAttribute("aria-label", `Chart: ${title}`);
      return { name, title, canvas, note: make("p", { className: "muted" }, "Loading") };
    }),
  };
  mark(mine);
  element.replaceChildren(
    make("p", {}, ...mine.buttons.flatMap((button) => [button, " "])),
    mine.message,
    ...mine.charts.map(({ title, canvas, note }) => make("section", { className: "panel" },
      make("h3", {}, title), canvas, note)));
  const redraw = () => {
    if (mine.answer) {
      render(mine);
    }
  };
  const scheme = matchMedia("(prefers-color-scheme: dark)");
  window.addEventListener("resize", redraw);
  scheme.addEventListener("change", redraw);
  const stopPoll = poll(() => refresh(mine), EVERY_MS);
  mine.stop = () => {
    stopPoll();
    window.removeEventListener("resize", redraw);
    scheme.removeEventListener("change", redraw);
  };
  session = mine;
}

export function unmount() {
  session?.stop();
  session = null;
}

function mark(mine) {
  for (const button of mine.buttons) {
    button.setAttribute("aria-pressed", String(button.dataset.range === mine.range));
    button.disabled = button.dataset.range === mine.range;
  }
}

function choose(mine, range) {
  mine.range = range;
  mine.answer = null; // the old charts would be wrong under the new range
  mark(mine);
  render(mine);
  refresh(mine);
}

async function refresh(mine) {
  const { api } = mine.context;
  const turn = ++mine.turn;
  const fields = CHARTS.map(([name]) => name).join(",");
  let answer = null;
  let failure = "";
  try {
    answer = await api.get(`/api/trend?range=${mine.range}&fields=${fields}`);
  } catch (error) {
    failure = api.describe(error);
  }
  if (turn !== mine.turn) {
    return; // a newer refresh is on its way
  }
  if (answer) {
    mine.answer = answer;
  } else if (mine.answer) {
    failure += " The charts may be old.";
  }
  mine.message.textContent = failure;
  mine.message.hidden = !failure;
  render(mine, failure ? "Not available" : "Loading");
}

function render(mine, missing = "Loading") {
  for (const { name, canvas, note } of mine.charts) {
    canvas.hidden = !mine.answer;
    if (!mine.answer) {
      note.textContent = missing;
      continue;
    }
    const { t, fields } = mine.answer;
    const field = fields[name];
    const unit = field.unit === "C" ? "\u00b0C" : field.unit;
    draw(canvas, { t, series: [field], unit, decimals: field.decimals });
    note.textContent = summary(mine.context.format, t, field);
  }
}

// The chart in words: the newest value with its time, and the limits.
function summary(format, t, field) {
  const main = field.avg ?? field.last;
  const newest = main.findLastIndex((number) => number !== null);
  if (newest < 0) {
    return "No data in this range.";
  }
  const present = (list) => list.filter((number) => number !== null);
  const text = (number) => format.value(number, field.decimals, field.unit);
  return [
    `Newest ${text(main[newest])}, ${format.time(t[newest])}.`,
    `Lowest ${text(Math.min(...present(field.min ?? main)))},`,
    `highest ${text(Math.max(...present(field.max ?? main)))}.`,
  ].join(" ");
}
