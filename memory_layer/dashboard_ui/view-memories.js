// Browse and search memories. The filters are the URL: #/memories?kind=fact&state=cold&q=...&page=2

import { get } from './api.js';
import { h, fill, clear, num, modelName, whoName, project, debounce } from './util.js';
import { memoryHead, memoryRow, skeleton, empty, failure, select, pager, pageHead } from './ui.js';

const LIMIT = 50;
const KEYS = ['q', 'kind', 'state', 'status', 'who', 'model', 'project', 'strength', 'sort'];
const DEFAULTS = { state: 'live', sort: 'recent' };
const SAVED = 'ml.memories';
// Strength bands, as "from-to" in the address (the API takes min_strength and max_strength).
const BANDS = [['', 'Any strength'], ['0.8-1', 'Strong, 0.8 to 1'], ['0.6-0.8', 'Firm, 0.6 to 0.8'], ['0.4-0.6', 'Middling, 0.4 to 0.6'], ['0.2-0.4', 'Fading, 0.2 to 0.4'], ['0-0.2', 'Faint, under 0.2']];
const STATE_WORD = { live: 'live', cold: 'cold', superseded: 'replaced', all: '' };
const SORT_WORD = { recent: 'newest first', oldest: 'oldest first', strength: 'strongest first', used: 'most used first', cold_soon: 'soonest to go cold first' };

let frame = null;

function read(query) {
  const f = {};
  for (const key of KEYS) f[key] = query.get(key) || DEFAULTS[key] || '';
  f.page = Math.max(1, parseInt(query.get('page') || '1', 10) || 1);
  return f;
}

function hashFor(f, page = 1) {
  const q = new URLSearchParams();
  for (const key of KEYS) if (f[key] && f[key] !== DEFAULTS[key]) q.set(key, f[key]);
  if (page > 1) q.set('page', String(page));
  // An explicit state keeps "no filters" apart from "come back to what I had".
  if (![...q.keys()].length) q.set('state', 'live');
  return `#/memories?${q}`;
}

/** The facet's name for a project slug, or the slug itself when the facets don't know it (a typed address). */
function projectInfoFor(slug) {
  const known = frame && frame.facets && frame.facets.project.find((p) => p.slug === slug);
  return known || { slug, name: slug, hint: '', scratch: false };
}

function band(value) {
  const m = /^(\d(?:\.\d+)?)-(\d(?:\.\d+)?)$/.exec(value || '');
  return m ? { min_strength: m[1], max_strength: m[2] } : {};
}

function projectOptions(infos) {
  const named = [];
  const scratch = [];
  for (const info of infos) {
    const slug = info.slug;
    const p = project(info);
    (p.scratch ? scratch : named).push([slug, p.scratch ? `${p.name}${p.hint ? ' ' + p.hint : ''}` : `${p.name}${p.hint ? ' (' + p.hint + ')' : ''}`]);
  }
  named.sort((a, b) => a[1].localeCompare(b[1]));
  const out = [['', 'Any project'], ...named];
  if (scratch.length) out.push({ group: 'Scratch sessions', options: scratch });
  return out;
}

function describe(f, total) {
  const kind = f.kind === 'fact' ? (total === 1 ? 'fact' : 'facts') : f.kind === 'moment' ? (total === 1 ? 'moment' : 'moments') : (total === 1 ? 'memory' : 'memories');
  const bits = [`${num(total)} ${STATE_WORD[f.state] ? STATE_WORD[f.state] + ' ' : ''}${kind}`];
  if (f.status) bits.push(`with status ${f.status.replaceAll('_', ' ')}`);
  if (f.who) bits.push(`said by ${whoName(f.who)}`);
  if (f.model) bits.push(`written by ${modelName(f.model)}`);
  if (f.project) bits.push(`from ${project(projectInfoFor(f.project)).name}`);
  if (f.strength) bits.push(`with strength ${f.strength.replace('-', ' to ')}`);
  if (f.q) bits.push(`matching “${f.q}”`);
  return `${bits.join(' ')}, ${SORT_WORD[f.sort] || f.sort}.`;
}

export const memories = {
  async open(ctx) {
    if (![...ctx.query.keys()].length) {
      const saved = sessionStorage.getItem(SAVED);
      if (saved) { ctx.go(`#/memories?${saved}`, { replace: true }); return; }
    }
    ctx.title('Memories');
    const lead = h('p', { class: 'lead', role: 'status', text: ' ' });
    const filters = h('form', { class: 'filters', role: 'search', 'aria-label': 'Filter memories', onsubmit: (e) => e.preventDefault() });
    const region = h('div', { class: 'list' });
    const foot = h('div', { class: 'list-foot' });
    frame = { lead, filters, region, foot, facets: null };
    ctx.main.append(pageHead('Memories', lead), filters, region, foot);
    await this.update(ctx);
  },

  async update(ctx) {
    if (!frame) return this.open(ctx);
    const f = read(ctx.query);
    drawFilters(ctx, f);
    const { region, foot, lead } = frame;
    if (region.childElementCount) region.classList.add('is-stale');
    else region.append(skeleton(8, 'rows'));
    let res;
    let cold = ctx.cold;
    try {
      [res] = await Promise.all([
        get('memories', { kind: f.kind, status: f.status, who: f.who, model: f.model, project: f.project, state: f.state, q: f.q, sort: f.sort, ...band(f.strength), limit: LIMIT, offset: (f.page - 1) * LIMIT }, { fresh: ctx.fresh }),
        frame.facets ? null : get('facets').then((r) => { frame.facets = r.data; }, () => { frame.facets = { status: [], who: [], model: [], project: [] }; }),
      ]);
    } catch (err) {
      if (!ctx.alive()) return;
      region.classList.remove('is-stale');
      clear(region).append(failure(err, ctx.retry));
      // A filter the API refuses (a hand-typed address) must not trap the reader: offer the way out, and forget it.
      if (err.status === 400) region.append(h('p', { class: 'state-actions' }, h('a', { class: 'btn btn--quiet', href: hashFor({ ...DEFAULTS }), text: 'Clear the filters' })));
      sessionStorage.removeItem(SAVED);
      clear(foot);
      lead.textContent = ' ';
      return;
    }
    if (!ctx.alive()) return;
    ctx.stamp(res.at);
    // Only filters that worked are remembered for the next visit.
    sessionStorage.setItem(SAVED, hashFor(f, f.page).slice('#/memories?'.length));
    cold = ctx.cold;
    drawFilters(ctx, f); // the facets may have just arrived
    const { total, items, offset } = res.data;
    region.classList.remove('is-stale');
    lead.textContent = describe(f, total);
    clear(region);
    clear(foot);
    if (!items.length) {
      const filtered = KEYS.some((key) => f[key] && f[key] !== DEFAULTS[key]);
      const wider = f.state !== 'all' ? h('a', { class: 'btn', href: hashFor({ ...f, state: 'all' }), text: 'Look in every state' }) : null;
      region.append(total > 0
        ? empty('No such page', `There are only ${num(total)} results.`, h('a', { class: 'btn', href: hashFor(f, 1), text: 'Go to the first page' }))
        : empty('Nothing matches', filtered
          ? `No ${STATE_WORD[f.state] || ''} memory fits these filters.${f.state === 'live' ? ' Cold and replaced memories are kept, but not in this view.' : ''}`
          : 'Memory is empty: nothing has been kept yet.',
        filtered ? h('p', { class: 'state-actions' }, wider, h('a', { class: 'btn btn--quiet', href: hashFor({ ...DEFAULTS }), text: 'Clear the filters' })) : null));
      return;
    }
    region.append(memoryHead(), ...items.map((m) => memoryRow(m, cold)));
    // Another page of the same list starts at its top (draw() puts the scroll back itself after Back).
    if (frame.page && frame.page !== f.page) window.scrollTo(0, 0);
    frame.page = f.page;
    const nav = pager(total, offset, LIMIT, (target) => hashFor(f, Math.floor(target / LIMIT) + 1));
    if (nav) foot.append(nav);
  },

  close() {
    frame = null;
  },
};

function drawFilters(ctx, f) {
  const { filters } = frame;
  const facets = frame.facets || { status: [], who: [], model: [], project: [] };
  const set = (key) => (value) => ctx.go(hashFor({ ...f, [key]: value }));
  // The search field stays put across redraws: it may be mid-word, and moving it would drop the caret.
  let search = filters.querySelector('input[type="search"]');
  let rest = filters.querySelector('.filters-rest');
  if (!search) {
    const typed = debounce(() => {
      const now = read(ctx.currentQuery());
      const value = search.value.trim();
      if (value !== now.q) ctx.go(hashFor({ ...now, q: value }), { replace: true });
    }, 280);
    search = h('input', {
      type: 'search', class: 'input', name: 'q', placeholder: 'A word, a title or an id', autocomplete: 'off', spellcheck: 'false',
      'aria-label': 'Search memories', 'data-search': true, oninput: typed,
      onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); typed(); } },
    });
    rest = h('span', { class: 'filters-rest' });
    filters.append(h('span', { class: 'field field--search' }, search), rest);
  }
  if (document.activeElement !== search) search.value = f.q;
  const withCurrent = (values, current) => (current && !values.includes(current) ? [...values, current] : values);
  const withCurrentProject = (infos, current) => (current && !infos.some((p) => p.slug === current) ? [...infos, projectInfoFor(current)] : infos);
  const active = KEYS.filter((key) => f[key] && f[key] !== DEFAULTS[key]).length;
  const had = document.activeElement && rest.contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : null;
  fill(rest, 
    select('Kind', f.kind, [['', 'Every kind'], ['fact', 'Facts'], ['moment', 'Moments']], set('kind')),
    select('State', f.state, [['live', 'Live'], ['cold', 'Cold'], ['superseded', 'Replaced'], ['all', 'Every state']], set('state')),
    select('Status', f.status, [['', 'Any status'], ...withCurrent(facets.status, f.status).map((v) => [v, v.replaceAll('_', ' ')])], set('status')),
    select('Said by', f.who, [['', 'Said by anyone'], ...withCurrent(facets.who, f.who).map((v) => [v, whoName(v)])], set('who')),
    select('Written by', f.model, [['', 'Any writer'], ...withCurrent(facets.model, f.model).map((v) => [v, modelName(v)])], set('model')),
    select('Project', f.project, projectOptions(withCurrentProject(facets.project, f.project)), set('project')),
    select('Strength', f.strength, f.strength && !BANDS.some(([b]) => b === f.strength) ? [...BANDS, [f.strength, f.strength]] : BANDS, set('strength')),
    select('Order', f.sort, [['recent', 'Newest first'], ['oldest', 'Oldest first'], ['strength', 'Strongest first'], ['used', 'Most used first'], ['cold_soon', 'Soonest to go cold']], set('sort')),
    active ? h('a', { class: 'btn btn--quiet filters-clear', href: hashFor({ ...DEFAULTS }), text: 'Clear' }) : null);
  if (had) { const again = rest.querySelector(`select[aria-label="${had}"]`); if (again) again.focus(); }
  // "Live" and "Newest first" are the resting values, not filters in use.
  filters.querySelectorAll('.field').forEach((el) => {
    const sel = el.querySelector('select');
    if (sel && ((sel.getAttribute('aria-label') === 'State' && f.state === 'live') || (sel.getAttribute('aria-label') === 'Order' && f.sort === 'recent'))) el.classList.remove('is-set');
  });
}
