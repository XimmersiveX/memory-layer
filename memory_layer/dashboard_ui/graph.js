// The memories linked to one, as a picture: the memory in the middle, what it links to on a ring around it,
// what those link to on an outer ring. Drawn as SVG, no library; the list of links under it says the same in words.

import { h, s, plural, strength as fmtStrength } from './util.js';

const W = 760;
const H = 600;
const CX = W / 2;
const CY = H / 2;
const RING = [0, 150, 262];
const KIND_WORDS = { corrects: 'corrects', rewrites: 'rewrites', duplicate: 'duplicate of', repeats: 'repeats the lesson in', replaced: 'replaced by' };

function label(card) {
  const text = (card.kind === 'moment' ? card.title : card.text) || '';
  return text.length > 30 ? `${text.slice(0, 29).trimEnd()}…` : text;
}

/** Positions: each node of the first ring gets an even share of the circle; the outer ones sit near the node that reached them. */
function place(nodes, edges, center) {
  const pos = new Map([[center, { x: CX, y: CY, angle: 0 }]]);
  const ring1 = nodes.filter((n) => n.distance === 1);
  ring1.forEach((n, i) => {
    const angle = (i / Math.max(1, ring1.length)) * Math.PI * 2 - Math.PI / 2;
    pos.set(n.id, { x: CX + RING[1] * Math.cos(angle), y: CY + RING[1] * Math.sin(angle), angle });
  });
  // Outer ones go round the whole outer ring in the order of their parents, so a parent with many of them
  // does not pile them on one spot.
  const outer = nodes.filter((x) => x.distance === 2).map((n) => {
    const e = edges.find((ed) => (ed.a === n.id && ring1.some((r) => r.id === ed.b)) || (ed.b === n.id && ring1.some((r) => r.id === ed.a)));
    const parent = e ? (e.a === n.id ? e.b : e.a) : null;
    return { n, at: parent && pos.has(parent) ? pos.get(parent).angle : 0 };
  }).sort((x, y) => x.at - y.at);
  outer.forEach(({ n }, i) => {
    const angle = ((i + 0.5) / outer.length) * Math.PI * 2 - Math.PI / 2;
    pos.set(n.id, { x: CX + RING[2] * Math.cos(angle), y: CY + RING[2] * Math.sin(angle), angle });
  });
  return pos;
}

export function linkGraph(data, coldBelow) {
  const { nodes, edges, center } = data;
  const pos = place(nodes, edges, center);
  const drawn = nodes.filter((n) => pos.has(n.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const lines = edges.filter((e) => pos.has(e.a) && pos.has(e.b)).map((e) => {
    const a = pos.get(e.a);
    const b = pos.get(e.b);
    return s('line', { class: `graph-edge graph-edge--${e.kind}`, x1: a.x.toFixed(1), y1: a.y.toFixed(1), x2: b.x.toFixed(1), y2: b.y.toFixed(1) },
      s('title', null, `${label(byId.get(e.a))} ${KIND_WORDS[e.kind] || e.kind} ${label(byId.get(e.b))}`));
  });
  const dots = drawn.map((n) => {
    const p = pos.get(n.id);
    const r = n.id === center ? 12 : 5 + Math.round(6 * (n.strength || 0));
    const state = n.id === center ? 'center' : n.state;
    const text = n.id === center || n.distance === 1;
    const right = p.x >= CX;
    return s('a', { class: `graph-node graph-node--${state}${n.kind === 'moment' ? ' graph-node--moment' : ''}`, href: `#/memory/${n.id}` },
      s('title', null, `${label(n)}: ${n.state === 'superseded' ? 'replaced' : `strength ${fmtStrength(n.strength)}`}`),
      n.kind === 'moment'
        ? s('rect', { x: (p.x - r).toFixed(1), y: (p.y - r).toFixed(1), width: r * 2, height: r * 2, rx: 3 })
        : s('circle', { cx: p.x.toFixed(1), cy: p.y.toFixed(1), r }),
      text ? s('text', { class: 'graph-label', x: (p.x + (n.id === center ? 0 : right ? r + 6 : -(r + 6))).toFixed(1), y: (p.y + (n.id === center ? -(r + 8) : 4)).toFixed(1), 'text-anchor': n.id === center ? 'middle' : right ? 'start' : 'end' }, label(n)) : null);
  });
  const svg = s('svg', { class: 'graph', viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': `Links around this memory: ${plural(drawn.length - 1, 'memory', 'memories')}` },
    s('circle', { class: 'graph-ring', cx: CX, cy: CY, r: RING[1] }),
    nodes.some((n) => n.distance === 2) ? s('circle', { class: 'graph-ring', cx: CX, cy: CY, r: RING[2] }) : null,
    lines, dots);
  const legend = h('p', { class: 'graph-legend quiet' },
    'Circles are facts, squares are moments; bigger means stronger, faint means cold or replaced. ',
    data.cut ? `Showing the first ${data.limit} memories reached. ` : '',
    'Open any one to follow it.');
  return h('div', { class: 'graph-wrap' }, svg, legend);
}
