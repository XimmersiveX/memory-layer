// Proposals still open from before changes were applied at once (a yes or no here, confirmed in a second
// step, decides one), anything failing, and what was decided lately (older ones with the judge's view).

import { get, post } from './api.js';
import { actionBar } from './actions.js';
import { h, fill, num, day, dayTime, modelName, plural, capital, list } from './util.js';
import { chip, skeleton, empty, failure, pageHead, section } from './ui.js';
import { nightTrouble, withIds } from './view-changes.js';

const KINDS = {
  merge: 'Merge duplicates', thread_closure: 'Close a thread', contradiction: 'Settle a contradiction',
  keep_pass: 'Keep facts from a session', repeat: 'Link a lesson learned again',
};
const SOURCES = { still_true: 'the still-true pass', keep_pass: 'the stretch step', repeats: 'the repeats pass', finder: 'the duplicate finder', judge: 'the judge' };

function judgeLine(judge) {
  if (!judge) return null;  // applied at once, or open from before without a view
  const view = String(judge.view || '');
  return h('div', { class: 'judge' },
    h('p', { class: 'judge-head' },
      h('span', { class: 'judge-label', text: 'The judge would' }),
      chip(view, view === 'approve' ? 'ok' : view === 'reject' ? 'bad' : 'state'),
      judge.model ? h('span', { class: 'model', title: judge.model, text: modelName(judge.model) }) : null,
      judge.at ? h('time', { class: 'measured quiet', datetime: judge.at, text: dayTime(judge.at) }) : null),
    judge.why ? h('p', { class: 'judge-why' }, withIds(judge.why)) : null,
    judge.fix ? h('p', { class: 'judge-fix' }, h('strong', { text: 'A stronger fix: ' }), withIds(judge.fix)) : null);
}

/** The yes and no of one open proposal. Both go through the same code as Claude's review tool; neither is undone from here. */
function decide(p) {
  const root = h('div', { class: 'proposal-actions' });
  const run = (approve) => (note) => post('decide', { id: p.id, approve, note });
  root.append(actionBar({
    choices: [
      { label: 'Approve', primary: true, run: run(true), sentence: `Approving applies it now: it would ${p.would}. It can't be undone from here.` },
      { label: 'Reject', run: run(false), sentence: 'Rejecting drops it, and the night will not propose it again. It can\u2019t be undone from here.' },
    ],
    onDone: (message) => {
      root.closest('.proposal').classList.add('is-done');
      fill(root, h('p', { class: 'act-done', role: 'status', text: `Done. ${message} Read the data again (r) to see it in the lists.` }));
    },
  }));
  return root;
}

/** One proposal. `open` ones are drawn large; the place for a decision is kept, empty, at the end. */
function proposal(p, open) {
  const sameWhy = p.judge && p.judge.why && p.reason && p.judge.why.trim() === p.reason.trim();
  return h('li', { class: `proposal${open ? ' proposal--open' : ''} is-${p.status}`, id: `p-${p.short}` },
    h('p', { class: 'proposal-head' },
      chip(KINDS[p.kind] || p.kind.replaceAll('_', ' '), 'kind'),
      open ? null : chip(p.status, p.status === 'approved' ? 'ok' : 'bad'),
      h('span', { class: 'quiet' }, `from ${SOURCES[p.source] || p.source || 'a night run'}, `, h('time', { datetime: p.created, text: dayTime(p.created) })),
      open && p.expires_in_days != null ? h('span', { class: p.expires_in_days <= 2 ? 'expires is-soon' : 'expires', text: p.expires_in_days === 0 ? 'lapses today' : `lapses in ${plural(p.expires_in_days, 'day')}` }) : null,
      h('span', { class: 'measured quiet', text: p.short })),
    h('p', { class: 'proposal-would' }, h('span', { class: 'would-label', text: 'It would ' }), withIds(p.would || '')),
    p.reason && !sameWhy ? h('p', { class: 'proposal-why' }, withIds(capital(p.reason))) : null,
    judgeLine(p.judge),
    p.note ? h('p', { class: 'proposal-note' }, h('span', { class: 'note-label', text: open ? 'Note: ' : 'Decided: ' }), p.note, p.decided ? h('time', { class: 'measured quiet', datetime: p.decided, text: ` ${dayTime(p.decided)}` }) : null) : (p.decided ? h('p', { class: 'proposal-note quiet' }, 'Decided ', h('time', { datetime: p.decided, text: dayTime(p.decided) })) : null),
    open ? decide(p) : null);
}

export async function review(ctx) {
  ctx.title('Review');
  const body = h('div', null, skeleton(5, 'rows'));
  ctx.main.append(pageHead('Review', 'Anything failing, and proposals still open from before changes were applied at once.'), body);
  let res;
  let nights = null;
  try {
    [res, nights] = await Promise.all([
      get('review', null, { fresh: ctx.fresh }),
      get('nights', null, { fresh: ctx.fresh }).catch(() => null),
    ]);
  } catch (err) {
    if (ctx.alive()) fill(body, failure(err, ctx.retry));
    return;
  }
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const d = res.data;
  const out = [];

  if (d.open.length) {
    out.push(section(`${plural(d.open.length, 'proposal')} open`, h('span', { class: 'quiet', text: 'Left from before changes were applied at once; decide one here, or let it lapse' }),
      h('ul', { class: 'proposals' }, d.open.map((p) => proposal(p, true)))));
  } else {
    out.push(h('div', { class: 'state state--calm' },
      h('h2', { text: 'Nothing is open' }),
      h('p', { text: 'Changes are applied at once and logged; the change log shows them, each undoable.' })));
  }

  const last = nights && nights.data.runs[0];
  const trouble = nightTrouble(last);
  if (trouble.length) {
    out.push(section('Failing', null, h('ul', { class: 'trail' }, h('li', { class: 'trail-item is-failing' },
      h('p', { class: 'trail-head' }, h('span', { class: 'flag', 'aria-hidden': 'true' }), h('span', { class: 'trail-what', text: `The night of ${day(last.night, { weekday: true })}` })),
      h('p', { class: 'trail-text', text: `${capital(list(trouble))}.` }),
      last.stopped ? h('p', { class: 'trail-why', text: String(last.stopped) }) : null,
      h('p', null, h('a', { href: '#/changes/nights', text: 'See the night runs' }))))));
  } else if (last) {
    out.push(h('p', { class: 'calm-line' }, `Nothing is failing: the night of ${day(last.night)} ran clean. `, h('a', { href: '#/changes/nights', text: 'Night runs' })));
  }

  const approved = d.decided.filter((p) => p.status === 'approved').length;
  out.push(section('Decided lately', h('span', { class: 'quiet num', text: d.decided.length ? `${num(approved)} approved, ${num(d.decided.length - approved)} rejected` : '' }),
    d.decided.length
      ? h('ul', { class: 'proposals proposals--past' }, d.decided.map((p) => proposal(p, false)))
      : h('p', { class: 'quiet', text: 'No proposal has been decided yet.' }),
    h('p', { class: 'quiet' }, 'What was changed as a result is in the ', h('a', { href: '#/changes/log', text: 'change log' }), '.')));
  fill(body, ...out);
}
