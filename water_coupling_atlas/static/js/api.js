// Talking to the server. Every error comes back as a readable sentence.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

// FastAPI says what went wrong in `detail`: a sentence, or (for invalid input) a list.
function readable(detail) {
  if (!detail) return null;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        const msg = String(d.msg || "").replace(/^Value error, /, "");
        const where = (d.loc || []).filter((x) => x !== "body").join(" › ");
        return where && !msg.includes(where) ? `${where}: ${msg}` : msg;
      })
      .join(" ");
  }
  return JSON.stringify(detail);
}

export async function api(path, { method = "GET", body, signal } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      signal,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("The app's server isn't answering. Is it still running?", 0);
  }
  if (!response.ok) {
    let message = `The server answered ${response.status}.`;
    try {
      message = readable((await response.json()).detail) || message;
    } catch {
      /* not JSON */
    }
    throw new ApiError(message, response.status);
  }
  return response.status === 204 ? null : response.json();
}

// Rows from a column-by-column table: {a: [1, 2], b: [3, 4]} -> [{a: 1, b: 3}, ...].
export function rows(columns, keys = Object.keys(columns)) {
  const n = keys.length ? (columns[keys[0]] || []).length : 0;
  const out = new Array(n);
  for (let i = 0; i < n; i++) {
    const row = {};
    for (const k of keys) row[k] = columns[k]?.[i];
    out[i] = row;
  }
  return out;
}
