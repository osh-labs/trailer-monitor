// Text for values, ages, and times, and the building of page elements.

export const UNKNOWN = "unknown";

const UNITS = { C: "\u00b0C", bits: "", code: "" };

// A scaled integer: value(13012, 3, "V") is "13.012 V".
export function value(scaled, decimals, unit) {
  if (scaled === null || scaled === undefined) {
    return UNKNOWN;
  }
  const places = decimals ?? 0;
  const shown = UNITS[unit] ?? unit ?? "";
  const number = (scaled / 10 ** places).toFixed(places);
  return shown ? `${number} ${shown}` : number;
}

// A number in engineering units, as in the messages of the trailer.
export function reading(number, decimals, unit) {
  if (number === null || number === undefined) {
    return UNKNOWN;
  }
  return value(Math.round(number * 10 ** decimals), decimals, unit);
}

export function age(seconds) {
  if (seconds === null || seconds === undefined) {
    return UNKNOWN;
  }
  const total = Math.max(0, Math.floor(seconds));
  if (total < 60) {
    return `${total} s`;
  }
  const minutes = Math.floor(total / 60);
  if (minutes < 60) {
    return `${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} h ${minutes % 60} min`;
  }
  return `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

// A UTC time in seconds, in the time zone of the browser.
export function time(seconds) {
  if (seconds === null || seconds === undefined) {
    return UNKNOWN;
  }
  return new Date(seconds * 1000).toLocaleString([], {
    dateStyle: "medium", timeStyle: "short",
  });
}

// A word of the registry: "vehicle_charge" is "vehicle charge".
export function words(name) {
  return name ? String(name).replaceAll("_", " ") : UNKNOWN;
}

// element("p", { className: "muted" }, "text", child). A null child is left out.
export function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

// A two-column table from [name, text] pairs.
export function table(pairs) {
  return element("table", {}, element("tbody", {}, ...pairs.map(([name, text]) =>
    element("tr", {}, element("th", { scope: "row" }, name), element("td", {}, text)))));
}
