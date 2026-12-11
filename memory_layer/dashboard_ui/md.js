// A small markdown reader that builds DOM nodes and nothing else. A note's text is untrusted (it can hold
// text copied from the web), so no string here is ever parsed as HTML: raw HTML in a note shows as text.
// Blocks are parsed first (cheap, line by line) and drawn in chunks, so a 180,000-character note opens at once.

import { h } from './util.js';

// ---------- front matter ----------

/** Split "---\nkey: value\n---\n" off the top. Returns {meta: [[key, value]], body}. */
export function frontMatter(text) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(text);
  if (!m) return { meta: [], body: text };
  const meta = [];
  for (const line of m[1].split(/\r?\n/)) {
    const kv = /^([A-Za-z_][\w -]*):\s*(.*)$/.exec(line);
    if (kv) meta.push([kv[1].trim(), kv[2].trim().replace(/^(["'])([\s\S]*)\1$/, '$2')]);
    else if (meta.length && line.trim()) meta[meta.length - 1][1] += ` ${line.trim()}`;
  }
  return { meta, body: text.slice(m[0].length) };
}

// ---------- blocks ----------

const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^`]*)$/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const RULE = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const QUOTE = /^ {0,3}>\s?(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;

function cells(line) {
  let t = line.trim();
  if (t.startsWith('|')) t = t.slice(1);
  if (t.endsWith('|') && !t.endsWith('\\|')) t = t.slice(0, -1);
  return t.split(/(?<!\\)\|/).map((c) => c.trim().replaceAll('\\|', '|'));
}

/** Text -> a flat list of blocks: {type, ...}. */
export function parse(text) {
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    let m = FENCE.exec(line);
    if (m) {
      const close = new RegExp(`^ {0,3}${m[1][0]}{${m[1].length},}\\s*$`);
      const code = [];
      i++;
      while (i < lines.length && !close.test(lines[i])) code.push(lines[i++]);
      i++;
      blocks.push({ type: 'code', lang: m[2].trim().split(/\s+/)[0] || '', text: code.join('\n') });
      continue;
    }
    m = HEADING.exec(line);
    if (m) { blocks.push({ type: 'heading', level: m[1].length, text: m[2] }); i++; continue; }
    if (RULE.test(line)) { blocks.push({ type: 'rule' }); i++; continue; }
    if (QUOTE.test(line)) {
      const inner = [];
      while (i < lines.length && lines[i].trim() && (QUOTE.test(lines[i]) || inner.length)) {
        const q = QUOTE.exec(lines[i]);
        if (!q && (ITEM.test(lines[i]) || HEADING.test(lines[i]) || FENCE.test(lines[i]))) break;
        inner.push(q ? q[1] : lines[i]);
        i++;
      }
      blocks.push({ type: 'quote', blocks: parse(inner.join('\n')) });
      continue;
    }
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes('-')) {
      const head = cells(line);
      const align = cells(lines[i + 1]).map((c) => (c.startsWith(':') && c.endsWith(':') ? 'center' : c.endsWith(':') ? 'right' : ''));
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes('|')) rows.push(cells(lines[i++]));
      blocks.push({ type: 'table', head, align, rows });
      continue;
    }
    m = ITEM.exec(line);
    if (m) {
      const start = i;
      const chunk = [];
      // A list runs until a blank line that is not followed by an indented line or another item.
      while (i < lines.length) {
        if (!lines[i].trim()) {
          const next = lines[i + 1];
          if (next === undefined || !(ITEM.test(next) || /^\s{2,}\S/.test(next))) break;
          chunk.push('');
          i++;
          continue;
        }
        if (i > start && !ITEM.test(lines[i]) && !/^\s+\S/.test(lines[i]) && (HEADING.test(lines[i]) || FENCE.test(lines[i]) || RULE.test(lines[i]) || QUOTE.test(lines[i]))) break;
        chunk.push(lines[i]);
        i++;
      }
      blocks.push(list(chunk));
      continue;
    }
    const para = [line];
    i++;
    while (i < lines.length && lines[i].trim() && !HEADING.test(lines[i]) && !FENCE.test(lines[i]) && !RULE.test(lines[i])
      && !QUOTE.test(lines[i]) && !ITEM.test(lines[i])
      && !(lines[i].includes('|') && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes('-'))) {
      para.push(lines[i++]);
    }
    blocks.push({ type: 'para', lines: para });
  }
  return blocks;
}

function indentOf(text) {
  return /^\s*/.exec(text)[0].replaceAll('\t', '    ').length;
}

/** Lines of one list (items, their continuation lines, nested lists) -> a list block. */
function list(lines) {
  const first = ITEM.exec(lines[0]);
  const ordered = /\d/.test(first[2]);
  const base = indentOf(lines[0]);
  const out = { type: 'list', ordered, start: ordered ? parseInt(first[2], 10) : 1, items: [] };
  let item = null;
  for (const line of lines) {
    const m = ITEM.exec(line);
    if (m && indentOf(line) <= base + 1) {
      item = { text: [m[3]], rest: [] };
      out.items.push(item);
    } else if (item) {
      if (m || item.rest.length) item.rest.push(line);
      else if (line.trim()) item.text.push(line.trim());
      else item.rest.push(line);
    }
  }
  for (const it of out.items) {
    const task = /^\[([ xX])\]\s+/.exec(it.text[0]);
    if (task) { it.task = task[1] !== ' '; it.text[0] = it.text[0].slice(task[0].length); }
    const rest = it.rest.filter((l, k) => l.trim() || k < it.rest.length - 1);
    if (rest.some((l) => l.trim())) {
      const cut = Math.min(...rest.filter((l) => l.trim()).map(indentOf));
      it.blocks = parse(rest.map((l) => l.replaceAll('\t', '    ').slice(Math.min(cut, indentOf(l)))).join('\n'));
    }
  }
  return out;
}

// ---------- inline ----------

const URL = /^https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,;:!?]/;

function safeHref(url) {
  const t = url.trim();
  return /^https?:\/\//i.test(t) ? t : null;
}

/**
 * Inline markdown -> nodes. `ctx.wiki(name)` returns an in-app href for [[Name]] or null.
 * Links open elsewhere with rel=noopener and only for http and https; anything else shows as text.
 */
export function inline(text, ctx = {}, depth = 0) {
  const out = [];
  let buf = '';
  const flush = () => { if (buf) { out.push(document.createTextNode(buf)); buf = ''; } };
  const nest = (t) => (depth > 6 ? [document.createTextNode(t)] : inline(t, ctx, depth + 1));
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (!(ch === '\\' || ch === '`' || ch === '[' || ch === '!' || ch === '<' || ch === '*' || ch === '_' || ch === '~'
      || (ch === 'h' && text.startsWith('http', i)))) { buf += ch; i++; continue; }
    const rest = text.slice(i);
    if (ch === '\\' && i + 1 < text.length && /[\\`*_{}[\]()#+\-.!|~<>]/.test(text[i + 1])) { buf += text[i + 1]; i += 2; continue; }
    if (ch === '`') {
      const m = /^(`+)([\s\S]*?[^`])\1(?!`)/.exec(rest);
      if (m) { flush(); out.push(h('code', { text: m[2].replace(/^ (.*) $/, '$1') })); i += m[0].length; continue; }
    }
    if (ch === '[' && rest.startsWith('[[')) {
      const m = /^\[\[([^\]|\n]+?)(?:\|([^\]\n]+?))?\]\]/.exec(rest);
      if (m) {
        flush();
        const href = ctx.wiki ? ctx.wiki(m[1].trim()) : null;
        const label = (m[2] || m[1]).trim();
        out.push(href ? h('a', { class: 'wikilink', href, text: label }) : h('span', { class: 'wikilink wikilink--missing', title: 'No note with this title', text: label }));
        i += m[0].length;
        continue;
      }
    }
    if (ch === '!' && rest.startsWith('![')) {
      const m = /^!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/.exec(rest);
      if (m) { flush(); out.push(h('span', { class: 'quiet', text: `[image: ${m[1] || m[2]}]` })); i += m[0].length; continue; }
    }
    if (ch === '[') {
      const m = /^\[((?:[^\[\]\n]|\[[^\[\]\n]*\])+)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)/.exec(rest);
      if (m) {
        flush();
        const href = safeHref(m[2]);
        if (href) out.push(h('a', { href, rel: 'noopener noreferrer', target: '_blank' }, nest(m[1])));
        else {
          const wiki = ctx.link ? ctx.link(m[2]) : null;
          if (wiki) out.push(h('a', { class: 'wikilink', href: wiki }, nest(m[1])));
          else out.push(h('span', { class: 'deadlink', title: m[2] }, nest(m[1])));
        }
        i += m[0].length;
        continue;
      }
    }
    if (ch === '<') {
      const m = /^<(https?:\/\/[^\s<>]+)>/.exec(rest);
      if (m) { flush(); out.push(h('a', { href: m[1], rel: 'noopener noreferrer', target: '_blank', text: m[1] })); i += m[0].length; continue; }
    }
    if (ch === 'h' && (i === 0 || /[\s(>]/.test(text[i - 1]))) {
      const m = URL.exec(rest);
      if (m) { flush(); out.push(h('a', { href: m[0], rel: 'noopener noreferrer', target: '_blank', text: m[0] })); i += m[0].length; continue; }
    }
    if ((ch === '*' || ch === '_') && rest[1] === ch) {
      const m = ch === '*' ? /^\*\*(?=\S)([\s\S]*?\S)\*\*(?!\*)/.exec(rest) : /^__(?=\S)([\s\S]*?\S)__(?!\w)/.exec(rest);
      if (m && (ch === '*' || i === 0 || !/\w/.test(text[i - 1]))) { flush(); out.push(h('strong', null, nest(m[1]))); i += m[0].length; continue; }
    }
    if (ch === '*' || ch === '_') {
      const m = ch === '*' ? /^\*(?=[^\s*])([\s\S]*?[^\s*])\*(?!\*)/.exec(rest) : /^_(?=[^\s_])([\s\S]*?[^\s_])_(?!\w)/.exec(rest);
      if (m && (ch === '*' || i === 0 || !/\w/.test(text[i - 1]))) { flush(); out.push(h('em', null, nest(m[1]))); i += m[0].length; continue; }
    }
    if (ch === '~' && rest[1] === '~') {
      const m = /^~~(?=\S)([\s\S]*?\S)~~/.exec(rest);
      if (m) { flush(); out.push(h('del', null, nest(m[1]))); i += m[0].length; continue; }
    }
    buf += ch;
    i++;
  }
  flush();
  return out;
}

function paragraph(lines, ctx) {
  const nodes = [];
  lines.forEach((line, k) => {
    const hard = / {2,}$|\\$/.test(line);
    nodes.push(...inline(line.replace(/( {2,}|\\)$/, '').trim(), ctx));
    if (k < lines.length - 1) nodes.push(hard ? h('br') : document.createTextNode(' '));
  });
  return nodes;
}

// ---------- drawing ----------

function draw(block, ctx) {
  switch (block.type) {
    case 'heading': {
      // The page's h1 is the note's title, so a note's "#" starts at h2.
      const level = Math.min(6, block.level + 1);
      const el = h(`h${level}`, null, inline(block.text, ctx));
      if (ctx.onHeading) ctx.onHeading(el, block);
      return el;
    }
    case 'para': return h('p', null, paragraph(block.lines, ctx));
    case 'code': return h('pre', { class: 'code', 'data-lang': block.lang || null }, h('code', { text: block.text }));
    case 'rule': return h('hr');
    case 'quote': return h('blockquote', null, block.blocks.map((b) => draw(b, ctx)));
    case 'list': return h(block.ordered ? 'ol' : 'ul', { start: block.ordered && block.start !== 1 ? block.start : null },
      block.items.map((it) => h('li', { class: it.task === undefined ? null : `task${it.task ? ' is-done' : ''}` },
        it.task === undefined ? null : h('span', { class: 'task-box', role: 'img', 'aria-label': it.task ? 'done' : 'not done' }),
        paragraph(it.text, ctx),
        it.blocks ? it.blocks.map((b) => draw(b, ctx)) : null)));
    case 'table': return h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, block.head.map((c, k) => h('th', { scope: 'col', class: block.align[k] ? `is-${block.align[k]}` : null }, inline(c, ctx))))),
      h('tbody', null, block.rows.map((r) => h('tr', null, block.head.map((_, k) => h('td', { class: block.align[k] ? `is-${block.align[k]}` : null }, inline(r[k] || '', ctx))))))));
    default: return document.createTextNode('');
  }
}

/**
 * Draw `blocks` into `box`, a chunk now and the rest as the reader nears the end.
 * Returns {upTo(index)}: draw at least through block `index` (for jumping to a heading further down).
 */
export function render(blocks, box, ctx = {}, chunk = 140) {
  let done = 0;
  const sentinel = h('div', { class: 'md-more', 'aria-hidden': 'true' });
  const more = (count) => {
    const end = Math.min(blocks.length, done + count);
    const frag = document.createDocumentFragment();
    for (; done < end; done++) {
      const el = draw(blocks[done], ctx);
      if (el.dataset) el.dataset.block = String(done);
      frag.append(el);
    }
    box.insertBefore(frag, sentinel);
    if (done >= blocks.length) { observer.disconnect(); sentinel.remove(); }
  };
  const observer = new IntersectionObserver((entries) => {
    if (!entries.some((e) => e.isIntersecting)) return;
    more(chunk);
    // Ask again: the observer only speaks when something changes, and the end may still be in view.
    observer.unobserve(sentinel);
    if (done < blocks.length) observer.observe(sentinel);
  }, { rootMargin: '1200px 0px' });
  box.append(sentinel);
  more(chunk);
  if (done < blocks.length) observer.observe(sentinel);
  return {
    upTo(index) { if (index >= done) more(index - done + 20); },
    get drawn() { return done; },
  };
}

/** The headings of a parsed note, for an outline: [{index, level, text}]. */
export function outline(blocks) {
  return blocks.map((b, index) => (b.type === 'heading' ? { index, level: b.level, text: plain(b.text) } : null)).filter(Boolean);
}

function plain(text) {
  return text.replace(/\[\[([^\]|]+?)(?:\|([^\]]+?))?\]\]/g, (_, a, b) => b || a).replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/[*_`~]/g, '');
}
