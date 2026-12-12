// Small helpers: building DOM without ever parsing a string as HTML, and saying dates, numbers and names plainly.
// Everything the API returns is untrusted text: it only ever reaches the page through textContent.

const SVG_NS = 'http://www.w3.org/2000/svg';

function setProps(el, props, svg) {
  if (!props) return;
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === 'text') el.textContent = String(value);
    else if (key === 'class') { if (svg) el.setAttribute('class', value); else el.className = value; }
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key === 'vars') { for (const [n, v] of Object.entries(value)) el.style.setProperty(n, String(v)); }
    else el.setAttribute(key, value === true ? '' : String(value));
  }
}

function append(el, kids) {
  for (const kid of kids) {
    if (kid == null || kid === false || kid === '') continue;
    if (Array.isArray(kid)) append(el, kid);
    else el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

/** An HTML element: h('a', {class: 'row', href: '#/x'}, 'text', child). */
export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  setProps(el, props, false);
  return append(el, kids);
}

/** An SVG element. */
export function s(tag, props, ...kids) {
  const el = document.createElementNS(SVG_NS, tag);
  setProps(el, props, true);
  return append(el, kids);
}

/** Replace an element's children; null, false and '' are skipped (replaceChildren would print "null"). */
export function fill(el, ...kids) {
  el.replaceChildren();
  return append(el, kids);
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

// ---------- dates (the API's are local time without a zone) ----------

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const NBSP = ' ';

export function parseDate(text) {
  if (!text) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?/.exec(String(text));
  if (!m) return null;
  return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0));
}

const pad = (n) => String(n).padStart(2, '0');

/** "9 Dec", with the year when it is not this one. */
export function day(text, { weekday = false } = {}) {
  const d = text instanceof Date ? text : parseDate(text);
  if (!d) return '';
  const year = d.getFullYear() === new Date().getFullYear() ? '' : `${NBSP}${d.getFullYear()}`;
  return `${weekday ? DAYS[d.getDay()] + ' ' : ''}${d.getDate()}${NBSP}${MONTHS[d.getMonth()]}${year}`;
}

export function clock(text) {
  const d = text instanceof Date ? text : parseDate(text);
  return d ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : '';
}

/** "9 Dec, 07:34" */
export function dayTime(text) {
  const d = parseDate(text);
  return d ? `${day(d)}, ${clock(d)}` : '';
}

export function daysBetween(from, to = new Date()) {
  const a = from instanceof Date ? from : parseDate(from);
  const b = to instanceof Date ? to : parseDate(to);
  if (!a || !b) return null;
  return (b - a) / 86400000;
}

/** "4 days ago", "3 hours ago", "just now". */
export function ago(text, now = new Date()) {
  const days = daysBetween(text, now);
  if (days == null) return '';
  if (days < 0) return `in ${span(-days)}`;
  if (days * 1440 < 2) return 'just now';
  return `${span(days)} ago`;
}

/** A length of time given in days, in the unit a person would use: "40 minutes", "9 days", "7 months". */
export function span(days) {
  if (days == null || Number.isNaN(days)) return '';
  const minutes = days * 1440;
  if (minutes < 60) return unit(Math.max(1, Math.round(minutes)), 'minute');
  if (days < 1) return unit(Math.round(days * 24), 'hour');
  if (days < 60) return unit(Math.round(days), 'day');
  if (days < 720) return unit(Math.round(days / 30.44), 'month');
  return unit(Math.round(days / 365.25 * 10) / 10, 'year');
}

export function unit(n, word) {
  return `${num(n)}${NBSP}${word}${n === 1 ? '' : 's'}`;
}

export function addDays(days, from = new Date()) {
  return new Date(from.getTime() + days * 86400000);
}

// ---------- numbers ----------

const NUM = new Intl.NumberFormat('en-US');

export function num(n) {
  return n == null ? '' : NUM.format(n);
}

/** 95,319 -> "95k"; under ten thousand in full. */
export function compact(n) {
  if (n == null) return '';
  if (Math.abs(n) < 10000) return num(n);
  if (Math.abs(n) < 1e6) return `${Math.round(n / 1000)}k`;
  return `${(n / 1e6).toFixed(1)}M`;
}

export function strength(v) {
  return v == null ? '' : v.toFixed(2);
}

export function bytes(n) {
  if (n == null) return '';
  if (n < 1000) return `${n}${NBSP}chars`;
  return `${(n / 1000).toFixed(n < 10000 ? 1 : 0)}k${NBSP}chars`;
}

// ---------- names ----------

/** "claude-opus-5-5" -> "Opus 5.5". The id stays findable: callers put it in a title or beside the name. */
export function modelName(id) {
  if (!id) return 'not recorded';
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d+))?(?:-(\d{6,}))?$/.exec(id);
  if (!m) return id;
  return `${m[1].charAt(0).toUpperCase()}${m[1].slice(1)}${NBSP}${m[2]}${m[3] ? '.' + m[3] : ''}`;
}

const MODEL_FROM = {
  transcript: 'read from the session’s transcript',
  thinker: 'the night run’s own call',
  stated: 'stated by the session that saved it',
};

export function modelFrom(value) {
  return value ? (MODEL_FROM[value] || value) : 'not recorded';
}

const ORIGIN = {
  wrap_up: 'a session’s wrap-up', remember: 'saved with remember', ingest: 'the night’s ingest of a session',
  rewrite: 'a summary rewritten from its transcript', review: 'a review proposal', migrated: 'carried over from the first store',
  sorting: 'the sorting pass', keep_pass: 'saved from a stretch', edited: 'edited by hand', import: 'imported',
};

export function originName(value) {
  return value ? (ORIGIN[value] || value.replaceAll('_', ' ')) : 'not recorded';
}

export function whoName(who) {
  return { user: 'You', claude: 'Claude', both: 'You and Claude' }[who] || (who ? who : 'not recorded');
}

/**
 * A session folder slug ("-home-alex-Work-my-project", "C--dev-memory-layer") as a short name.
 * Returns {name, hint}: hint tells two machines' copies of one project apart ("C:"), or marks a scratch session.
 */
/** A project as the page names it, from the {name, hint, scratch, date} the API sends with each memory and facet. */
export function project(info) {
  if (!info) return { name: '', hint: '', scratch: false };
  return { name: info.scratch ? `scratch ${day(info.date)}` : info.name, hint: info.hint || '', scratch: !!info.scratch };
}

export function capital(text) {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : '';
}

export function plural(n, one, many = one + 's') {
  return `${num(n)}${NBSP}${n === 1 ? one : many}`;
}

/** Join names the way a sentence does: "a", "a and b", "a, b and c". */
export function list(items) {
  if (items.length <= 1) return items.join('');
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

export function debounce(fn, ms) {
  let timer = 0;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}
