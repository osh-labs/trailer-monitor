// The shell: login data, notices, navigation, and the loading of views.
import * as api from "./api.js";
import * as format from "./format.js";

const VIEWS = ["now", "trends", "alarms", "health", "reports", "settings"];
const ME_EVERY_MS = 60000;
const NOTICES = {
  alerts_not_configured: "Phone alerts are not configured.",
  broker_down: "The service has no connection to the message broker. Data may be old.",
  dev_login: "Development login: the login check is off.",
};

const nav = document.getElementById("nav");
const notices = document.getElementById("notices");
const main = document.getElementById("view");
const context = { api, format, me: null };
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
  for (const link of nav.children) {
    if (link.dataset.view === name) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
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

function banner(text) {
  return format.element("p", { className: "banner warning" }, text);
}

async function loadMe() {
  let me;
  try {
    me = await api.get("/api/me");
  } catch (error) {
    notices.replaceChildren(banner(api.describe(error)));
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
}

nav.append(...VIEWS.map((name) => {
  const link = format.element("a", { href: `#${name}` }, title(name));
  link.dataset.view = name;
  return link;
}));
api.poll(loadMe, ME_EVERY_MS);
