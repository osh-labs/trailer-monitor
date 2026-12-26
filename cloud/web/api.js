// The fetch layer: requests to the JSON interface of this site.

const WAIT_MS = 15000;

export class ApiError extends Error {
  // `status` is 0 when no answer arrived. `data` is the JSON object of the answer.
  constructor(status, word, data = {}) {
    super(word);
    this.status = status;
    this.word = word;
    this.data = data;
  }
}

async function send(path, options) {
  let response;
  let data;
  try {
    response = await fetch(path, {
      ...options,
      redirect: "manual",
      signal: AbortSignal.timeout(WAIT_MS),
    });
    // Only the login page in front of the site redirects.
    if (response.type === "opaqueredirect") {
      throw new ApiError(401, "no_login");
    }
    data = await response.json();
  } catch (error) {
    if (error instanceof ApiError) {
      throw error;
    }
    throw new ApiError(response ? response.status : 0, "no_answer");
  }
  if (!response.ok) {
    throw new ApiError(response.status, data.error, data);
  }
  return data;
}

export function get(path) {
  return send(path, { method: "GET" });
}

export function post(path, body = {}) {
  return send(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-TM-Request": "1" },
    body: JSON.stringify(body),
  });
}

// Text for the user about a failed request.
export function describe(error) {
  if (!(error instanceof ApiError)) {
    return "This page has an internal error.";
  }
  if (error.status === 401) {
    return "The login has expired. Reload the page.";
  }
  if (error.status === 403) {
    return "This login is not allowed to do that.";
  }
  if (error.word === "no_answer") {
    return "The server cannot be reached.";
  }
  return `The server refused the request: ${error.word}.`;
}

// Run `task` now and every `everyMs` while the page is visible, never twice at once.
// Returns a function that stops it.
export function poll(task, everyMs) {
  let busy = false;
  async function run() {
    if (busy || document.hidden) {
      return;
    }
    busy = true;
    try {
      await task();
    } finally {
      busy = false;
    }
  }
  const timer = setInterval(run, everyMs);
  document.addEventListener("visibilitychange", run);
  run();
  return () => {
    clearInterval(timer);
    document.removeEventListener("visibilitychange", run);
  };
}
