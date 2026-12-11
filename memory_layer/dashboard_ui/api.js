// Reading the dashboard's JSON (GET /ui/api/<name>) and, in post(), the two writes that decide a proposal and undo a change; a short cache so Back is instant, and the time
// each answer was fetched so the page can say how old what it shows is.

const TTL = 120000; // an answer older than two minutes is read again when its view opens
const cache = new Map(); // url -> {at: ms, data}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

function url(name, params) {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value !== undefined && value !== null && value !== '') q.set(key, value);
  }
  const text = q.toString();
  return `/ui/api/${name}${text ? '?' + text : ''}`;
}

/**
 * One view of the data: {data, at} where `at` is when it was fetched (ms).
 * A 401 means the cookie is gone: go to the sign-in page.
 */
export async function get(name, params, { fresh = false } = {}) {
  const key = url(name, params);
  const hit = cache.get(key);
  if (hit && !fresh && Date.now() - hit.at < TTL) return hit;
  let res;
  try {
    res = await fetch(key, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
  } catch {
    throw new ApiError('The memory service did not answer. Is it running?', 0);
  }
  if (res.status === 401) {
    location.assign('/ui/login');
    throw new ApiError('Signed out.', 401);
  }
  let body = null;
  try { body = await res.json(); } catch { /* not JSON: say so below */ }
  if (!res.ok) {
    throw new ApiError((body && body.error) || `The service answered ${res.status}.`, res.status);
  }
  if (body === null) throw new ApiError('The service sent something that is not JSON.', res.status);
  const entry = { at: Date.now(), data: body };
  cache.set(key, entry);
  if (cache.size > 80) cache.delete(cache.keys().next().value);
  return entry;
}

/** Cached answer if there is one, however old (for drawing at once while a fresh one is read). */
export function peek(name, params) {
  return cache.get(url(name, params)) || null;
}

export function forget() {
  cache.clear();
}

export async function signOut() {
  try { await fetch('/ui/logout', { method: 'POST', credentials: 'same-origin' }); } catch { /* go anyway */ }
  cache.clear();
  location.assign('/ui/login');
}

let csrf = null;

async function csrfValue() {
  if (!csrf) {
    const res = await fetch('/ui/api/session', { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    if (res.status === 401) { location.assign('/ui/login'); throw new ApiError('Signed out.', 401); }
    csrf = (await res.json()).csrf;
  }
  return csrf;
}

/**
 * A write: POST /ui/api/<name> with a JSON body. Sends the CSRF value the service gave this signed-in page.
 * Answers {ok, message}; an ApiError (409 when memory refuses: already decided, no longer applies) carries the reason.
 * What was cached is forgotten: it is out of date now.
 */
export async function post(name, body) {
  let res;
  for (let tries = 0; tries < 2; tries++) {
    try {
      res = await fetch(`/ui/api/${name}`, {
        method: 'POST', credentials: 'same-origin', body: JSON.stringify(body),
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRF': await csrfValue() },
      });
    } catch {
      throw new ApiError('The memory service did not answer. Is it running?', 0);
    }
    if (res.status === 403 && tries === 0) { csrf = null; continue; } // the service restarted: fetch the value again once
    break;
  }
  if (res.status === 401) { location.assign('/ui/login'); throw new ApiError('Signed out.', 401); }
  let out = null;
  try { out = await res.json(); } catch { /* handled below */ }
  if (!res.ok || !out) throw new ApiError((out && out.error) || `The service answered ${res.status}.`, res.status);
  cache.clear();
  window.dispatchEvent(new Event('ml-written')); // the nav's counts are out of date now
  return out;
}
