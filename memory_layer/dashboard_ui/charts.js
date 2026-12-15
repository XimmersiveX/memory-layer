// Charts, drawn as SVG for the data in hand. No library. Each one has a table of the same numbers beside
// it, a tooltip that only repeats what the table says, and keyboard arrows that move the same readout.

import { h, s, clear, num, unit, day, parseDate, strength as fmtStrength, span, addDays, plural } from './util.js';

// ---------- shared ----------

function tipEl() {
  return document.getElementById('tip');
}

/** Show the one tooltip near a point of the viewport. `rows` are DOM nodes. */
export function showTip(rows, x, y) {
  const tip = tipEl();
  if (!tip) return;
  clear(tip).append(...rows);
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  const left = Math.max(8, Math.min(x + 14, window.innerWidth - box.width - 8));
  const top = y + 18 + box.height > window.innerHeight ? Math.max(8, y - box.height - 12) : y + 18;
  tip.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
}

export function hideTip() {
  const tip = tipEl();
  if (tip) tip.hidden = true;
}

function tipTitle(text) {
  return h('p', { class: 'tip-title', text });
}

function tipRow(value, label, key) {
  return h('p', { class: 'tip-row' },
    key ? h('span', { class: `key key--${key}`, 'aria-hidden': 'true' }) : null,
    h('strong', { class: 'num', text: value }), ' ', label);
}

/** Redraw when the box changes width (and once now). `draw(width)` fills `box`. */
function responsive(box, draw) {
  let last = 0;
  let frame = 0;
  const run = () => {
    const width = Math.floor(box.clientWidth);
    if (!width || width === last) return;
    last = width;
    draw(width);
  };
  const observer = new ResizeObserver(() => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(run);
  });
  observer.observe(box);
  queueMicrotask(run);
}

/** A round top for a scale that ends on a clean number, and the ticks under it. */
function scale(max) {
  if (max <= 0) return { top: 1, ticks: [0, 1] };
  const pow = 10 ** Math.floor(Math.log10(max));
  const step = Math.max(1, [1, 2, 5, 10].map((m) => m * pow).find((st) => max / st <= 4));
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = 0; v <= top; v += step) ticks.push(v);
  return { top, ticks };
}

/** A column that is square at the baseline and rounded at its data end. */
function column(x, y, w, height, round) {
  if (height <= 0) return '';
  const r = round ? Math.min(4, w / 2, height) : 0;
  return `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + height}Z`;
}

function figure(title, note, plot, legend, table) {
  return h('figure', { class: 'chart' },
    h('figcaption', { class: 'chart-cap' }, h('span', { class: 'chart-title', text: title }), note ? h('span', { class: 'quiet', text: note }) : null),
    legend || null,
    plot,
    h('details', { class: 'chart-table' }, h('summary', { text: 'Show the numbers' }), table));
}

function dataTable(head, rows, caption) {
  return h('div', { class: 'table-wrap' }, h('table', { class: 'table table--data' },
    h('caption', { class: 'visually-hidden', text: caption }),
    h('thead', null, h('tr', null, head.map((t, i) => h('th', { scope: 'col', class: i ? 'num' : null, text: t })))),
    h('tbody', null, rows.map((r) => h('tr', null, r.map((c, i) => (i ? h('td', { class: 'num', text: c }) : h('th', { scope: 'row', text: c }))))))));
}

/** Arrow keys walk the marks of a focused plot; `at(i)` returns {rows, x, y} for the tooltip. */
function keyboard(plot, count, at, mark) {
  let index = -1;
  plot.tabIndex = 0;
  plot.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight' && e.key !== 'Home' && e.key !== 'End') return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === 'Home') index = 0;
    else if (e.key === 'End') index = count - 1;
    else index = Math.max(0, Math.min(count - 1, (index < 0 ? (e.key === 'ArrowRight' ? -1 : count) : index) + (e.key === 'ArrowRight' ? 1 : -1)));
    const hit = at(index);
    mark(index);
    showTip(hit.rows, hit.x, hit.y);
  });
  plot.addEventListener('blur', () => { index = -1; mark(-1); hideTip(); });
}

// ---------- strength distribution ----------

/**
 * Live memories by strength, ten equal bins from 0 to 1. Cold ones sit below the line and are not in the
 * bins (the API counts them apart), so their count is written where they would be.
 */
export function strengthHistogram(bins, coldBelow, coldCount) {
  const plot = h('div', { class: 'plot', role: 'img', 'aria-label': histogramSummary(bins, coldBelow, coldCount) });
  const label = (i) => `${(i / 10).toFixed(1)} to ${((i + 1) / 10).toFixed(1)}`;
  responsive(plot, (width) => {
    const height = 252;
    const m = { l: 40, r: 12, t: 20, b: 40 };
    const pw = width - m.l - m.r;
    const ph = height - m.t - m.b;
    const { top, ticks } = scale(Math.max(...bins));
    const band = pw / bins.length;
    const bw = Math.min(24, band - 2);
    const y = (v) => m.t + ph - (v / top) * ph;
    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, width, height, 'aria-hidden': 'true' });
    for (const t of ticks) {
      svg.append(s('line', { class: t === 0 ? 'axis' : 'grid', x1: m.l, x2: width - m.r, y1: y(t), y2: y(t) }),
        s('text', { class: 'tick', x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end', text: num(t) }));
    }
    for (let i = 0; i <= bins.length; i += 2) {
      svg.append(s('text', { class: 'tick', x: m.l + i * band, y: height - m.b + 18, 'text-anchor': 'middle', text: (i / 10).toFixed(1) }));
    }
    svg.append(s('text', { class: 'tick', x: width - m.r, y: height - 4, 'text-anchor': 'end', text: 'strength' }));
    const coldX = m.l + coldBelow * pw;
    svg.append(s('line', { class: 'threshold', x1: coldX, x2: coldX, y1: m.t - 6, y2: m.t + ph }));
    // The label sits left of the line when there is room, right of it on a narrow plot.
    const roomy = coldX - m.l >= 84;
    const labelX = roomy ? coldX - 8 : coldX + 8;
    const anchor = roomy ? 'end' : 'start';
    svg.append(s('text', { class: 'note', x: labelX, y: m.t + 6, 'text-anchor': anchor, text: roomy ? 'cold below' : `cold below ${fmtStrength(coldBelow)}` }));
    if (roomy) svg.append(s('text', { class: 'note', x: labelX, y: m.t + 21, 'text-anchor': anchor, text: fmtStrength(coldBelow) }));
    if (coldCount) {
      svg.append(s('text', { class: 'note note--strong', x: coldX - 8, y: m.t + ph - 10, 'text-anchor': 'end', text: `${num(coldCount)} cold` }));
    }
    const peak = bins.indexOf(Math.max(...bins));
    const bars = bins.map((v, i) => {
      const x = m.l + i * band + (band - bw) / 2;
      const bar = s('path', { class: 'bar', d: column(x, y(v), bw, m.t + ph - y(v), true) });
      svg.append(bar);
      if (i === peak && v > 0) svg.append(s('text', { class: 'value', x: x + bw / 2, y: y(v) - 6, 'text-anchor': 'middle', text: num(v) }));
      return bar;
    });
    const mark = (i) => bars.forEach((b, j) => b.classList.toggle('is-hover', j === i));
    const rows = (i) => [tipTitle(`Strength ${label(i)}`), tipRow(num(bins[i]), bins[i] === 1 ? 'live memory' : 'live memories', 'a')];
    bins.forEach((v, i) => {
      const hit = s('rect', { class: 'hit', x: m.l + i * band, y: m.t, width: band, height: ph });
      hit.addEventListener('pointermove', (e) => { mark(i); showTip(rows(i), e.clientX, e.clientY); });
      hit.addEventListener('pointerleave', () => { mark(-1); hideTip(); });
      svg.append(hit);
    });
    clear(plot).append(svg);
  });
  keyboard(plot, bins.length, (i) => {
    const box = plot.getBoundingClientRect();
    return { rows: [tipTitle(`Strength ${label(i)}`), tipRow(num(bins[i]), bins[i] === 1 ? 'live memory' : 'live memories', 'a')], x: box.left + 40 + (i + 0.5) * ((box.width - 52) / bins.length), y: box.top + 40 };
  }, (i) => plot.querySelectorAll('.bar').forEach((b, j) => b.classList.toggle('is-hover', j === i)));
  const table = dataTable(['Strength', 'Live memories'], bins.map((v, i) => [label(i), num(v)]).reverse(), 'Live memories by strength');
  return figure('How strongly it is remembered', 'live memories by strength', plot, null, table);
}

function histogramSummary(bins, coldBelow, coldCount) {
  const total = bins.reduce((a, b) => a + b, 0);
  const strong = bins.slice(8).reduce((a, b) => a + b, 0);
  return `Histogram of ${num(total)} live memories by strength. ${num(strong)} are at 0.8 or above. `
    + `${num(coldCount)} more are cold, below ${coldBelow}. Use the arrow keys to read each bar, or open the table below.`;
}

// ---------- activity ----------

const PANELS = [
  { title: 'Memories made', series: [['moments', 'moments', 'a'], ['facts', 'facts', 'b']] },
  { title: 'Memories used', series: [['recall', 'found by a recall', 'a'], ['push_used', 'pushed and used', 'b']] },
  { title: 'Pushed into a session', series: [['pushed', 'pushes', 'a']] },
];

/** Three small charts over the same days, each on its own scale (never two scales on one plot). */
export function activityChart(days) {
  const wrap = h('div', { class: 'plot plot--stack', role: 'img', 'aria-label': activitySummary(days) });
  const marks = []; // per panel: the highlight rect
  let geometry = null;

  const rows = (i) => {
    const d = days[i];
    const out = [tipTitle(day(d.day, { weekday: true }))];
    out.push(tipRow(num(d.moments), d.moments === 1 ? 'moment made' : 'moments made', 'a'));
    out.push(tipRow(num(d.facts), d.facts === 1 ? 'fact made' : 'facts made', 'b'));
    out.push(tipRow(num(d.recall), d.recall === 1 ? 'use by a recall' : 'uses by a recall', 'a'));
    out.push(tipRow(num(d.push_used), d.push_used === 1 ? 'pushed memory used' : 'pushed memories used', 'b'));
    out.push(tipRow(num(d.pushed), `${d.pushed === 1 ? 'push' : 'pushes'} in ${plural(d.prompts, 'prompt')}`, 'a'));
    return out;
  };
  const mark = (i) => {
    for (const rect of marks) {
      if (i < 0 || !geometry) rect.setAttribute('visibility', 'hidden');
      else {
        rect.setAttribute('x', geometry.l + i * geometry.band);
        rect.setAttribute('visibility', 'visible');
      }
    }
  };

  responsive(wrap, (width) => {
    clear(wrap);
    marks.length = 0;
    const m = { l: 40, r: 12, t: 18, b: 6 };
    const pw = width - m.l - m.r;
    const band = pw / days.length;
    const bw = Math.max(2, Math.min(24, band - 2));
    geometry = { l: m.l, band, pw };
    PANELS.forEach((panel, p) => {
      const last = p === PANELS.length - 1;
      const ph = 76;
      const height = m.t + ph + (last ? 26 : m.b);
      const totals = days.map((d) => panel.series.reduce((a, [key]) => a + d[key], 0));
      const { top, ticks } = scale(Math.max(...totals));
      const y = (v) => m.t + ph - (v / top) * ph;
      const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, width, height, 'aria-hidden': 'true' });
      for (const t of [0, ticks[ticks.length - 1]]) {
        svg.append(s('line', { class: t === 0 ? 'axis' : 'grid', x1: m.l, x2: width - m.r, y1: y(t), y2: y(t) }),
          s('text', { class: 'tick', x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end', text: num(t) }));
      }
      const highlight = s('rect', { class: 'band', x: m.l, y: m.t - 4, width: band, height: ph + 4, visibility: 'hidden' });
      svg.append(highlight);
      marks.push(highlight);
      const peak = totals.indexOf(Math.max(...totals));
      days.forEach((d, i) => {
        const x = m.l + i * band + (band - bw) / 2;
        let base = m.t + ph;
        const live = panel.series.filter(([key]) => d[key] > 0);
        live.forEach(([key, , cls], k) => {
          const hgt = Math.max(1, (d[key] / top) * ph - (k > 0 ? 2 : 0));
          const topY = base - hgt;
          svg.append(s('path', { class: `bar bar--${cls}`, d: column(x, topY, bw, hgt, k === live.length - 1) }));
          base = topY - 2;
        });
        if (i === peak && totals[i] > 0) {
          const anchor = i > days.length - 4 ? 'end' : i < 3 ? 'start' : 'middle';
          const lx = anchor === 'end' ? x + bw : anchor === 'start' ? x : x + bw / 2;
          svg.append(s('text', { class: 'value', x: lx, y: y(totals[i]) - 5, 'text-anchor': anchor, text: num(totals[i]) }));
        }
      });
      if (last) {
        const every = band * 7 < 52 ? 14 : 7;
        for (let i = days.length - 1; i >= 0; i -= every) {
          const anchor = i === days.length - 1 ? 'end' : 'middle';
          const x = i === days.length - 1 ? m.l + pw : m.l + (i + 0.5) * band;
          svg.append(s('text', { class: 'tick', x, y: m.t + ph + 18, 'text-anchor': anchor, text: day(days[i].day) }));
        }
      }
      const hit = s('rect', { class: 'hit', x: m.l, y: 0, width: pw, height });
      const index = (e) => {
        const box = svg.getBoundingClientRect();
        return Math.max(0, Math.min(days.length - 1, Math.floor((e.clientX - box.left - m.l) / band)));
      };
      hit.addEventListener('pointermove', (e) => { const i = index(e); mark(i); showTip(rows(i), e.clientX, e.clientY); });
      hit.addEventListener('pointerleave', () => { mark(-1); hideTip(); });
      svg.append(hit);
      wrap.append(h('div', { class: 'panel' },
        h('div', { class: 'panel-head' },
          h('span', { class: 'panel-title', text: panel.title }),
          panel.series.length > 1 ? h('span', { class: 'legend' }, panel.series.map(([, name, cls]) => h('span', { class: 'legend-item' }, h('span', { class: `key key--${cls}`, 'aria-hidden': 'true' }), name))) : null),
        svg));
    });
  });
  keyboard(wrap, days.length, (i) => {
    const box = wrap.getBoundingClientRect();
    return { rows: rows(i), x: box.left + (geometry ? geometry.l + (i + 0.5) * geometry.band : 0), y: box.top + 24 };
  }, mark);

  const table = dataTable(['Day', 'Moments', 'Facts', 'Recall uses', 'Push uses', 'Opened by id', 'Prompts', 'Pushes'],
    days.slice().reverse().map((d) => [day(d.day, { weekday: true }), num(d.moments), num(d.facts), num(d.recall), num(d.push_used), num(d.open), num(d.prompts), num(d.pushed)]),
    'Activity per day');
  return figure(`The last ${days.length} days`, 'per day', wrap, null, table);
}

function activitySummary(days) {
  const sum = (key) => days.reduce((a, d) => a + d[key], 0);
  return `Three bar charts over ${days.length} days: ${num(sum('moments'))} moments and ${num(sum('facts'))} facts made, `
    + `${num(sum('recall') + sum('push_used') + sum('open'))} uses, ${num(sum('pushed'))} pushes. Use the arrow keys to read each day, or open the table below.`;
}

// ---------- one memory's strength over time ----------

/**
 * Where this memory's strength has been since its last use and where it goes if nothing uses it again.
 * The past is the same fade the service computes (strength at the last use, halved every half-life);
 * the future is the API's `curve`.
 */
export function decayChart(memory, curve, coldBelow) {
  const sinceUse = Math.max(0, (Date.now() - (parseDate(memory.last_used) || new Date()).getTime()) / 86400000);
  const toCold = memory.days_to_cold;
  const horizon = Math.min(365, Math.max(30, Math.ceil(((toCold || 0) * 1.25) / 10) * 10));
  const back = Math.min(sinceUse, horizon * 0.6);
  const future = curve.filter((p) => p.day <= horizon);
  const at = (d) => {
    if (d <= 0) return memory.strength_at_use * 0.5 ** ((sinceUse + d) / memory.half_life);
    let a = future[0];
    for (const p of future) { if (p.day <= d) a = p; else return a.strength + ((p.strength - a.strength) * (d - a.day)) / (p.day - a.day); }
    return a.strength;
  };
  const plot = h('div', { class: 'plot', role: 'img', 'aria-label': decaySummary(memory, coldBelow) });
  let geo = null;
  const rows = (d) => [
    tipTitle(d === 0 ? 'Today' : d < 0 ? `${span(-d)} ago, ${day(addDays(d))}` : `In ${span(d)}, ${day(addDays(d))}`),
    tipRow(fmtStrength(at(d)), d > 0 ? 'if nothing uses it' : 'strength', 'a'),
  ];
  responsive(plot, (width) => {
    const height = 200;
    const m = { l: 34, r: 14, t: 14, b: 30 };
    const pw = width - m.l - m.r;
    const ph = height - m.t - m.b;
    const x = (d) => m.l + ((d + back) / (back + horizon)) * pw;
    const y = (v) => m.t + ph - v * ph;
    geo = { x, back, horizon, m, pw };
    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, width, height, 'aria-hidden': 'true' });
    for (const t of [0, 0.5, 1]) {
      svg.append(s('line', { class: t === 0 ? 'axis' : 'grid', x1: m.l, x2: width - m.r, y1: y(t), y2: y(t) }),
        s('text', { class: 'tick', x: m.l - 8, y: y(t) + 4, 'text-anchor': 'end', text: t === 0.5 ? '0.5' : String(t) }));
    }
    svg.append(s('line', { class: 'threshold', x1: m.l, x2: width - m.r, y1: y(coldBelow), y2: y(coldBelow) }),
      s('text', { class: 'note', x: m.l + 4, y: y(coldBelow) + 14, 'text-anchor': 'start', text: `cold below ${fmtStrength(coldBelow)}` }));
    const path = (from, to, step) => {
      const pts = [];
      for (let d = from; d < to; d += step) pts.push(d);
      pts.push(to);
      return pts.map((d, i) => `${i ? 'L' : 'M'}${x(d).toFixed(1)},${y(at(d)).toFixed(1)}`).join('');
    };
    if (back > 0.05) svg.append(s('path', { class: 'line', d: path(-back, 0, Math.max(0.25, back / 40)) }));
    svg.append(s('path', { class: 'line line--ahead', d: path(0, horizon, horizon / 80) }));
    const cross = s('line', { class: 'cross', x1: 0, x2: 0, y1: m.t, y2: m.t + ph, visibility: 'hidden' });
    svg.append(cross);
    geo.cross = cross;
    if (toCold != null && toCold > 0 && toCold <= horizon) {
      svg.append(s('circle', { class: 'dot dot--open', cx: x(toCold), cy: y(coldBelow), r: 4 }));
    }
    svg.append(s('circle', { class: 'dot', cx: x(0), cy: y(at(0)), r: 4.5 }));
    const todayAnchor = x(0) > width - 90 ? 'end' : 'start';
    svg.append(s('text', { class: 'value', x: x(0) + (todayAnchor === 'start' ? 9 : -9), y: Math.max(m.t + 10, y(at(0)) - 9), 'text-anchor': todayAnchor, text: `today ${fmtStrength(at(0))}` }));
    const xt = [[0, 'today']];
    if (back > 3 && x(0) - x(-back) > 70) xt.push([-back, back >= sinceUse - 0.01 ? 'last use' : `${span(back)} ago`]);
    xt.push([horizon, `in ${span(horizon)}`]);
    for (const [d, text] of xt) {
      svg.append(s('text', { class: 'tick', x: x(d), y: height - 8, 'text-anchor': d === horizon ? 'end' : d === -back ? 'start' : 'middle', text }));
    }
    const hit = s('rect', { class: 'hit', x: m.l, y: 0, width: pw, height });
    hit.addEventListener('pointermove', (e) => {
      const box = svg.getBoundingClientRect();
      const d = Math.round(((e.clientX - box.left - m.l) / pw) * (back + horizon) - back);
      const dd = Math.max(-Math.floor(back), Math.min(horizon, d));
      cross.setAttribute('x1', x(dd)); cross.setAttribute('x2', x(dd)); cross.setAttribute('visibility', 'visible');
      showTip(rows(dd), e.clientX, e.clientY);
    });
    hit.addEventListener('pointerleave', () => { cross.setAttribute('visibility', 'hidden'); hideTip(); });
    svg.append(hit);
    clear(plot).append(svg);
  });
  const steps = [];
  for (let d = -Math.floor(back); d <= horizon; d += d < 0 ? Math.max(1, Math.ceil(back / 4)) : Math.max(5, Math.round(horizon / 8 / 5) * 5)) {
    if (d > 0 && steps.length && steps[steps.length - 1] < 0) steps.push(0);
    steps.push(d);
  }
  if (!steps.includes(0)) steps.push(0);
  steps.sort((a, b) => a - b);
  keyboard(plot, steps.length, (i) => {
    const box = plot.getBoundingClientRect();
    const d = steps[i];
    if (geo && geo.cross) { geo.cross.setAttribute('x1', geo.x(d)); geo.cross.setAttribute('x2', geo.x(d)); geo.cross.setAttribute('visibility', 'visible'); }
    return { rows: rows(d), x: box.left + (geo ? geo.x(d) : 0), y: box.top + 30 };
  }, (i) => { if (i < 0 && geo && geo.cross) geo.cross.setAttribute('visibility', 'hidden'); });
  const table = dataTable(['When', 'Strength'],
    steps.map((d) => [d === 0 ? 'Today' : d < 0 ? `${span(-d)} ago` : `In ${span(d)}`, fmtStrength(at(d))]), 'Strength over time');
  const legend = h('div', { class: 'legend' },
    back > 0.05 ? h('span', { class: 'legend-item' }, h('span', { class: 'key key--line', 'aria-hidden': 'true' }), 'since its last use') : null,
    h('span', { class: 'legend-item' }, h('span', { class: 'key key--dash', 'aria-hidden': 'true' }), 'if nothing uses it again'));
  return figure('Strength over time', `halves every ${unit(memory.half_life, 'day')}`, plot, legend, table);
}

function decaySummary(memory, coldBelow) {
  const cold = memory.days_to_cold > 0 ? `It goes cold, below ${coldBelow}, in ${span(memory.days_to_cold)} if nothing uses it.` : 'It is already cold.';
  return `Line chart of this memory's strength, now ${fmtStrength(memory.strength)}, halving every ${unit(memory.half_life, 'day')}. ${cold}`;
}

// ---------- ranked bars (HTML, values at the tip) ----------

/** entries: [{label, value, href, title}], largest first. One hue: the names are not an order. */
export function rankedBars(entries, total) {
  const max = Math.max(1, ...entries.map((e) => e.value));
  return h('ul', { class: 'bars' }, entries.map((e) => h('li', null,
    h(e.href ? 'a' : 'span', { class: 'bars-row', href: e.href || null, title: e.title || null, 'data-row': e.href ? true : null },
      h('span', { class: 'bars-name', text: e.label }),
      h('span', { class: 'bars-track', 'aria-hidden': 'true' }, h('span', { class: 'bars-fill', vars: { '--w': `${Math.max(0.5, (e.value / max) * 100)}%` } })),
      h('span', { class: 'bars-value num', text: num(e.value) }),
      total ? h('span', { class: 'bars-share num quiet', text: e.value > 0 && e.value / total < 0.005 ? 'under 1%' : `${Math.round((e.value / total) * 100)}%` }) : null))));
}
