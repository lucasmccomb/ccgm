// Tests for how the widget follows a job's event stream. No DOM.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { streamStep } from './app-improve-widget.js';

const landed = { seq: 6, type: 'state', state: 'landed', terminal: true };

test('a new event is shown and moves the last seq', () => {
  assert.deepEqual(streamStep(-1, { seq: 1, type: 'state', state: 'queued', terminal: false }),
    { show: true, close: false, lastSeq: 1 });
});

test('a terminal event closes the stream', () => {
  assert.deepEqual(streamStep(5, landed), { show: true, close: true, lastSeq: 6 });
});

test('after Undo, the replayed terminal landed event neither shows nor closes the stream', () => {
  // Undo reconnects from the last seq shown; the daemon replays from the
  // start, and the stored landed event is still marked terminal.
  assert.deepEqual(streamStep(6, landed), { show: false, close: false, lastSeq: 6 });
  assert.deepEqual(streamStep(6, { seq: 7, type: 'undo', status: 'running', terminal: false }),
    { show: true, close: false, lastSeq: 7 });
  assert.deepEqual(streamStep(7, { seq: 8, type: 'undo', status: 'done', terminal: true }),
    { show: true, close: true, lastSeq: 8 });
});

test('an event without a seq is shown and leaves the last seq alone', () => {
  assert.deepEqual(streamStep(3, { type: 'state', state: 'failed', terminal: true }),
    { show: true, close: true, lastSeq: 3 });
});
