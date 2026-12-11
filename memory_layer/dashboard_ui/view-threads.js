// Open threads: things left to do or to come back to, with their dates. A thread nobody touches goes
// quiet (faded) but stays open.

import { get } from './api.js';
import { h, fill, num, day, dayTime, ago, daysBetween, parseDate, span, plural, originName } from './util.js';
import { chip, meter, skeleton, empty, failure, tabs, pageHead } from './ui.js';

const SAVED = 'ml.threads';
const STATUSES = [['open', 'Open'], ['done', 'Done'], ['dropped', 'Dropped'], ['all', 'All']];

function dueLabel(due) {
  const left = daysBetween(new Date(new Date().toDateString()), parseDate(due));
  if (left == null) return null;
  if (left < 0) return { text: `was due ${day(due)}, ${span(-left)} ago`, cls: 'is-late' };
  if (left < 1) return { text: 'due today', cls: 'is-soon' };
  return { text: `due ${day(due)}, in ${span(left)}`, cls: left <= 14 ? 'is-soon' : '' };
}

function threadRow(t, cold) {
  const due = t.status === 'open' && t.due ? dueLabel(t.due) : null;
  return h('li', { class: `thread is-${t.status}${t.quiet ? ' is-quiet' : ''}` },
    h('div', { class: 'thread-main' },
      h('p', { class: 'thread-text', text: t.text }),
      t.note ? h('p', { class: 'thread-note' }, h('span', { class: 'note-label', text: t.status === 'done' ? 'Done: ' : t.status === 'dropped' ? 'Dropped: ' : 'Note: ' }), t.note) : null,
      h('p', { class: 'thread-meta' },
        t.status !== 'open' ? chip(t.status, t.status === 'done' ? 'ok' : 'quiet') : null,
        due ? h('span', { class: `due ${due.cls}`, text: due.text }) : null,
        t.project ? h('span', { class: 'project', text: t.project }) : null,
        h('span', { class: 'quiet' }, 'opened ', h('time', { datetime: t.opened, title: dayTime(t.opened), text: day(t.opened) }), t.origin ? `, from ${originName(t.origin)}` : ''),
        t.closed ? h('span', { class: 'quiet' }, 'closed ', h('time', { datetime: t.closed, title: dayTime(t.closed), text: day(t.closed) })) : null,
        t.source_id ? h('a', { href: `#/memory/${t.source_id}`, text: 'The session' }) : null)),
    t.status === 'open' ? h('div', { class: 'strength thread-strength' },
      h('span', { class: 'strength-top' }, meter(t.strength, cold, t.quiet ? 'cold' : 'live'), h('span', { class: 'measured', text: t.strength == null ? '' : t.strength.toFixed(2) })),
      h('span', { class: 'strength-line', text: t.quiet ? `Quiet: faded, still open, opened ${ago(t.opened)}` : `${t.strength >= 0.75 ? 'Fresh' : t.strength >= 0.45 ? 'Steady' : 'Fading'}, opened ${ago(t.opened)}` })) : null);
}

export async function threads(ctx) {
  let status = ctx.query.get('status');
  if (!status) {
    ctx.go(`#/threads?status=${sessionStorage.getItem(SAVED) || 'open'}`, { replace: true });
    return;
  }
  if (!STATUSES.some(([key]) => key === status)) status = 'open';
  sessionStorage.setItem(SAVED, status);
  ctx.title('Threads');
  const lead = h('p', { class: 'lead', role: 'status', text: ' ' });
  const body = h('div', null, skeleton(6, 'rows'));
  ctx.main.append(pageHead('Threads', lead),
    tabs('Thread status', STATUSES.map(([key, label]) => ({ href: `#/threads?status=${key}`, label, current: key === status }))),
    body);
  let res;
  try {
    res = await get('threads', { status }, { fresh: ctx.fresh });
  } catch (err) {
    if (ctx.alive()) fill(body, failure(err, ctx.retry));
    return;
  }
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const items = res.data.items.slice();
  if (!items.length) {
    lead.textContent = ' ';
    fill(body, status === 'open'
      ? empty('No thread is open', 'Threads are opened at a wrap-up, for what is left to do or to come back to.')
      : empty(`No ${status === 'all' ? '' : status + ' '}threads`, 'Nothing here yet.', h('a', { class: 'btn', href: '#/threads?status=open', text: 'See the open ones' })));
    return;
  }
  if (status === 'open') {
    // Dated ones first, soonest first; then the rest, newest first.
    items.sort((a, b) => (a.due && b.due ? a.due.localeCompare(b.due) : a.due ? -1 : b.due ? 1 : b.opened.localeCompare(a.opened)));
    const dated = items.filter((t) => t.due).length;
    const quiet = items.filter((t) => t.quiet).length;
    lead.textContent = `${plural(items.length, 'thread')} open${dated ? `, ${num(dated)} with a date` : ''}${quiet ? `, ${num(quiet)} gone quiet` : ''}. Dated ones come first.`;
    const withDate = items.filter((t) => t.due);
    const without = items.filter((t) => !t.due);
    fill(body, 
      withDate.length ? h('section', { class: 'day-group' }, h('h2', { class: 'day-head', text: 'With a date' }), h('ul', { class: 'threads' }, withDate.map((t) => threadRow(t, ctx.cold)))) : null,
      without.length ? h('section', { class: 'day-group' }, h('h2', { class: 'day-head', text: withDate.length ? 'No date' : 'Open' }), h('ul', { class: 'threads' }, without.map((t) => threadRow(t, ctx.cold)))) : null);
  } else {
    if (status !== 'all') items.sort((a, b) => (b.closed || b.opened).localeCompare(a.closed || a.opened));
    lead.textContent = `${plural(items.length, 'thread')}${status === 'all' ? ' in all' : ' ' + status}${items.length >= 300 ? ' (the newest 300)' : ''}, most recent first.`;
    fill(body, h('ul', { class: 'threads' }, items.map((t) => threadRow(t, ctx.cold))));
  }
}
