import { message } from './message.js';

const el = document.getElementById('message');
el.textContent = message;

// Accept updates to message.js in place, so a change shows without a reload.
if (import.meta.hot) {
  import.meta.hot.accept('./message.js', (mod) => {
    if (mod) el.textContent = mod.message;
  });
}
