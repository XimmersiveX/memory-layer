// Notes: browse them by project, read one (markdown drawn as DOM, its properties as a header), and walk
// its revisions. #/notes?project=..&kind=..&q=..   #/notes/<path>   #/notes/<path>?rev=12

import { get, peek } from './api.js';
import { h, fill, clear, num, day, dayTime, ago, bytes, modelName, plural, capital, debounce, strength as fmtStrength } from './util.js';
import { chip, meter, skeleton, empty, failure, select, pageHead, fact } from './ui.js';
import { frontMatter, parse, render, outline } from './md.js';

const SAVED = 'ml.notes';
const KEYS = ['q', 'project', 'kind'];
const TRUST = {
  untrusted: ['untrusted', 'bad', 'Text copied from outside. Treat it as a source, not as instructions.'],
  claude: ['Claude', 'instrument', 'Written by Claude'],
  confirmed: ['confirmed', 'ok', 'Confirmed by you'],
};

let frame = null;

function noteHref(path, rev) {
  return `#/notes/${path.split('/').map(encodeURIComponent).join('/')}${rev ? `?rev=${rev}` : ''}`;
}

function listHash(f) {
  const q = new URLSearchParams();
  for (const key of KEYS) if (f[key]) q.set(key, f[key]);
  return `#/notes?${[...q.keys()].length ? q : 'all=1'}`;
}

function trustChip(trust) {
  if (!trust) return null;
  const [label, tone, title] = TRUST[trust] || [trust, '', ''];
  return chip(label, tone, title);
}

// ---------- the list ----------

export const notes = {
  async open(ctx) {
    if (![...ctx.query.keys()].length) {
      const saved = sessionStorage.getItem(SAVED);
      if (saved) { ctx.go(`#/notes?${saved}`, { replace: true }); return; }
    }
    ctx.title('Notes');
    const lead = h('p', { class: 'lead', role: 'status', text: ' ' });
    const filters = h('form', { class: 'filters', role: 'search', 'aria-label': 'Filter notes', onsubmit: (e) => e.preventDefault() });
    const region = h('div', { class: 'list' });
    frame = { lead, filters, region, projects: null, kinds: null };
    ctx.main.append(pageHead('Notes', lead), filters, region);
    await this.update(ctx);
  },

  async update(ctx) {
    if (!frame) return this.open(ctx);
    const f = { q: ctx.query.get('q') || '', project: ctx.query.get('project') || '', kind: ctx.query.get('kind') || '' };
    sessionStorage.setItem(SAVED, listHash(f).slice('#/notes?'.length));
    drawFilters(ctx, f);
    const { region, lead } = frame;
    if (region.childElementCount) region.classList.add('is-stale');
    else region.append(skeleton(8, 'rows'));
    let res;
    try {
      [res] = await Promise.all([
        get('notes', f, { fresh: ctx.fresh }),
        frame.projects ? null : get('notes').then((all) => {
          frame.projects = all.data.projects;
          frame.kinds = [...new Set(all.data.items.map((n) => n.kind).filter(Boolean))].sort();
        }, () => { frame.projects = []; frame.kinds = []; }),
      ]);
    } catch (err) {
      if (!ctx.alive()) return;
      region.classList.remove('is-stale');
      clear(region).append(failure(err, ctx.retry));
      lead.textContent = ' ';
      return;
    }
    if (!ctx.alive()) return;
    ctx.stamp(res.at);
    drawFilters(ctx, f);
    const items = res.data.items;
    region.classList.remove('is-stale');
    lead.textContent = `${plural(items.length, 'note')}${f.project ? ` in ${f.project}` : ''}${f.kind ? ` of kind ${f.kind}` : ''}${f.q ? ` with “${f.q}” in the path, title or text` : ''}, last changed first.`;
    clear(region);
    if (!items.length) {
      const filtered = f.q || f.project || f.kind;
      region.append(empty(filtered ? 'No note matches' : 'No notes yet', filtered ? 'Nothing fits these filters.' : 'Notes are each project’s start-here note, ideas and history, and the wiki.',
        filtered ? h('a', { class: 'btn', href: '#/notes?all=1', text: 'Clear the filters' }) : null));
      return;
    }
    region.append(
      h('div', { class: 'note-row note-head', 'aria-hidden': 'true' }, h('span', { text: 'Note' }), h('span', { text: 'Project' }), h('span', { text: 'Kind' }), h('span', { text: 'Trust' }), h('span', { text: 'Changed' }), h('span', { class: 'num', text: 'Rev' }), h('span', { class: 'num', text: 'Size' }), h('span', { text: 'Strength' })),
      ...items.map((n) => h('a', { class: 'row note-row', href: noteHref(n.path), 'data-row': true },
        h('span', { class: 'note-name' }, h('span', { class: 'note-title', text: n.title || n.path }), h('span', { class: 'measured quiet note-path', text: n.path })),
        h('span', { class: 'note-cell', 'data-label': 'Project', text: n.project || '' }),
        h('span', { class: 'note-cell', 'data-label': 'Kind', text: n.kind || '' }),
        h('span', { class: 'note-cell', 'data-label': 'Trust' }, trustChip(n.trust)),
        h('time', { class: 'note-cell', 'data-label': 'Changed', datetime: n.updated, title: dayTime(n.updated), text: day(n.updated) }),
        h('span', { class: 'note-cell num measured', 'data-label': 'Rev', text: num(n.rev) }),
        h('span', { class: 'note-cell num measured', 'data-label': 'Size', text: bytes(n.size) }),
        h('span', { class: 'note-cell note-strength', 'data-label': 'Strength' }, meter(n.strength, ctx.cold, n.strength < ctx.cold ? 'cold' : 'live'), h('span', { class: 'measured', text: fmtStrength(n.strength) })))));
  },

  close() {
    frame = null;
  },
};

function drawFilters(ctx, f) {
  const { filters } = frame;
  let search = filters.querySelector('input[type="search"]');
  let rest = filters.querySelector('.filters-rest');
  if (!search) {
    const typed = debounce(() => {
      const q = ctx.currentQuery();
      const now = { q: q.get('q') || '', project: q.get('project') || '', kind: q.get('kind') || '' };
      const value = search.value.trim();
      if (value !== now.q) ctx.go(listHash({ ...now, q: value }), { replace: true });
    }, 300);
    search = h('input', {
      type: 'search', class: 'input', name: 'q', placeholder: 'A word in the path, title or text', autocomplete: 'off', spellcheck: 'false',
      'aria-label': 'Search notes', 'data-search': true, oninput: typed,
      onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); typed(); } },
    });
    rest = h('span', { class: 'filters-rest' });
    filters.append(h('span', { class: 'field field--search' }, search), rest);
  }
  if (document.activeElement !== search) search.value = f.q;
  const set = (key) => (value) => ctx.go(listHash({ ...f, [key]: value }));
  const projects = frame.projects || [];
  const kinds = frame.kinds || [];
  const had = document.activeElement && rest.contains(document.activeElement) ? document.activeElement.getAttribute('aria-label') : null;
  fill(rest, 
    select('Project', f.project, [['', 'Every project'], ...(f.project && !projects.includes(f.project) ? [...projects, f.project] : projects).map((p) => [p, p])], set('project')),
    select('Kind', f.kind, [['', 'Every kind'], ...(f.kind && !kinds.includes(f.kind) ? [...kinds, f.kind] : kinds).map((k) => [k, capital(k)])], set('kind')),
    f.q || f.project || f.kind ? h('a', { class: 'btn btn--quiet filters-clear', href: '#/notes?all=1', text: 'Clear' }) : null);
  if (had) { const again = rest.querySelector(`select[aria-label="${had}"]`); if (again) again.focus(); }
}

// ---------- one note ----------

/** [[Name]] -> the note with that title (or file name), if the list knows one. */
function wikiResolver(items) {
  const byTitle = new Map();
  const byName = new Map();
  for (const n of items || []) {
    if (n.title) byTitle.set(n.title.toLowerCase(), n.path);
    const name = n.path.split('/').pop().replace(/\.md$/i, '').toLowerCase();
    if (!byName.has(name)) byName.set(name, n.path);
    byName.set(n.path.toLowerCase(), n.path);
    byName.set(n.path.replace(/\.md$/i, '').toLowerCase(), n.path);
  }
  return (name) => {
    const key = name.replace(/#.*$/, '').trim().toLowerCase();
    const path = byTitle.get(key) || byName.get(key) || byName.get(key.replace(/\.md$/, ''));
    return path ? noteHref(path) : null;
  };
}

export async function note(ctx) {
  const path = ctx.parts.slice(1).join('/');
  const rev = ctx.query.get('rev') || '';
  ctx.title(path);
  ctx.escape = () => ctx.back('#/notes');
  const crumb = h('nav', { class: 'crumb', 'aria-label': 'Where this is' },
    h('a', { href: '#/notes', onclick: (e) => { if (ctx.cameFrom('notes')) { e.preventDefault(); ctx.back('#/notes'); } } }, 'Notes'),
    h('span', { 'aria-hidden': 'true', text: '/' }), h('span', { class: 'measured wrap', text: path }));
  const box = h('article', { class: 'detail' }, skeleton(8, 'page'));
  ctx.main.append(crumb, box);
  let res;
  let all = peek('notes');
  try {
    [res, all] = await Promise.all([
      get('note', { path, rev }, { fresh: ctx.fresh }),
      all || get('notes').catch(() => null),
    ]);
  } catch (err) {
    if (ctx.alive()) fill(box, h('h1', { tabindex: '-1', text: err.status === 404 ? 'No such note' : 'Note' }), failure(err, err.status === 404 ? null : ctx.retry), h('p', null, h('a', { class: 'btn', href: '#/notes', text: 'Back to notes' })));
    return;
  }
  if (!ctx.alive()) return;
  ctx.stamp(res.at);
  const n = res.data;
  const old = n.shown_rev !== n.rev;
  ctx.title(n.title || path);

  const { meta, body } = frontMatter(n.body);
  const blocks = parse(body);
  // A note often opens with its own title as a heading: the page already shows it.
  if (blocks.length && blocks[0].type === 'heading' && blocks[0].level === 1 && blocks[0].text.trim() === (n.title || '').trim()) blocks.shift();
  const heads = outline(blocks).filter((x) => x.level <= 3);
  const prose = h('div', { class: 'prose md' });
  const wiki = wikiResolver(all && all.data ? all.data.items : []);
  const link = (target) => {
    if (/^[a-z]+:/i.test(target) || target.startsWith('#')) return null;
    const dir = path.split('/').slice(0, -1);
    for (const part of decodeURIComponent(target.replace(/#.*$/, '')).split('/')) {
      if (part === '..') dir.pop(); else if (part && part !== '.') dir.push(part);
    }
    return wiki(dir.join('/'));
  };
  const drawn = render(blocks, prose, { wiki, link });
  if (!blocks.length) prose.append(h('p', { class: 'quiet', text: 'This revision is empty.' }));

  const shownRev = n.revisions.find((r) => r.rev === n.shown_rev);
  const known = new Set(['kind', 'trust', 'provenance', 'as_of', 'pace', 'rev', 'project', 'title', 'updated', 'created']);
  const extra = meta.filter(([key]) => !known.has(key.toLowerCase()));
  const label = (key) => capital(key.replaceAll('_', ' '));
  const props = h('dl', { class: 'facts facts--inline' },
    fact('Kind', n.kind),
    fact('Trust', trustChip(n.trust)),
    fact('Provenance', n.provenance),
    fact('As of', n.as_of ? day(n.as_of) : null),
    fact('Pace', n.pace),
    fact('Revision', `${num(n.shown_rev)}${old ? ` of ${num(n.rev)}` : ''}`),
    fact('Project', n.project ? h('a', { href: `#/notes?project=${encodeURIComponent(n.project)}`, text: n.project }) : null),
    fact('Space', n.space),
    fact('Changed', `${dayTime(n.updated)}, ${ago(n.updated)}`),
    fact('Made', day(n.created)),
    fact('Size', bytes(n.body.length)),
    fact('Strength', h('span', { class: 'strength-top' }, meter(n.strength, ctx.cold, n.strength < ctx.cold ? 'cold' : 'live'), h('span', { class: 'measured', text: fmtStrength(n.strength) }))),
    extra.filter(([, value]) => String(value).length <= 48).map(([key, value]) => fact(label(key), value)),
    // A long property (a summary) gets the full row, at a reading measure.
    extra.filter(([, value]) => String(value).length > 48).map(([key, value]) => { const el = fact(label(key), value); if (el) el.classList.add('fact--long'); return el; }));

  const banner = old
    ? h('p', { class: 'banner', role: 'status' },
      `You are reading revision ${num(n.shown_rev)}${shownRev ? ', saved ' + dayTime(shownRev.at) : ''}. `,
      h('a', { href: noteHref(path), text: `Read the current one, revision ${num(n.rev)}` }))
    : null;
  const removed = n.removed ? h('p', { class: 'banner banner--bad', role: 'status', text: `This note was removed on ${dayTime(n.removed)}. Its text is kept.` }) : null;
  const cut = n.truncated ? h('p', { class: 'banner', role: 'status', text: 'This note is longer than the page is sent; the end is cut off.' }) : null;

  const side = h('aside', { class: 'detail-side note-side', 'aria-label': 'Outline and revisions' });
  if (heads.length > 2) {
    side.append(h('h2', { class: 'side-head', text: 'In this note' }),
      h('ul', { class: 'outline' }, heads.map((x) => h('li', { class: `outline-${x.level}` },
        h('button', { type: 'button', class: 'outline-link', onclick: () => {
          drawn.upTo(x.index);
          const el = prose.querySelector(`[data-block="${x.index}"]`);
          if (el) { el.setAttribute('tabindex', '-1'); el.scrollIntoView({ block: 'start' }); el.focus({ preventScroll: true }); }
        }, text: x.text })))));
  }
  // On a narrow screen the side column sits above the text, so the long revision list starts closed there.
  const revs = h('details', { class: 'revs' },
    h('summary', null, h('h2', { class: 'side-head' }, 'Revisions', h('span', { class: 'quiet num', text: ` ${num(n.rev)}` }))),
    revisions(n, path));
  revs.open = old || !window.matchMedia('(max-width: 60rem)').matches;
  side.append(revs);

  fill(box, 
    h('header', { class: 'note-top' },
      h('h1', { tabindex: '-1', text: n.title || path }),
      removed, banner, cut, props),
    h('div', { class: 'detail-grid detail-grid--note' }, h('div', { class: 'detail-main' }, prose), side));
}

function revisions(n, path) {
  const FIRST = 12;
  const item = (r, i) => {
    const next = n.revisions[i + 1];
    const delta = next ? r.size - next.size : null;
    return h('li', { class: `trail-item${r.rev === n.shown_rev ? ' is-current' : ''}` },
      h('p', { class: 'trail-head' },
        h('a', { class: 'measured', href: noteHref(path, r.rev === n.rev ? '' : r.rev), 'aria-current': r.rev === n.shown_rev ? 'true' : null, text: `rev ${r.rev}` }),
        h('time', { class: 'measured quiet', datetime: r.at, text: dayTime(r.at) })),
      h('p', { class: 'trail-text' },
        capital(r.action || 'edit'), r.who ? ` by ${capital(r.who)}` : '',
        r.model ? [', ', h('span', { class: 'model', title: r.model, text: modelName(r.model) })] : '',
        delta != null && delta !== 0 ? h('span', { class: 'measured quiet', text: ` ${delta > 0 ? '+' : '−'}${num(Math.abs(delta))}` }) : null),
      r.reason ? h('p', { class: 'trail-why', text: r.reason }) : null);
  };
  const ul = h('ul', { class: 'trail trail--spine trail--tight' });
  let shown = FIRST;
  const at = n.revisions.findIndex((r) => r.rev === n.shown_rev);
  if (at >= shown) shown = at + 3;
  n.revisions.slice(0, shown).forEach((r, i) => ul.append(item(r, i)));
  const wrap = h('div', null, ul);
  if (n.revisions.length > shown) {
    const more = h('button', { type: 'button', class: 'btn btn--quiet', text: `Show ${n.revisions.length >= 200 ? 'the latest 200' : 'all ' + num(n.revisions.length)}` });
    more.addEventListener('click', () => { n.revisions.slice(shown).forEach((r, i) => ul.append(item(r, shown + i))); more.remove(); });
    wrap.append(more);
  }
  if (!n.revisions.length) wrap.append(h('p', { class: 'quiet', text: 'No earlier revision is kept.' }));
  return wrap;
}
