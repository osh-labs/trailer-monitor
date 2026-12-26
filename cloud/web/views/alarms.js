// The Alarms view: open and past alarm instances, and their acknowledgement.
import { poll } from "../api.js";

const EVERY_MS = 30000;
const PAGE = 50;
const LIMIT_MAX = 500; // of one answer

let session = null;

export function mount(element, context) {
  const make = context.format.element;
  const mine = {
    context,
    limit: PAGE,
    busy: new Set(), // ids with an acknowledgement on its way
    turn: 0,
    open: [],
    message: make("p", { className: "banner warning", hidden: true }),
    openList: make("div", {}, "Loading"),
    pastList: make("div", {}, "Loading"),
    older: make("button", { type: "button", hidden: true }, "Show older alarms"),
  };
  mine.older.addEventListener("click", () => {
    mine.limit = Math.min(mine.limit + PAGE, LIMIT_MAX);
    refresh(mine);
  });
  element.replaceChildren(mine.message, make("h2", {}, "Open alarms"), mine.openList,
    make("h2", {}, "Past alarms"), mine.pastList, mine.older);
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
  const { api, format } = mine.context;
  const turn = ++mine.turn;
  const { limit } = mine;
  let open;
  let all;
  try {
    [open, all] = await Promise.all([
      api.get(`/api/alarms?state=open&limit=${LIMIT_MAX}`),
      api.get(`/api/alarms?state=all&limit=${limit}`)]);
  } catch (error) {
    if (turn === mine.turn) {
      say(mine, `${api.describe(error)} The list may be old.`);
    }
    return;
  }
  if (turn !== mine.turn) {
    return; // a newer refresh is on its way
  }
  say(mine, "");
  mine.open = open.alarms;
  renderOpen(mine);
  const past = all.alarms.filter((alarm) => alarm.cleared_s !== null);
  mine.pastList.replaceChildren(...(past.length ? past.map((alarm) => card(mine, alarm))
    : [format.element("p", { className: "panel" }, "None")]));
  mine.older.hidden = all.alarms.length < limit || limit >= LIMIT_MAX;
}

function renderOpen(mine) {
  const make = mine.context.format.element;
  mine.openList.replaceChildren(...(mine.open.length
    ? mine.open.map((alarm) => card(mine, alarm))
    : [make("p", { className: "panel" }, "None")]));
}

function card(mine, alarm) {
  const { format, me } = mine.context;
  const make = format.element;
  const line = (text) => make("p", {}, text);
  const measured = (number) => format.value(number, alarm.decimals, alarm.unit);
  const details = [];
  if (alarm.value !== null) {
    details.push(`value ${measured(alarm.value)}`);
  }
  if (alarm.threshold !== null) {
    details.push(`limit ${measured(alarm.threshold)}`);
  }
  if (alarm.fault_code !== null) {
    details.push(`fault code ${alarm.fault_code}`);
  }
  const isOpen = alarm.cleared_s === null;
  return make("article", { className: "panel" },
    make("p", { className: alarm.level ?? "" },
      make("strong", {}, format.words(alarm.name)), ` (${format.words(alarm.level)})`),
    line(`Raised: ${format.time(alarm.raised_s)}`),
    isOpen ? null : line(`Cleared: ${format.time(alarm.cleared_s)}`),
    details.length ? line(`At the start: ${details.join(", ")}`) : null,
    alarm.ack_s === null ? null
      : line(`Acknowledged: ${format.time(alarm.ack_s)}, ${alarm.ack_by ?? format.UNKNOWN}`),
    isOpen && alarm.ack_s === null && me.role === "control" ? ackButton(mine, alarm) : null);
}

function ackButton(mine, alarm) {
  const button = mine.context.format.element("button",
    { type: "button", disabled: mine.busy.has(alarm.id) }, "Acknowledge");
  button.addEventListener("click", () => acknowledge(mine, alarm.id));
  return button;
}

async function acknowledge(mine, id) {
  const { api } = mine.context;
  mine.busy.add(id);
  renderOpen(mine);
  let failure = null;
  try {
    await api.post(`/api/alarms/${id}/ack`, {});
  } catch (error) {
    failure = `Not acknowledged. ${api.describe(error)}`;
  }
  mine.busy.delete(id);
  await refresh(mine);
  if (failure) {
    renderOpen(mine); // the button must work again, even if the refresh failed
    say(mine, failure);
  }
}
