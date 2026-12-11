// The shell: the address is the state (#/memories?kind=fact, #/memory/<id>, #/notes/<path>), one view at a
// time is drawn into <main>, and the keyboard reaches everything. Nothing here writes memory; the only POST
// is signing out.

import { get, forget, signOut } from './api.js';
import { h, fill, clock, ago } from './util.js';
import { failure } from './ui.js';
import { hideTip } from './charts.js';
import { nightTrouble, changes } from './view-changes.js';
import { overview } from './view-overview.js';
import { memories } from './view-memories.js';
import { memory } from './view-memory.js';
import { review } from './view-review.js';
import { threads } from './view-threads.js';
import { notes, note } from './view-notes.js';

const main = document.getElementById('main');
const fetchedEl = document.getElementById('fetched');
const nav = document.getElementById('nav');
const menuBtn = document.getElementById('menu-btn');

const state = {
  token: 0,          // each draw gets a number; an answer for an older draw is dropped
  page: '',          // the view on screen ("memories", "note", ...)
  view: null,
  ctx: null,
  cold: 0.2,         // replaced by the API's cold_below as soon as the overview answers
  fetched: 0,
  trail: [],         // hashes visited, for Back and for putting the scroll back
  scroll: new Map(), // hash -> {y, row}
};

function parse(hash) {
  const raw = (hash || '').replace(/^#\/?/, '');
  const cut = raw.indexOf('?');
  const path = cut < 0 ? raw : raw.slice(0, cut);
  const parts = path.split('/').filter(Boolean).map((p) => { try { return decodeURIComponent(p); } catch { return p; } });
  return { parts, query: new URLSearchParams(cut < 0 ? '' : raw.slice(cut + 1)) };
}

function pick(parts) {
  switch (parts[0] || '') {
    case '': return ['overview', overview, 'overview'];
    case 'memories': return ['memories', memories, 'memories'];
    case 'memory': return ['memory', memory, 'memories'];
    case 'changes': return ['changes', changes, 'changes'];
    case 'review': return ['review', review, 'review'];
    case 'threads': return ['threads', threads, 'threads'];
    case 'notes': return parts.length > 1 ? ['note', note, 'notes'] : ['notes', notes, 'notes'];
    default: return ['missing', missing, ''];
  }
}

function missing(ctx) {
  ctx.title('Not found');
  ctx.main.append(h('div', { class: 'state' },
    h('h1', { tabindex: '-1', text: 'There is no such page' }),
    h('p', { text: 'The address does not name a view of memory.' }),
    h('a', { class: 'btn', href: '#/', text: 'Go to the overview' })));
}

function stamp(at) {
  state.fetched = at;
  showFetched();
}

function showFetched() {
  if (!state.fetched) { fetchedEl.textContent = ''; return; }
  const age = Date.now() - state.fetched;
  const when = new Date(state.fetched);
  fill(fetchedEl, 
    h('span', { class: 'fetched-word', text: age < 90000 ? 'Read at ' : 'Read ' }),
    age < 90000 ? clock(when) : ago(when));
  fetchedEl.title = `What you see was read from memory at ${clock(when)}:${String(when.getSeconds()).padStart(2, '0')}. It does not update by itself.`;
  fetchedEl.classList.toggle('is-old', age > 600000);
}

async function draw({ fresh = false, restore = null } = {}) {
  const hash = location.hash || '#/';
  const { parts, query } = parse(hash);
  const [page, view, navKey] = pick(parts);
  const token = ++state.token;
  hideTip();
  closeMenu();
  for (const a of nav.querySelectorAll('a[data-nav]')) {
    if (a.dataset.nav === navKey) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
  const ctx = {
    main, parts, query, fresh, page,
    get cold() { return state.cold; },
    alive: () => token === state.token,
    stamp,
    title: (text) => { document.title = text ? `${text}, memory-layer` : 'memory-layer'; },
    go,
    back,
    retry: () => draw({ fresh: true }),
    currentQuery: () => parse(location.hash).query,
    cameFrom: (name) => state.trail.length > 1 && pick(parse(state.trail[state.trail.length - 2]).parts)[0] === name,
    escape: null,
  };
  const same = state.page === page && state.view && typeof state.view.update === 'function';
  state.ctx = ctx;
  try {
    if (same) {
      await state.view.update(ctx);
    } else {
      if (state.view && typeof state.view.close === 'function') state.view.close();
      state.page = page;
      state.view = view;
      main.replaceChildren();
      main.className = `container main main--${page}`;
      if (!restore) window.scrollTo(0, 0);
      const done = typeof view === 'function' ? view(ctx) : view.open(ctx);
      if (!restore) focusHeading();
      await done;
    }
  } catch (err) {
    if (token === state.token) fill(main, failure(err, () => draw({ fresh: true })));
  }
  if (token !== state.token) return;
  if (restore) {
    window.scrollTo(0, restore.y || 0);
    const row = restore.row ? [...main.querySelectorAll('a[data-row]')].find((a) => a.getAttribute('href') === restore.row) : null;
    if (row) row.focus({ preventScroll: true });
    else focusHeading();
  } else if (!same && !main.contains(document.activeElement)) {
    focusHeading();
  }
}

function focusHeading() {
  const h1 = main.querySelector('h1');
  if (h1 && !main.contains(document.activeElement)) h1.focus({ preventScroll: true });
}

/** Go to another address. `replace` keeps Back pointing where it did (typing in a search box). */
function go(hash, { replace = false } = {}) {
  if (hash === location.hash) { draw(); return; }
  if (replace) {
    history.replaceState(null, '', hash);
    if (state.trail.length) state.trail[state.trail.length - 1] = hash;
    draw();
  } else {
    location.hash = hash;
  }
}

/** Back to where the reader came from, or to `fallback` when this page was the first one opened. */
function back(fallback) {
  if (state.trail.length > 1) history.back();
  else go(fallback);
}

window.addEventListener('hashchange', (event) => {
  const old = new URL(event.oldURL).hash || '#/';
  const now = location.hash || '#/';
  const active = document.activeElement && document.activeElement.matches && document.activeElement.matches('a[data-row]') ? document.activeElement.getAttribute('href') : null;
  state.scroll.set(old, { y: window.scrollY, row: active || (state.scroll.get(old) || {}).row || null });
  let restore = null;
  if (state.trail.length > 1 && state.trail[state.trail.length - 2] === now) {
    state.trail.pop();
    restore = state.scroll.get(now) || null;
  } else {
    state.trail.push(now);
  }
  draw({ restore });
});

// ---------- the bar ----------

function closeMenu() {
  nav.classList.remove('is-open');
  menuBtn.setAttribute('aria-expanded', 'false');
}

menuBtn.addEventListener('click', () => {
  const open = !nav.classList.contains('is-open');
  nav.classList.toggle('is-open', open);
  menuBtn.setAttribute('aria-expanded', String(open));
});

async function refresh() {
  const button = document.getElementById('refresh');
  button.setAttribute('aria-busy', 'true');
  forget();
  try {
    await Promise.all([draw({ fresh: true }), flags()]);
  } finally {
    button.removeAttribute('aria-busy');
  }
}

document.getElementById('refresh').addEventListener('click', refresh);
for (const button of document.querySelectorAll('[data-signout]')) {
  button.addEventListener('click', () => {
    button.disabled = true;
    signOut();
  });
}

/** What the nav says without being opened: how many proposals wait, and whether last night had trouble. */
async function flags() {
  try {
    const { data } = await get('overview');
    state.cold = data.cold_below;
    const waiting = data.counts.reviews_open || 0;
    const reviewFlag = document.getElementById('flag-review');
    reviewFlag.hidden = !waiting;
    reviewFlag.textContent = waiting ? String(waiting) : '';
    reviewFlag.title = waiting ? `${waiting} open, decided next night` : '';
    const trouble = nightTrouble(data.night && data.night.record);
    const changesFlag = document.getElementById('flag-changes');
    changesFlag.hidden = !trouble.length;
    changesFlag.textContent = trouble.length ? '!' : '';
    changesFlag.title = trouble.length ? `Last night: ${trouble.join(', ')}` : '';
    if (trouble.length) changesFlag.setAttribute('aria-label', 'last night had trouble');
  } catch { /* the views say what is wrong */ }
}

window.addEventListener('ml-written', flags);

// ---------- the keyboard ----------

function rows() {
  return [...main.querySelectorAll('a[data-row]')].filter((el) => el.offsetParent !== null);
}

function move(step) {
  const list = rows();
  if (!list.length) return false;
  const at = list.indexOf(document.activeElement);
  let next;
  if (at < 0) {
    // Start from the first row in view, not from the top of a long list.
    const first = list.findIndex((el) => el.getBoundingClientRect().bottom > 72);
    next = step > 0 ? Math.max(0, first) : Math.max(0, first - 1);
  } else {
    next = Math.max(0, Math.min(list.length - 1, at + step));
  }
  list[next].focus();
  list[next].scrollIntoView({ block: 'nearest' });
  return true;
}

document.addEventListener('keydown', (event) => {
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
  const el = event.target;
  const typing = el instanceof HTMLElement && (el.matches('input, textarea, select') || el.isContentEditable);
  if (event.key === 'Escape') {
    hideTip();
    if (nav.classList.contains('is-open')) { closeMenu(); menuBtn.focus(); return; }
    // preventDefault keeps a search field's words: the browser would clear them, and the filter would still stand.
    if (typing) { event.preventDefault(); el.blur(); return; }
    if (el instanceof HTMLElement && el.closest('details[open]') && el.tagName === 'SUMMARY') return;
    if (state.ctx && state.ctx.escape) { event.preventDefault(); state.ctx.escape(); }
    return;
  }
  if (typing) return;
  if (event.key === '/') {
    const search = main.querySelector('[data-search]');
    event.preventDefault();
    if (search) { search.focus(); search.select(); } else { sessionStorage.setItem('ml.focus-search', '1'); go('#/memories'); }
    return;
  }
  if (event.key === 'j' || (event.key === 'ArrowDown' && el.matches && el.matches('a[data-row]'))) {
    if (move(1)) event.preventDefault();
  } else if (event.key === 'k' || (event.key === 'ArrowUp' && el.matches && el.matches('a[data-row]'))) {
    if (move(-1)) event.preventDefault();
  } else if (event.key === 'r') {
    event.preventDefault();
    refresh();
  }
});

// "/" pressed on a page without a search box lands in Memories with the box focused.
new MutationObserver(() => {
  if (!sessionStorage.getItem('ml.focus-search')) return;
  const search = main.querySelector('[data-search]');
  if (search) { sessionStorage.removeItem('ml.focus-search'); search.focus(); }
}).observe(main, { childList: true, subtree: true });

// ---------- start ----------

if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
if (!location.hash) history.replaceState(null, '', '#/');
state.trail.push(location.hash);
setInterval(showFetched, 30000);
flags().then(() => {
  // The first draw used the default cold line; if the API's differs, draw again with the true one.
  if (state.cold !== 0.2) draw();
});
draw();
