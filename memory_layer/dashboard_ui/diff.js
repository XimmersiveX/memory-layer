// A word-level diff of two short texts ("was X, now Y"), as DOM nodes. Longest common subsequence over
// words; texts too long for that are shown whole, unmarked.

import { h } from './util.js';

const LIMIT = 600; // words per side

function words(text) {
  return text.split(/(\s+)/).filter((t) => t !== '');
}

/** Returns {was: [nodes], now: [nodes], changed: boolean}. Removed words are <del>, added ones <ins>. */
export function wordDiff(before, after) {
  const a = words(before || '');
  const b = words(after || '');
  if (a.length > LIMIT || b.length > LIMIT) {
    return { was: [document.createTextNode(before)], now: [document.createTextNode(after)], changed: before !== after };
  }
  const n = a.length;
  const m = b.length;
  const w = m + 1;
  const table = new Uint16Array((n + 1) * w);
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i * w + j] = a[i] === b[j] ? table[(i + 1) * w + j + 1] + 1 : Math.max(table[(i + 1) * w + j], table[i * w + j + 1]);
    }
  }
  const was = [];
  const now = [];
  const push = (list, text, tag) => {
    const last = list[list.length - 1];
    if (last && last.tag === tag) last.text += text;
    else list.push({ tag, text });
  };
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) { push(was, a[i], ''); push(now, b[j], ''); i++; j++; }
    else if (table[(i + 1) * w + j] >= table[i * w + j + 1]) { push(was, a[i], 'del'); i++; }
    else { push(now, b[j], 'ins'); j++; }
  }
  while (i < n) push(was, a[i++], 'del');
  while (j < m) push(now, b[j++], 'ins');
  // A lone space between two changed runs reads better as part of the change.
  const tidy = (list) => list.map((part) => (part.tag ? h(part.tag, { text: part.text }) : document.createTextNode(part.text)));
  return { was: tidy(was), now: tidy(now), changed: was.some((p) => p.tag) || now.some((p) => p.tag) };
}
