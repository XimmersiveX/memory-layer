// The parts every page shares: the strength meter and its one-line sentence, memory rows, chips, and the
// loading, empty and error states.

import { h, strength as fmtStrength, span, ago, day, dayTime, modelName, whoName, project, num, capital } from './util.js';

// ---------- strength ----------

export function strengthWord(card, coldBelow) {
  if (card.state === 'superseded') return 'replaced';
  if (card.state === 'cold' || card.strength < coldBelow) return 'cold';
  if (card.strength >= 0.75) return 'strong';
  if (card.strength >= 0.45) return 'steady';
  return 'fading';
}

/** "Strong, last used 4 days ago, cold in 7 months": how a memory stands, in one sentence. */
export function freshness(card, coldBelow) {
  const word = capital(strengthWord(card, coldBelow));
  if (card.state === 'superseded') return 'Replaced by a newer memory, kept as history';
  const used = card.uses > 0 && card.last_use ? `last used ${ago(card.last_use)}` : 'not used since it was made';
  if (word === 'Cold') return `Cold, ${used}; search skips it`;
  const left = card.days_to_cold == null ? '' : `, cold in ${span(card.days_to_cold)}`;
  return `${word}, ${used}${left}`;
}

/** The meter: a track from 0 to 1, a fill as long as the strength, a tick where cold begins. */
export function meter(value, coldBelow, state = 'live') {
  const v = Math.max(0, Math.min(1, value || 0));
  return h('span', {
    class: `meter is-${state}`, role: 'img',
    'aria-label': state === 'superseded' ? 'Replaced, no strength' : `Strength ${fmtStrength(v)} of 1`,
    vars: { '--v': v, '--cold': coldBelow },
  }, h('span', { class: 'meter-fill' }));
}

export function strengthCell(card, coldBelow) {
  return h('span', { class: 'strength' },
    h('span', { class: 'strength-top' },
      meter(card.strength, coldBelow, card.state),
      h('span', { class: 'measured', text: card.state === 'superseded' ? 'replaced' : fmtStrength(card.strength) })),
    h('span', { class: 'strength-line', text: freshness(card, coldBelow) }));
}

// ---------- chips and names ----------

export function chip(text, tone = '', title = '') {
  return h('span', { class: `chip${tone ? ' chip--' + tone : ''}`, title: title || null, text });
}

/** Who said it. Amber is a person, cool is Claude; "both" carries neither tint. */
export function whoChip(who) {
  if (!who) return null;
  return chip(who === 'both' ? 'You + Claude' : whoName(who), who === 'user' ? 'person' : who === 'claude' ? 'instrument' : '',
    `Said by ${whoName(who)}`);
}

export function statusChip(status) {
  return status ? chip(status.replaceAll('_', ' '), 'state', `Status: ${status.replaceAll('_', ' ')}`) : null;
}

export function kindChip(card) {
  if (card.kind === 'moment') return chip('moment', 'kind', 'A past session');
  return statusChip(card.status) || chip('fact', 'kind');
}

/** The writer model, readable, with its id on hover. */
export function modelTag(model) {
  if (!model) return h('span', { class: 'quiet', text: 'not recorded' });
  return h('span', { class: 'model', title: model, text: modelName(model) });
}

export function projectTag(info) {
  if (!info) return null;
  const p = project(info);
  return h('span', { class: 'project', title: info.slug },
    p.name, p.hint ? h('span', { class: 'quiet', text: ` ${p.scratch ? p.hint : '(' + p.hint + ')'}` }) : null);
}

// ---------- memory rows ----------

export function memoryHead() {
  return h('div', { class: 'mem mem-head', 'aria-hidden': 'true' },
    h('span', { text: 'Kind' }), h('span', { text: 'Memory' }), h('span', { text: 'Said by' }),
    h('span', { text: 'Written by' }), h('span', { text: 'From' }), h('span', { text: 'Strength' }));
}

export function memoryRow(card, coldBelow) {
  const moment = card.kind === 'moment';
  return h('a', { class: `row mem is-${card.state}`, href: `#/memory/${card.id}`, 'data-row': true },
    h('span', { class: 'mem-kind' }, kindChip(card)),
    h('span', { class: 'mem-main' },
      moment ? h('span', { class: 'mem-title', text: card.title || 'Untitled session' }) : null,
      h('span', { class: moment ? 'mem-text mem-text--sub' : 'mem-text', text: card.text })),
    h('span', { class: 'mem-who' }, whoChip(card.who) || (moment ? h('span', { class: 'quiet', text: 'a session' }) : h('span', { class: 'quiet', text: 'not recorded' }))),
    h('span', { class: 'mem-model' }, modelTag(card.model)),
    h('span', { class: 'mem-from' },
      projectTag(card.project_info) || h('span', { class: 'quiet', text: 'no project' }),
      h('time', { class: 'quiet', datetime: card.created, title: dayTime(card.created), text: day(card.created) })),
    h('span', { class: 'mem-strength' }, strengthCell(card, coldBelow)));
}

/** A short row for the overview's lists: the text, and one figure that says why it is in this list. */
export function briefRow(card, coldBelow, figure) {
  return h('a', { class: `row brief is-${card.state || 'live'}`, href: `#/memory/${card.id}`, 'data-row': true },
    h('span', { class: 'brief-text', text: card.kind === 'moment' && card.title ? card.title : card.text }),
    h('span', { class: 'brief-side' },
      figure ? h('span', { class: 'measured', text: figure }) : null,
      card.missing ? null : meter(card.strength, coldBelow, card.state)));
}

// ---------- states ----------

export function skeleton(rows = 6, kind = 'rows') {
  const box = h('div', { class: `skeleton skeleton--${kind}`, 'aria-busy': 'true', 'aria-label': 'Loading' });
  for (let i = 0; i < rows; i++) box.append(h('div', { class: 'skeleton-row' }, h('span'), h('span'), h('span')));
  return box;
}

export function empty(title, body, action) {
  return h('div', { class: 'state' },
    h('h2', { text: title }),
    body ? h('p', { text: body }) : null,
    action || null);
}

export function failure(err, retry) {
  const message = err && err.message ? err.message : String(err);
  return h('div', { class: 'state state--error', role: 'alert' },
    h('h2', { text: 'That did not load' }),
    h('p', { text: sentence(message) }),
    retry ? h('button', { type: 'button', class: 'btn', onclick: retry, text: 'Try again' }) : null);
}

function sentence(text) {
  const t = String(text).trim();
  return capital(t) + (/[.!?]$/.test(t) ? '' : '.');
}

// ---------- controls ----------

/** A native select with a hidden label; options are [value, label] pairs or {group, options}. */
export function select(label, value, options, onchange) {
  const el = h('select', { 'aria-label': label, class: 'select', onchange: (e) => onchange(e.target.value) });
  const add = (parent, [val, text]) => parent.append(h('option', { value: val, text, selected: val === value }));
  for (const opt of options) {
    if (Array.isArray(opt)) add(el, opt);
    else {
      const group = h('optgroup', { label: opt.group });
      opt.options.forEach((o) => add(group, o));
      el.append(group);
    }
  }
  el.value = value;
  return h('span', { class: `field${value ? ' is-set' : ''}` }, el);
}

/** Tabs as links: the URL is the state. items: [{href, label, count, current}] */
export function tabs(label, items) {
  return h('nav', { class: 'tabs', 'aria-label': label },
    items.map((it) => h('a', { href: it.href, 'aria-current': it.current ? 'page' : null },
      it.label, it.count != null ? h('span', { class: 'tab-count num', text: num(it.count) }) : null)));
}

export function pager(total, offset, limit, hrefFor) {
  if (total <= limit && offset === 0) return null;
  const from = total ? offset + 1 : 0;
  const to = Math.min(total, offset + limit);
  const link = (label, target, on, rel) => (on
    ? h('a', { class: 'btn btn--quiet', href: hrefFor(target), rel, text: label })
    : h('span', { class: 'btn btn--quiet', 'aria-disabled': 'true', text: label }));
  return h('nav', { class: 'pager', 'aria-label': 'Pages of results' },
    h('span', { class: 'pager-range num', text: `${num(from)} to ${num(to)} of ${num(total)}` }),
    link('Earlier page', Math.max(0, offset - limit), offset > 0, 'prev'),
    link('Next page', offset + limit, offset + limit < total, 'next'));
}

/** A heading with an optional line under it and something on the right. */
export function pageHead(title, lead, side) {
  return h('header', { class: 'page-head' },
    h('div', { class: 'page-head-text' },
      h('h1', { tabindex: '-1', text: title }),
      lead ? (lead instanceof Node ? lead : h('p', { class: 'lead', text: lead })) : null),
    side || null);
}

export function section(title, side, ...body) {
  return h('section', { class: 'section' },
    h('div', { class: 'section-head' }, h('h2', { text: title }), side || null),
    body);
}

/** A term and its value, for the <dl> of a detail. */
export function fact(term, ...value) {
  const kids = value.filter((v) => v != null && v !== '');
  if (!kids.length) return null;
  return h('div', { class: 'fact' }, h('dt', { text: term }), h('dd', null, kids));
}
