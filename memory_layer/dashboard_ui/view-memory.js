// One memory: what it says, how strongly it is held and where that goes, where it came from, what it
// replaced, and every time it was used.

import { get } from './api.js';
import { h, fill, num, unit, span, ago, day, dayTime, addDays, strength as fmtStrength, modelName, modelFrom, originName, whoName, project, plural, capital } from './util.js';
import { meter, freshness, chip, statusChip, whoChip, briefRow, skeleton, failure, fact, section } from './ui.js';
import { decayChart } from './charts.js';
import { wordDiff } from './diff.js';
import { linkGraph } from './graph.js';

const LINK_WORDS = {
  corrects: { out: 'This corrects', in: 'Corrected by' },
  rewrites: { out: 'This rewrites', in: 'Rewritten as' },
  duplicate: { out: 'A duplicate of', in: 'Has a duplicate' },
  repeats: { out: 'Repeats the lesson in', in: 'Repeated by' },
};
const USE_WORDS = { recall: 'found by a recall', recall_used: 'found and used', push_used: 'pushed and used', reinforce: 'said again', jog: 'jogged from cold', open: 'opened by its id' };

/** "was X, now Y" in one panel: two rows, minus and plus, the changed words marked. */
export function diffPanel(before, after, { beforeNote, afterNote, beforeHref, afterHref } = {}) {
  const d = wordDiff(before.text, after.text);
  const row = (sign, label, nodes, note, href, cls) => h('div', { class: `diff-row diff-row--${cls}` },
    h('span', { class: 'diff-sign', 'aria-hidden': 'true', text: sign }),
    h('div', { class: 'diff-body' },
      h('p', { class: 'diff-text' }, h('span', { class: 'visually-hidden', text: `${label}: ` }), nodes),
      h('p', { class: 'diff-note' }, h('span', { class: 'diff-label', text: label }), note || null,
        href ? h('a', { href, text: 'Open' }) : null)));
  return h('div', { class: 'diff' },
    row('−', 'Was', d.was, beforeNote, beforeHref, 'minus'),
    row('+', 'Now', d.now, afterNote, afterHref, 'plus'));
}

function byline(card) {
  const bits = [];
  if (card.created) bits.push(h('time', { datetime: card.created, text: day(card.created) }));
  if (card.model) bits.push(h('span', { class: 'model', title: card.model, text: modelName(card.model) }));
  return bits.length ? h('span', { class: 'byline' }, bits) : null;
}

export async function memory(ctx) {
  const id = ctx.parts[1] || '';
  ctx.title('Memory');
  ctx.escape = () => ctx.back('#/memories');
  const crumb = h('nav', { class: 'crumb', 'aria-label': 'Where this is' }, h('a', { href: '#/memories', onclick: (e) => { if (ctx.cameFrom('memories')) { e.preventDefault(); ctx.back('#/memories'); } } }, 'Memories'), h('span', { 'aria-hidden': 'true', text: '/' }), h('span', { class: 'measured', text: id.slice(0, 8) }));
  const box = h('article', { class: 'detail' }, skeleton(6, 'page'));
  ctx.main.append(crumb, box);
  let res;
  try {
    res = await get('memory', { id }, { fresh: ctx.fresh });
  } catch (err) {
    if (ctx.alive()) fill(box, h('h1', { tabindex: '-1', text: err.status === 404 ? 'No such memory' : 'Memory' }), failure(err, err.status === 404 ? null : ctx.retry), h('p', null, h('a', { class: 'btn', href: '#/memories', text: 'Back to memories' })));
    return;
  }
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const d = res.data;
  const m = d.memory;
  const cold = ctx.cold;
  const moment = m.kind === 'moment';
  ctx.title(moment ? (m.title || 'A session') : m.text.slice(0, 60));

  // ----- what it says -----
  const tags = h('p', { class: 'detail-tags' },
    chip(moment ? 'moment' : 'fact', 'kind', moment ? 'A past session' : 'One sentence'),
    statusChip(m.status), whoChip(m.who),
    m.tier ? chip(`${m.tier} tier`, '', { key: 'Key: starts with a 90-day half-life', normal: 'Normal: starts with a 30-day half-life', detail: 'Detail: starts with a 15-day half-life' }[m.tier] || '') : null,
    m.meaningful ? chip('meaningful', 'person', 'Marked meaningful: it fades very slowly') : null,
    m.state === 'cold' ? chip('cold', 'quiet', 'Below the line: normal search skips it') : null,
    m.state === 'superseded' ? chip('replaced', 'quiet', 'A newer memory took its place') : null);

  const main = h('div', { class: 'detail-main' }, tags);
  if (moment) {
    main.append(h('h1', { tabindex: '-1', text: m.title || 'Untitled session' }));
    if (m.started) main.append(h('p', { class: 'quiet' }, sessionSpan(m)));
    main.append(h('div', { class: 'prose' }, m.text.split(/\n{2,}/).map((p) => h('p', { text: p }))));
  } else {
    main.append(h('h1', { class: 'statement', tabindex: '-1', text: m.text }));
  }

  if (d.replaced_by) {
    const newer = d.replaced_by;
    const panel = (after) => diffPanel(m, after, { beforeNote: byline(m), afterNote: byline(newer), afterHref: newer.missing ? null : `#/memory/${newer.id}` });
    main.append(section('Replaced by a newer memory', null, panel(newer.missing ? { text: '(the newer memory is missing)' } : newer)));
  }
  if (moment) {
    if (m.decisions.length) main.append(section('Decided', null, h('ul', { class: 'plain-list' }, m.decisions.map((t) => h('li', { text: t })))));
    if (m.open_items.length) main.append(section('Left open', null, h('ul', { class: 'plain-list' }, m.open_items.map((t) => h('li', { text: t })))));
    if (m.keep) main.append(section('What Claude kept', null, h('blockquote', { class: 'keep', text: m.keep })));
  }
  if (d.replaces.length) {
    const holders = d.replaces.map((old) => h('div', { class: 'diff-hold' },
      diffPanel(old, m, { beforeNote: byline(old), afterNote: byline(m), beforeHref: `#/memory/${old.id}` })));
    main.append(section(d.replaces.length === 1 ? 'What it replaced' : `What it replaced, ${num(d.replaces.length)} earlier versions`, null, holders));
  }
  if (d.links.length) {
    main.append(section('Linked memories', null, h('ul', { class: 'trail' }, d.links.map((ln) => h('li', { class: 'trail-item' },
      h('p', { class: 'trail-head' },
        h('span', { class: 'trail-what', text: (LINK_WORDS[ln.kind] && LINK_WORDS[ln.kind][ln.direction]) || `${capital(ln.kind)} (${ln.direction === 'out' ? 'from this' : 'to this'})` }),
        h('time', { class: 'measured', datetime: ln.created, text: dayTime(ln.created) })),
      ln.memory.missing ? h('p', { class: 'quiet', text: `Memory ${ln.memory.short} is missing.` }) : briefRow(ln.memory, cold, ln.memory.state === 'superseded' ? 'replaced' : fmtStrength(ln.memory.strength)),
      ln.reason ? h('p', { class: 'trail-why', text: capital(ln.reason) }) : null)))));
  }
  if (d.links.length || d.replaces.length || d.replaced_by) {
    const holder = h('div', { class: 'graph-hold' }, h('p', { class: 'quiet', text: 'Drawing the links…' }));
    main.append(section('How it connects', h('span', { class: 'quiet', text: 'Two steps out' }), holder));
    get('graph', { id: m.id, depth: 2 }, { fresh: ctx.fresh }).then((res) => {
      if (ctx.alive()) fill(holder, res.data.nodes.length > 1 ? linkGraph(res.data, cold) : h('p', { class: 'quiet', text: 'Nothing else is linked to it.' }));
    }, (err) => { if (ctx.alive()) fill(holder, failure(err)); });
  }
  if (moment) {
    main.append(section(`Facts from this session`, h('span', { class: 'quiet num', text: d.facts_from_here.length ? `${num(d.facts_from_here.length)} live or cold` : '' }),
      d.facts_from_here.length
        ? h('div', { class: 'rows' }, d.facts_from_here.map((f) => briefRow(f, cold, fmtStrength(f.strength))))
        : h('p', { class: 'quiet', text: 'No fact still standing came from this session.' })));
  }
  main.append(usesSection(d.uses, m.uses));
  if (d.changes.length) {
    main.append(section('Changes that name it', null, h('ul', { class: 'trail' }, d.changes.map((c) => h('li', { class: `trail-item${c.undone ? ' is-undone' : ''}` },
      h('p', { class: 'trail-head' },
        chip(c.action, 'state'),
        h('time', { class: 'measured', datetime: c.at, text: dayTime(c.at) }),
        c.model ? h('span', { class: 'model', title: c.model, text: modelName(c.model) }) : null,
        c.undone ? chip(`undone ${day(c.undone)}`, 'quiet') : null),
      h('p', { class: 'trail-text', text: c.what }),
      c.why ? h('p', { class: 'trail-why', text: c.why }) : null)))));
  }

  // ----- how strongly, and where from -----
  const side = h('aside', { class: 'detail-side', 'aria-label': 'Strength and origin' });
  const reading = h('div', { class: 'reading' },
    h('p', { class: 'reading-label', text: 'Strength now' }),
    h('p', { class: 'reading-value', text: m.state === 'superseded' ? '0' : fmtStrength(m.strength) }),
    meter(m.strength, cold, m.state),
    h('p', { class: 'reading-line', text: `${freshness(m, cold)}.` }));
  side.append(reading);
  if (d.curve.length && m.half_life) side.append(decayChart(m, d.curve, cold));
  else if (m.state === 'superseded') side.append(h('p', { class: 'quiet', text: `It stopped fading when it was replaced${m.updated ? ', on ' + day(m.updated) : ''}. It is kept as history and search skips it.` }));

  const coldDate = m.days_to_cold > 0 ? `in ${span(m.days_to_cold)}, around ${day(addDays(m.days_to_cold))}` : m.state === 'cold' ? 'already; a jog can bring it back' : null;
  side.append(h('dl', { class: 'facts' },
    fact('Half-life', m.half_life ? unit(m.half_life, 'day') : null, m.half_life ? h('span', { class: 'quiet', text: ' without a use' }) : null),
    fact('Goes cold', coldDate),
    fact('Used', m.uses ? `${plural(m.uses, 'time')}, last ${ago(m.last_use)}` : 'never'),
    fact('Strength at last use', m.strength_at_use != null && m.state !== 'superseded' ? h('span', { class: 'measured', text: fmtStrength(m.strength_at_use) }) : null,
      m.last_used && m.state !== 'superseded' ? h('span', { class: 'quiet', text: ` on ${dayTime(m.last_used)}` }) : null)));

  const p = project(m.project_info);
  side.append(h('h2', { class: 'side-head', text: 'Where it came from' }), h('dl', { class: 'facts' },
    fact('Said by', m.who ? whoName(m.who) : moment ? 'a session, not one voice' : 'not recorded'),
    fact('Written by', m.model ? modelName(m.model) : 'not recorded', m.model ? h('span', { class: 'measured quiet', text: ` ${m.model}` }) : null),
    fact('Writer known from', m.model ? modelFrom(m.model_from) : null),
    fact('Came in through', originName(m.origin)),
    fact('Source', d.source ? (d.source.missing ? `moment ${d.source.short}, missing` : h('a', { href: `#/memory/${d.source.id}`, text: d.source.title || d.source.text })) : moment ? null : 'no session recorded'),
    fact('Project', m.project ? p.name : null, m.project && p.hint ? h('span', { class: 'quiet', text: ` ${p.scratch ? p.hint : '(' + p.hint + ')'}` }) : null,
      m.project ? h('a', { class: 'fact-link', href: `#/memories?state=all&project=${encodeURIComponent(m.project)}`, text: 'All from it' }) : null),
    fact('Folder', m.cwd || (m.project && m.project !== p.name ? m.project : null) ? h('span', { class: 'measured wrap', text: m.cwd || m.project }) : null),
    fact('Session', m.session_id ? h('span', { class: 'measured wrap', text: m.session_id }) : null),
    fact('Made', dayTime(m.created)),
    fact('Changed', m.updated && m.updated !== m.created ? dayTime(m.updated) : null),
    fact('Id', h('span', { class: 'measured wrap', text: m.id }))));

  fill(box, h('div', { class: 'detail-grid' }, main, side));
}

function sessionSpan(m) {
  const same = !m.ended || m.ended === m.started;
  return same ? `Session on ${dayTime(m.started)}` : `Session from ${dayTime(m.started)} to ${m.ended.slice(0, 10) === m.started.slice(0, 10) ? m.ended.slice(11, 16) : dayTime(m.ended)}`;
}

function usesSection(uses, total) {
  if (!uses.length) {
    return section('Uses', null, h('p', { class: 'quiet', text: 'Nothing has used this memory yet. A use is a search or a push that showed it to a session which then drew on it; reading it here is not one.' }));
  }
  const FIRST = 8;
  const body = h('tbody');
  const rows = uses.map((u) => h('tr', null,
    h('td', { class: 'nowrap' }, h('time', { class: 'measured', datetime: u.at, text: dayTime(u.at) })),
    h('td', { class: 'nowrap', text: USE_WORDS[u.how] || u.how }),
    h('td', { class: 'num measured', text: u.score == null ? '' : u.score.toFixed(2) }),
    h('td', { class: 'use-query', text: u.query || '' })));
  body.append(...rows.slice(0, FIRST));
  const more = rows.length > FIRST ? h('button', { type: 'button', class: 'btn btn--quiet', 'aria-expanded': 'false', text: `Show all ${num(rows.length)}` }) : null;
  if (more) {
    more.addEventListener('click', () => { body.append(...rows.slice(FIRST)); more.remove(); });
  }
  const note = total > uses.length ? `the latest ${num(uses.length)} of ${num(total)}` : plural(total || uses.length, 'time');
  return section('Uses', h('span', { class: 'quiet num', text: note }),
    h('div', { class: 'table-wrap' }, h('table', { class: 'table table--uses' },
      h('thead', null, h('tr', null, h('th', { scope: 'col', text: 'When' }), h('th', { scope: 'col', text: 'How' }), h('th', { scope: 'col', class: 'num', text: 'Match' }), h('th', { scope: 'col', text: 'What was asked' }))),
      body)),
    more);
}
