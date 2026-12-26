// A time chart on a canvas. This module uses no other file.

const HEIGHT = 180; // CSS pixels
const GAP_BUCKETS = 2; // points further apart than this are not joined
const LABEL_ROOM = 64; // the least distance of two time labels
const HOUR_S = 3600;
const TIME_STEPS_H = [2, 4, 6, 12, 24, 48, 120, 240]; // whole days from 24
const DASHES = [[], [6, 3], [2, 3]]; // to tell several series apart

// `t` is a list of bucket start times in UTC seconds, at equal distances. `series` is a
// list. Each item has the list `last`, or `avg` with optional `min` and `max`, which are
// drawn as a band. The values are integers scaled by `decimals`, or null.
export function draw(canvas, { t, series, unit, decimals }) {
  const width = canvas.clientWidth;
  if (!width) {
    return; // not on the page
  }
  const ratio = window.devicePixelRatio || 1;
  // The page sets the width only, so the height follows from these two numbers.
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(HEIGHT * ratio);
  const pen = canvas.getContext("2d");
  pen.scale(canvas.width / width, ratio);
  const style = getComputedStyle(canvas);
  const color = (name) => style.getPropertyValue(name).trim() || style.color;
  pen.font = `12px ${style.fontFamily}`;
  pen.lineWidth = 1;

  const bucketS = t.length > 1 ? t[1] - t[0] : 60;
  const lines = series.map((item) => segments(t, item, bucketS));
  const points = lines.flat(2);
  if (points.length === 0) {
    pen.fillStyle = color("--muted");
    pen.textAlign = "center";
    pen.fillText("No data", width / 2, HEIGHT / 2);
    return;
  }

  const axis = valueAxis(points, decimals);
  const labels = axis.ticks.map((tick) => (tick / 10 ** decimals).toFixed(axis.places));
  const left = Math.max(...labels.map((text) => pen.measureText(text).width)) + 8;
  const area = { left, right: width - 6, top: 22, bottom: HEIGHT - 20 };
  const startS = t[0];
  const spanS = t[t.length - 1] + bucketS - startS;
  const x = (timeS) => area.left + ((timeS - startS) / spanS) * (area.right - area.left);
  const y = (number) => area.bottom
    - ((number - axis.low) / (axis.high - axis.low)) * (area.bottom - area.top);

  // The grid and its labels.
  pen.strokeStyle = color("--line");
  pen.fillStyle = color("--muted");
  pen.beginPath();
  pen.textBaseline = "middle";
  pen.textAlign = "right";
  axis.ticks.forEach((tick, n) => {
    pen.moveTo(area.left, y(tick));
    pen.lineTo(area.right, y(tick));
    pen.fillText(labels[n], area.left - 5, y(tick));
  });
  pen.textBaseline = "alphabetic";
  pen.textAlign = "center";
  for (const { timeS, text } of timeTicks(startS, spanS, area.right - area.left)) {
    const at = x(timeS);
    pen.moveTo(at, area.top);
    pen.lineTo(at, area.bottom);
    const half = pen.measureText(text).width / 2;
    if (at - half >= 0 && at + half <= width) {
      pen.fillText(text, at, HEIGHT - 5);
    }
  }
  pen.stroke();
  pen.textAlign = "left";
  pen.fillText(unit ?? "", 0, 11);

  // The data.
  pen.strokeStyle = color("--accent");
  pen.fillStyle = color("--accent");
  pen.lineJoin = "round";
  lines.forEach((parts, n) => {
    for (const part of parts) {
      band(pen, part, x, y);
      line(pen, part, x, y, DASHES[n % DASHES.length]);
    }
  });
}

// Lists of points that belong together. The time of a point is the middle of its bucket.
function segments(t, { avg, last, min, max }, bucketS) {
  const parts = [];
  let before = null;
  (avg ?? last ?? []).forEach((number, n) => {
    if (number === null) {
      return;
    }
    if (before === null || t[n] - before > GAP_BUCKETS * bucketS) {
      parts.push([]);
    }
    before = t[n];
    parts[parts.length - 1].push({
      timeS: t[n] + bucketS / 2,
      number,
      low: min?.[n] ?? number,
      high: max?.[n] ?? number,
    });
  });
  return parts;
}

function band(pen, part, x, y) {
  if (part.every((point) => point.low === point.high)) {
    return;
  }
  pen.globalAlpha = 0.25;
  if (part.length === 1) {
    const [point] = part;
    pen.fillRect(x(point.timeS) - 1.5, y(point.high), 3, y(point.low) - y(point.high));
  } else {
    pen.beginPath();
    for (const point of part) {
      pen.lineTo(x(point.timeS), y(point.high));
    }
    for (const point of [...part].reverse()) {
      pen.lineTo(x(point.timeS), y(point.low));
    }
    pen.fill();
  }
  pen.globalAlpha = 1;
}

function line(pen, part, x, y, dash) {
  pen.beginPath();
  if (part.length === 1) { // a line of one point would not be visible
    pen.arc(x(part[0].timeS), y(part[0].number), 2, 0, 2 * Math.PI);
    pen.fill();
    return;
  }
  for (const point of part) {
    pen.lineTo(x(point.timeS), y(point.number));
  }
  pen.lineWidth = 1.5;
  pen.setLineDash(dash);
  pen.stroke();
  pen.setLineDash([]);
}

// Round limits around all points, in scaled integers, and the places that labels need.
function valueAxis(points, decimals) {
  let low = Infinity;
  let high = -Infinity;
  for (const point of points) {
    low = Math.min(low, point.low);
    high = Math.max(high, point.high);
  }
  // At least a fifth of a unit, so that the noise of a steady value stays small.
  const step = roundUp(Math.max((high - low) / 4, 10 ** decimals / 5));
  low = Math.floor(low / step) * step;
  high = Math.ceil(high / step) * step;
  if (low === high) {
    if (low > 0) {
      low -= step;
    } else {
      high += step;
    }
  }
  const ticks = [];
  for (let tick = low; tick <= high; tick += step) {
    ticks.push(tick);
  }
  return { low, high, ticks, places: Math.max(0, decimals - (String(step).length - 1)) };
}

// The next of 1, 2, 5, 10, 20, 50 and so on.
function roundUp(number) {
  let power = 1;
  for (;;) {
    for (const factor of [1, 2, 5]) {
      if (factor * power >= number) {
        return factor * power;
      }
    }
    power *= 10;
  }
}

// Round times of the local clock, with as many labels as there is room for.
function timeTicks(startS, spanS, width) {
  const most = Math.max(1, width / LABEL_ROOM);
  // A label shows a time or a day, so a range of many days gets whole days only.
  const least = spanS > 48 * HOUR_S ? 24 : 0;
  const stepH = TIME_STEPS_H.find((hours) =>
    hours >= least && spanS / (hours * HOUR_S) <= most)
    ?? TIME_STEPS_H[TIME_STEPS_H.length - 1];
  const options = stepH < 24 ? { hour: "2-digit", minute: "2-digit" }
    : { month: "short", day: "numeric" };
  const first = new Date(startS * 1000);
  const ticks = [];
  for (let n = 0; ; n += 1) {
    // Calendar arithmetic, because a local day can have 23 or 25 hours.
    const date = new Date(first.getFullYear(), first.getMonth(),
      first.getDate() + (stepH < 24 ? 0 : (n * stepH) / 24), stepH < 24 ? n * stepH : 0);
    const timeS = date.getTime() / 1000;
    if (timeS > startS + spanS) {
      return ticks;
    }
    if (timeS >= startS) {
      ticks.push({ timeS, text: date.toLocaleString([], options) });
    }
  }
}
