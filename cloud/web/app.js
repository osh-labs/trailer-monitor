// The shell: login data, notices, the link state, navigation, and the loading of views.
import * as api from "./api.js";
import * as format from "./format.js";

const VIEWS = ["now", "trends", "alarms", "health", "reports", "settings"];
const ME_EVERY_MS = 60000;
const NOW_EVERY_MS = 5000;
const NOTICES = {
  alerts_not_configured: "Phone alerts are not configured.",
  broker_down: "The service has no connection to the message broker. Data may be old.",
  dev_login: "Development login: the login check is off.",
};

const nav = document.getElementById("nav");
const link = document.getElementById("link");
const notices = document.getElementById("notices");
const main = document.getElementById("view");
const context = { api, format, me: null, watchNow };
// The newest answer of /api/now, its arrival time, and why the last request failed.
const now = { answer: null, receivedMs: 0, failure: null };
const watchers = new Set();
let current = null; // the mounted view module
let choice = 0; // counts the changes of view, to drop a late import

function chosen() {
  const name = location.hash.slice(1);
  return VIEWS.includes(name) ? name : VIEWS[0];
}

function title(name) {
  return name[0].toUpperCase() + name.slice(1);
}

async function show() {
  const name = chosen();
  const mine = ++choice;
  for (const item of nav.children) {
    if (item.dataset.view === name) {
      item.setAttribute("aria-current", "page");
    } else {
      item.removeAttribute("aria-current");
    }
  }
  document.title = `${title(name)} - Trailer power`;
  if (current) {
    const old = current;
    current = null;
    old.unmount();
  }
  // Each view gets its own element, so a late answer cannot draw over the next view.
  const pane = format.element("div");
  main.replaceChildren(pane);
  let view;
  try {
    view = await import(`./views/${name}.js`);
  } catch {
    if (mine === choice) {
      pane.replaceChildren(format.element("p", { className: "panel" },
        `${title(name)}: not available`));
    }
    return;
  }
  if (mine === choice) {
    current = view;
    view.mount(pane, context);
  }
}

function banner(text, level = "warning") {
  return format.element("p", { className: `banner ${level}` }, text);
}

// Call `watcher(now)` for each change, and at once if there is an answer already.
// Returns a function that stops it.
function watchNow(watcher) {
  watchers.add(watcher);
  if (now.answer) {
    watcher(now);
  }
  return () => watchers.delete(watcher);
}

function tellNow() {
  showLink();
  for (const watcher of watchers) {
    watcher(now);
  }
}

async function loadNow() {
  if (now.answer) {
    tellNow(); // after a pause, the old values must not look new
  }
  try {
    now.answer = await api.get("/api/now");
    now.receivedMs = Date.now();
    now.failure = null;
  } catch (error) {
    now.failure = api.describe(error);
  }
  tellNow();
}

// On every view: that the server cannot be reached, and that the trailer is offline.
function showLink() {
  const banners = [];
  if (now.failure) {
    banners.push(banner(now.failure));
  }
  if (now.answer?.link.offline) {
    const { age_s: ageS } = now.answer.link;
    const elapsedS = Math.max(0, Math.floor((Date.now() - now.receivedMs) / 1000));
    banners.push(banner(ageS === null ? "Trailer offline. No message has arrived."
      : `Trailer offline. Last message ${format.age(ageS + elapsedS)} ago.`, "critical"));
  }
  // A screen reader reads each change aloud, so the same text is not written again.
  const text = banners.map((node) => node.textContent).join("");
  if (text !== link.textContent) {
    link.replaceChildren(...banners);
  }
}

async function loadMe() {
  let me;
  try {
    me = await api.get("/api/me");
  } catch (error) {
    if (!context.me) { // later, loadNow reports a failure
      notices.replaceChildren(banner(api.describe(error)));
    }
    return;
  }
  notices.replaceChildren(...me.notices.map((word) =>
    banner(NOTICES[word] ?? format.words(word))));
  document.getElementById("user").textContent = `${me.email} (${me.role})`;
  if (context.me) {
    Object.assign(context.me, me);
    return;
  }
  context.me = me;
  window.addEventListener("hashchange", show);
  show();
  api.poll(loadNow, NOW_EVERY_MS);
}

nav.append(...VIEWS.map((name) => {
  const item = format.element("a", { href: `#${name}` }, title(name));
  item.dataset.view = name;
  return item;
}));
api.poll(loadMe, ME_EVERY_MS);
