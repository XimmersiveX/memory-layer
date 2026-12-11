// A decision with a second step: the choice buttons, then what will happen written out, an optional note, and a
// confirm. Nothing is sent until the confirm. The reason a refusal came back is shown in place.

import { h, fill } from './util.js';

/**
 * choices: [{label, primary, sentence, run(note) -> Promise<{message}>}]; onDone(message, choice) after a success.
 */
export function actionBar({ choices, onDone }) {
  const root = h('div', { class: 'act' });
  const idle = () => fill(root, h('div', { class: 'act-row' }, choices.map((c) => h('button', {
    type: 'button', class: `btn${c.primary ? ' btn--primary' : ''}`, text: c.label, onclick: () => confirm(c),
  }))));
  const confirm = (c) => {
    const note = h('input', { type: 'text', class: 'input', maxlength: 500, placeholder: 'A note, if you want one', 'aria-label': 'Note' });
    const status = h('p', { class: 'act-status', role: 'alert' });
    const go = h('button', { type: 'button', class: 'btn btn--primary', text: `Confirm: ${c.label.toLowerCase()}` });
    go.addEventListener('click', async () => {
      go.disabled = true;
      go.setAttribute('aria-busy', 'true');
      status.textContent = '';
      try {
        const res = await c.run(note.value.trim());
        onDone(res.message, c);
      } catch (err) {
        go.disabled = false;
        go.removeAttribute('aria-busy');
        status.textContent = err.message;
      }
    });
    fill(root, h('div', { class: 'act-confirm' },
      h('p', { class: 'act-sentence', text: c.sentence }), note,
      h('div', { class: 'act-row' }, go, h('button', { type: 'button', class: 'btn btn--quiet', text: 'Cancel', onclick: idle })),
      status));
    note.focus();
  };
  idle();
  return root;
}
