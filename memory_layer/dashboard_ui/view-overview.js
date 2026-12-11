// The landing page: how much memory holds, how strongly, what last night did, and what wants the user.

import { get } from './api.js';
import { h, fill, num, span, ago, day, daysBetween, modelName, whoName, plural, list, parseDate } from './util.js';
import { briefRow, skeleton, failure, section } from './ui.js';
import { strengthHistogram, activityChart, rankedBars } from './charts.js';
import { inline } from './md.js';
import { nightTrouble } from './view-changes.js';

export async function overview(ctx) {
  ctx.title('Overview');
  const box = h('div', { class: 'overview' }, h('h1', { class: 'visually-hidden', tabindex: '-1', text: 'Overview' }), skeleton(8, 'page'));
  ctx.main.append(box);
  let ov;
  try {
    ov = await get('overview', null, { fresh: ctx.fresh });
  } catch (err) {
    if (ctx.alive()) fill(box, h('h1', { tabindex: '-1', text: 'Overview' }), failure(err, ctx.retry));
    return;
  }
  if (!ctx.alive()) return;
  ctx.stamp(ov.at);
  const d = ov.data;
  const c = d.counts;
  const cold = d.cold_below;
  const live = c.live_facts + c.live_moments;
  const notes = Object.values(c.notes || {}).reduce((a, b) => a + b, 0);

  const needs = h('ul', { class: 'needs' });
  needs.append(h('li', { class: c.reviews_open ? 'is-waiting' : null },
    h('a', { href: '#/review' }, c.reviews_open
      ? `${plural(c.reviews_open, 'proposal')} open, decided next night`
      : 'No proposals open')));
  const threadsLine = h('li', null, h('a', { href: '#/threads' }, `${plural(c.threads_open, 'thread')} open`));
  needs.append(threadsLine);
  const trouble = nightTrouble(d.night && d.night.record);
  if (trouble.length) {
    needs.append(h('li', { class: 'is-failing' }, h('a', { href: '#/changes/nights' }, `Last night had trouble: ${list(trouble)}`)));
  }
  needs.append(h('li', null, h('a', { href: '#/notes' }, `${plural(notes, 'note')} in ${plural(Object.keys(c.notes || {}).length, 'space')}`)));

  const hero = h('header', { class: 'hero' },
    h('div', { class: 'hero-text' },
      h('p', { class: 'hero-figure', text: num(live) }),
      h('p', { class: 'hero-label', text: 'memories Claude can recall today' }),
      h('p', { class: 'lead' },
        h('a', { href: '#/memories?kind=fact&state=live' }, plural(c.live_facts, 'fact')), ' and ',
        h('a', { href: '#/memories?kind=moment&state=live' }, plural(c.live_moments, 'moment')), '. ',
        h('a', { href: '#/memories?state=cold' }, `${num(c.cold)} more ${c.cold === 1 ? 'has' : 'have'} gone cold`), ' and ',
        h('a', { href: '#/memories?state=superseded' }, `${num(c.superseded)} were replaced`),
        ` by newer ones. Nothing is deleted. Memories have been used ${num(c.uses)}${' '}times.`),
      needs),
    strengthHistogram(d.strength_bins, cold, c.cold));
  const nightLine = d.night && d.night.line
    ? h('p', { class: 'night-line' }, inline(d.night.line.replace(/\((\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})\)/, (_, a, b) => `(${day(a)}, ${b})`)), ' ', h('a', { href: '#/changes/nights', text: 'All nights' }))
    : h('p', { class: 'night-line', text: 'No night run is on record yet.' });

  const activityBox = h('div', { class: 'activity' }, skeleton(3, 'chart'));
  const goingCold = d.going_cold.length
    ? h('div', { class: 'rows' }, d.going_cold.map((m) => briefRow(m, cold, `in ${span(m.days_to_cold)}`)))
    : h('p', { class: 'quiet', text: 'Nothing is close to going cold.' });
  const mostUsed = d.most_used.length
    ? h('div', { class: 'rows' }, d.most_used.map((m) => briefRow(m, cold, plural(m.uses, 'use'))))
    : h('p', { class: 'quiet', text: 'No memory has been used yet.' });
  const recent = h('div', { class: 'rows' }, d.recent.map((m) => briefRow(m, cold, recentLabel(m.created))));

  const models = Object.entries(d.live_by_model).map(([id, value]) => ({
    label: id === 'unknown' ? 'not recorded' : modelName(id), value, title: id === 'unknown' ? 'Made before the writer was recorded' : id,
    href: id === 'unknown' ? null : `#/memories?state=live&model=${encodeURIComponent(id)}`,
  }));
  const who = Object.entries(d.live_by_who).map(([id, value]) => ({
    label: id === 'unknown' ? 'not recorded' : whoName(id), value,
    href: id === 'unknown' ? null : `#/memories?state=live&kind=fact&who=${encodeURIComponent(id)}`,
  }));

  fill(box, 
    h('h1', { class: 'visually-hidden', tabindex: '-1', text: 'Overview' }),
    hero,
    nightLine,
    h('section', { class: 'section' }, activityBox),
    h('div', { class: 'split' },
      section('About to go cold', h('a', { class: 'more', href: '#/memories?state=live&sort=cold_soon', text: 'All, soonest first' }), goingCold),
      section('Used most', h('a', { class: 'more', href: '#/memories?state=live&sort=used', text: 'All, most used first' }), mostUsed)),
    h('div', { class: 'split split--wide-left' },
      section('Newest', h('a', { class: 'more', href: '#/memories?state=live&sort=recent', text: 'All memories' }), recent),
      h('div', { class: 'stack' },
        section('Written by', h('span', { class: 'quiet', text: 'live memories' }), rankedBars(models, live)),
        section('Said by', h('span', { class: 'quiet', text: 'live facts' }), rankedBars(who, c.live_facts)))));

  // The second and third reads: neither holds the page up.
  get('activity', { days: 45 }, { fresh: ctx.fresh }).then((act) => {
    if (ctx.alive()) fill(activityBox, activityChart(act.data.days));
  }, (err) => {
    if (ctx.alive()) fill(activityBox, failure(err, ctx.retry));
  });
  get('threads', { status: 'open' }, { fresh: ctx.fresh }).then((th) => {
    if (!ctx.alive()) return;
    const now = new Date();
    const dated = th.data.items.filter((t) => t.due);
    const late = dated.filter((t) => daysBetween(now, parseDate(t.due)) < 0).length;
    const soon = dated.filter((t) => { const left = daysBetween(now, parseDate(t.due)); return left >= 0 && left <= 14; }).length;
    const bits = [];
    if (late) bits.push(`${num(late)} past ${late === 1 ? 'its' : 'their'} date`);
    if (soon) bits.push(`${num(soon)} due within two weeks`);
    if (bits.length) threadsLine.firstChild.textContent = `${plural(c.threads_open, 'thread')} open, ${list(bits)}`;
    if (late) threadsLine.className = 'is-waiting';
  }, () => { /* the count alone still stands */ });
}

function recentLabel(created) {
  const days = daysBetween(created);
  return days != null && days < 1 ? ago(created) : day(created);
}
