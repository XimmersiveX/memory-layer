// What changed: the log of changes (undone ones marked), facts replaced by newer ones as "was, now",
// and what each night run did.

import { get, post } from './api.js';
import { actionBar } from './actions.js';
import { h, fill, num, day, dayTime, clock, parseDate, modelName, compact, plural, capital, list, unit } from './util.js';
import { chip, skeleton, empty, failure, tabs, select, pager, pageHead } from './ui.js';
import { diffPanel } from './view-memory.js';

const SAVED = 'ml.changes';
const TABS = [['log', 'Change log'], ['replaced', 'Replaced'], ['nights', 'Night runs']];
const ACTION_WORDS = {
  sorted: 'A stale fact was sorted: set aside in favour of a newer one',
  replaced: 'A fact was replaced with new wording',
  approved: 'A proposal was approved and applied',
  rejected: 'A proposal was turned down',
  setting: 'A setting was changed',
  open_edits: "A stretch with no wrap-up updated its project's Open list",
};

/** The steps of a night record that did not go well, as words. Empty when the night ran clean. */
export function nightTrouble(record) {
  if (!record) return [];
  const out = [];
  for (const [name, value] of Object.entries(record.steps || {})) {
    if (typeof value === 'string' && /^(failed|stop|error)/i.test(value)) out.push(`${name.replaceAll('_', ' ')} ${/^stop/i.test(value) ? 'stopped' : 'failed'}`);
  }
  if (record.stopped && !out.length) out.push('the run stopped early');
  if (record.judge && record.judge.stopped) out.push('the judge stopped');
  const check = record.still_true && record.still_true.check;
  if (check) out.push(`${plural(check, 'fact')} to check at the machine`);
  if (!record.finished && !record.stopped) out.push('no finish recorded');
  return out;
}

/** Text with memory ids made into links: "… → 24d040b2", "(id 87192f6e)". */
export function withIds(text) {
  const out = [];
  let last = 0;
  const re = /(→ |\bid |\bfact |\bmoment |\bfacts )([0-9a-f]{8})\b/g;
  let m;
  while ((m = re.exec(text))) {
    out.push(text.slice(last, m.index + m[1].length));
    out.push(h('a', { class: 'measured idlink', href: `#/memory/${m[2]}`, title: 'Open this memory', text: m[2] }));
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}

/** The step that takes a change back: a button, then a confirm; the item shows the result in place. */
function undoControl(c) {
  const root = h('div', { class: 'proposal-actions' });
  root.append(actionBar({
    choices: [{
      label: 'Undo this change',
      sentence: `Undoing takes back: ${c.what}${c.action === 'rejected' ? ' The proposal opens again.' : ''}${c.action === 'approved' ? ' The proposal stays rejected, so the night will not propose it again.' : ''}`,
      run: (note) => post('undo', { id: c.id, note }),
    }],
    onDone: (message) => {
      root.closest('.trail-item').classList.add('is-undone');
      fill(root, h('p', { class: 'act-done', role: 'status', text: `Done. ${message}` }));
    },
  }));
  return root;
}

export function changeItem(c) {
  return h('li', { class: `trail-item${c.undone ? ' is-undone' : ''}` },
    h('p', { class: 'trail-head' },
      chip(c.action, 'state', ACTION_WORDS[c.action] || ''),
      h('time', { class: 'measured', datetime: c.at, title: dayTime(c.at), text: clock(c.at) }),
      c.model ? h('span', { class: 'model', title: c.model, text: modelName(c.model) }) : null,
      c.undone ? chip(`undone ${dayTime(c.undone)}`, 'quiet', 'This change was taken back') : null),
    h('p', { class: 'trail-text' }, withIds(c.what)),
    c.why ? h('p', { class: 'trail-why' }, withIds(c.why)) : null,
    c.undone ? null : undoControl(c));
}

export async function changes(ctx) {
  let tab = ctx.parts[1];
  if (!tab || !TABS.some(([key]) => key === tab)) {
    ctx.go(`#/changes/${sessionStorage.getItem(SAVED) || 'log'}`, { replace: true });
    return;
  }
  sessionStorage.setItem(SAVED, tab);
  const [, label] = TABS.find(([key]) => key === tab);
  ctx.title(`${label}, changes`);
  const body = h('div', { class: 'tab-body' }, skeleton(6, 'rows'));
  ctx.main.append(
    pageHead('What changed', null),
    tabs('Kinds of change', TABS.map(([key, text]) => ({ href: `#/changes/${key}`, label: text, current: key === tab }))),
    body);
  try {
    if (tab === 'log') await log(ctx, body);
    else if (tab === 'replaced') await replaced(ctx, body);
    else await nights(ctx, body);
  } catch (err) {
    if (ctx.alive()) fill(body, failure(err, ctx.retry));
  }
}

// ---------- the log ----------

const LOG_PAGE = 50;

async function log(ctx, body) {
  const action = ctx.query.get('action') || '';
  const page = Math.max(1, parseInt(ctx.query.get('page') || '1', 10) || 1);
  const res = await get('changes', { action, limit: LOG_PAGE, offset: (page - 1) * LOG_PAGE }, { fresh: ctx.fresh });
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const { items, total, offset, actions } = res.data;
  const undone = items.filter((c) => c.undone).length;
  const hashFor = (p) => {
    const q = new URLSearchParams();
    if (action) q.set('action', action);
    if (p > 1) q.set('page', String(p));
    return `#/changes/log${q.toString() ? '?' + q : ''}`;
  };
  const kinds = action && !actions.includes(action) ? [...actions, action] : actions;
  const bar = h('div', { class: 'filters' },
    select('Kind of change', action, [['', 'Every kind'], ...kinds.map((a) => [a, capital(a)])], (v) => ctx.go(v ? `#/changes/log?action=${encodeURIComponent(v)}` : '#/changes/log')),
    h('p', { class: 'lead', role: 'status', text: `${plural(total, 'change')}${action ? ` of kind ${action}` : ''}, newest first${undone ? `; ${num(undone)} undone on this page` : ''}. Each can be undone here.` }));
  if (!items.length) {
    fill(body, bar, empty(total ? 'No such page' : 'No changes yet', total ? `There are only ${num(total)} changes.` : 'When the night, a stretch, a session or you change a memory, it is written down here.'));
    return;
  }
  const groups = new Map();
  for (const c of items) {
    const key = c.at.slice(0, 10);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(c);
  }
  const nav = pager(total, offset, LOG_PAGE, (target) => hashFor(Math.floor(target / LOG_PAGE) + 1));
  fill(body, bar, ...[...groups].map(([date, list_]) => h('section', { class: 'day-group' },
    h('h2', { class: 'day-head' }, day(date, { weekday: true }), h('span', { class: 'quiet num', text: plural(list_.length, 'change') })),
    h('ul', { class: 'trail trail--spine' }, list_.map(changeItem)))),
  nav ? h('div', { class: 'list-foot' }, nav) : null);
}

// ---------- replaced facts ----------

const PAIRS = 10;

async function replaced(ctx, body) {
  const page = Math.max(1, parseInt(ctx.query.get('page') || '1', 10) || 1);
  const res = await get('replaced', { limit: PAIRS, offset: (page - 1) * PAIRS }, { fresh: ctx.fresh });
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const { total, items, offset } = res.data;
  if (!items.length) {
    fill(body, empty(total ? 'No such page' : 'Nothing has been replaced', total ? `There are only ${num(total)} replaced memories.` : 'When a newer memory takes an older one’s place, both are shown here side by side.'));
    return;
  }
  const lead = h('p', { class: 'lead', text: `${plural(total, 'memory', 'memories')} gave way to a newer one. Each is kept as history; the newest made come first.` });
  const nav = pager(total, offset, PAIRS, (target) => `#/changes/replaced${target ? `?page=${Math.floor(target / PAIRS) + 1}` : ''}`);
  fill(body, lead, h('ul', { class: 'pairs' }, items.map((it) => h('li', { class: 'pair' }, pair(it)))),
    nav ? h('div', { class: 'list-foot' }, nav) : null);
}

function pair({ old, new: now, link, why, undone }) {
  const note = (card) => h('span', { class: 'byline' },
    card.created ? h('time', { datetime: card.created, text: day(card.created) }) : null,
    card.model ? h('span', { class: 'model', title: card.model, text: modelName(card.model) }) : null);
  return h('div', { class: 'pair-in' },
    h('p', { class: 'pair-head' },
      chip(link ? link.kind : 'replaced', 'state'),
      h('span', null, 'Replaced ', h('time', { datetime: old.updated, text: dayTime(old.updated) })),
      undone ? chip(`undone ${dayTime(undone)}`, 'quiet') : null),
    now
      ? diffPanel(old, now, { beforeNote: note(old), afterNote: note(now), beforeHref: `#/memory/${old.id}`, afterHref: `#/memory/${now.id}` })
      : h('p', { class: 'quiet', text: 'The memory that replaced it is missing.' }),
    why ? h('p', { class: 'trail-why' }, withIds(capital(why))) : null);
}

// ---------- night runs ----------

function took(rec) {
  const a = parseDate(rec.started);
  const b = parseDate(rec.finished);
  if (!a || !b) return '';
  const secs = Math.max(0, Math.round((b - a) / 1000));
  return secs < 90 ? unit(secs, 'second') : unit(Math.round(secs / 60), 'minute');
}

function stepValue(value) {
  if (Array.isArray(value)) {
    return value.length ? h('ul', { class: 'plain-list' }, value.map((v) => h('li', null, withIds(String(v))))) : 'nothing found';
  }
  return withIds(String(value));
}

async function nights(ctx, body) {
  const res = await get('nights', null, { fresh: ctx.fresh });
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const runs = res.data.runs;
  if (!runs.length) {
    fill(body, empty('No night has run yet', 'The night run catches up on the day’s sessions, links lessons learned again and sorts stale facts.'));
    return;
  }
  const failed = runs.filter((r) => nightTrouble(r).length).length;
  const rows = runs.map((r) => {
    const trouble = nightTrouble(r);
    const j = r.judge;
    const ch = r.changes;
    const applied = ch ? Object.values(ch).reduce((a, b) => a + b, 0) : (j ? j.applied || 0 : 0);
    const st = r.still_true;
    const cl = r.claude;
    return h('details', { class: `night${trouble.length ? ' is-failing' : ''}` },
      h('summary', { class: 'night-row' },
        h('span', { class: 'night-when' }, h('span', { text: day(r.night, { weekday: true }) }), h('span', { class: 'measured quiet', text: ` ${clock(r.started)}` })),
        h('span', { class: 'night-outcome' }, trouble.length
          ? [h('span', { class: 'flag', 'aria-hidden': 'true' }), `Trouble: ${list(trouble)}`]
          : `Ran clean${took(r) ? ' in ' + took(r) : ''}`),
        h('span', { class: 'night-cell', 'data-label': 'Applied' }, applied ? plural(applied, 'change') : h('span', { class: 'quiet', text: 'none' })),
        h('span', { class: 'night-cell', 'data-label': 'Still true' }, st ? `${num(st.read || 0)} read, ${num(st.applied || 0)} sorted${st.proposed ? `, ${num(st.proposed)} proposed` : ''}` : h('span', { class: 'quiet', text: 'no record' })),
        h('span', { class: 'night-cell', 'data-label': 'Claude' }, cl ? `${plural(cl.calls, 'call')}, ${compact(cl.read)} read, ${compact(cl.written)} written` : h('span', { class: 'quiet', text: 'no record' }))),
      h('div', { class: 'night-body' },
        r.stopped ? h('p', { class: 'night-stopped' }, h('strong', { text: 'Stopped: ' }), String(r.stopped)) : null,
        h('dl', { class: 'facts facts--wide' },
          Object.entries(r.steps || {}).map(([name, value]) => h('div', { class: 'fact' }, h('dt', { text: capital(name.replaceAll('_', ' ')) }), h('dd', null, stepValue(value)))),
          r.new_moments && r.new_moments.length ? h('div', { class: 'fact' }, h('dt', { text: 'New moments' }), h('dd', null, h('ul', { class: 'plain-list' }, r.new_moments.map((t) => h('li', { text: t }))))) : null,
          st ? h('div', { class: 'fact' }, h('dt', { text: 'Still-true pass' }), h('dd', { text: `${num(st.candidates || 0)} candidates, ${num(st.read || 0)} read: ${num(st.kept || 0)} kept, ${num(st.applied || 0)} sorted on its own${st.proposed ? `, ${num(st.proposed)} proposed` : ''}, ${num(st.check || 0)} to check, ${num(st.refused || 0)} refused` })) : null,
          ch && applied ? h('div', { class: 'fact' }, h('dt', { text: 'Applied since the night before' }), h('dd', { text: Object.entries(ch).map(([k, n]) => `${num(n)} ${k.replaceAll('_', ' ')}`).join(', ') })) : null,
          j ? h('div', { class: 'fact' }, h('dt', { text: 'Judge' }), h('dd', { text: `${num(j.judged || 0)} judged: ${num(j.applied || 0)} applied, ${num(j.rejected || 0)} rejected${j.waiting ? `, ${num(j.waiting)} left for you` : ''}` })) : null,
          h('div', { class: 'fact' }, h('dt', { text: 'Ran' }), h('dd', { class: 'measured', text: `${dayTime(r.started)} to ${r.finished ? clock(r.finished) : 'no finish recorded'}, on ${r.host || 'an unnamed host'}` })))));
  });
  fill(body, 
    h('p', { class: 'lead', text: `The last ${plural(runs.length, 'run')}${failed ? `, ${num(failed)} with trouble` : ', all clean'}. Open one for its steps.` }),
    h('div', { class: 'nights' },
      h('div', { class: 'night-row night-head', 'aria-hidden': 'true' }, h('span', { text: 'Night' }), h('span', { text: 'Outcome' }), h('span', { text: 'Applied' }), h('span', { text: 'Still true' }), h('span', { text: 'Claude' })),
      rows));
}
