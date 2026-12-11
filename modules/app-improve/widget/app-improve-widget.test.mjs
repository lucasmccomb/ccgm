// Tests for the widget's pure helpers. No DOM: the helpers take plain objects.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  buildPayload, capBytes, cssSelector, safeRoute, pickedHtml, isAllowedLink, ringBuffer, renderEvent, isHotkey, hotkeyLabel,
  CAPS, SCREENSHOT_MAX_BYTES,
} from './app-improve-widget.js';

// A keydown event with only the named modifiers held.
function key(k, mods = {}, code = `Key${k.toUpperCase()}`) {
  return { key: k, code, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, ...mods };
}

test('isHotkey on macOS is Cmd+Shift+I only', () => {
  assert.equal(isHotkey(key('I', { metaKey: true, shiftKey: true }), 'macOS'), true);
  assert.equal(isHotkey(key('i', { metaKey: true, shiftKey: true }), 'MacIntel'), true);
  assert.equal(isHotkey(key('i', { metaKey: true, altKey: true }), 'macOS'), false); // DevTools on macOS
  assert.equal(isHotkey(key('I', { ctrlKey: true, shiftKey: true }), 'macOS'), false);
  assert.equal(isHotkey(key('I', { metaKey: true, shiftKey: true, altKey: true }), 'macOS'), false);
  assert.equal(isHotkey(key('j', { metaKey: true, shiftKey: true }), 'macOS'), false);
});

test('isHotkey elsewhere is Ctrl+Alt+I and never the DevTools Ctrl+Shift+I', () => {
  assert.equal(isHotkey(key('I', { ctrlKey: true, shiftKey: true }), 'Linux x86_64'), false);
  assert.equal(isHotkey(key('I', { ctrlKey: true, shiftKey: true }), 'Win32'), false);
  assert.equal(isHotkey(key('i', { ctrlKey: true, altKey: true }), 'Linux x86_64'), true);
  assert.equal(isHotkey(key('i', { ctrlKey: true, altKey: true }), 'Windows'), true);
  // A layout where Ctrl+Alt+I types another character still matches by code.
  assert.equal(isHotkey(key('ı', { ctrlKey: true, altKey: true }, 'KeyI'), 'Linux'), true);
  assert.equal(isHotkey(key('I', { metaKey: true, shiftKey: true }), 'Linux'), false);
  assert.equal(isHotkey(key('i', { ctrlKey: true, altKey: true, shiftKey: true }), 'Linux'), false);
  assert.equal(isHotkey(key('i', { ctrlKey: true, altKey: true }), ''), true);
});

test('hotkeyLabel names the shortcut for the platform', () => {
  assert.equal(hotkeyLabel('macOS'), 'Cmd+Shift+I');
  assert.equal(hotkeyLabel('Linux x86_64'), 'Ctrl+Alt+I');
});

const bytes = (s) => new TextEncoder().encode(s).length;

test('importing the widget in node registers nothing and throws nothing', () => {
  assert.equal(typeof globalThis.customElements, 'undefined');
});

test('capBytes leaves short strings alone', () => {
  assert.equal(capBytes('hello', 10), 'hello');
  assert.equal(capBytes(undefined, 10), '');
});

test('capBytes never splits a multi-byte character', () => {
  // 'é' is 2 bytes, '€' 3, the emoji 4 (a surrogate pair in UTF-16).
  const s = 'aé€😀b';
  assert.equal(capBytes(s, 1), 'a');
  assert.equal(capBytes(s, 2), 'a');
  assert.equal(capBytes(s, 3), 'aé');
  assert.equal(capBytes(s, 6), 'aé€');
  assert.equal(capBytes(s, 9), 'aé€');
  assert.equal(capBytes(s, 10), 'aé€😀');
  for (let n = 0; n < 12; n++) {
    const out = capBytes(s, n);
    assert.ok(bytes(out) <= n, `cap ${n}`);
    assert.ok(!out.includes('�'));
    assert.ok(s.startsWith(out));
  }
});

test('buildPayload caps every field at the daemon limits', () => {
  const p = buildPayload({
    text: 'é'.repeat(CAPS.text),
    route: '/x'.repeat(2000),
    selector: 'div'.repeat(1000),
    buildSha: 'a'.repeat(5000),
    domSubtree: '<p>'.repeat(10000),
    consoleErrors: 'e'.repeat(10000),
  });
  assert.equal(bytes(p.text), CAPS.text);
  assert.equal(bytes(p.route), CAPS.route);
  assert.equal(bytes(p.selector), CAPS.selector);
  assert.equal(bytes(p.buildSha), CAPS.buildSha);
  assert.equal(bytes(p.domSubtree), CAPS.domSubtree);
  assert.equal(bytes(p.consoleErrors), CAPS.consoleErrors);
});

test('buildPayload drops empty fields and never sends appId', () => {
  const p = buildPayload({ text: 'hi', route: '', selector: null, appId: 'other', screenshotPngBase64: null });
  assert.deepEqual(p, { text: 'hi' });
});

test('buildPayload keeps a screenshot at the cap and drops one over it', () => {
  const atCap = 'A'.repeat((SCREENSHOT_MAX_BYTES / 3) * 4); // decodes to exactly 5 MiB
  assert.equal(buildPayload({ text: 'x', screenshotPngBase64: atCap }).screenshotPngBase64, atCap);
  const over = atCap + 'AAAA';
  assert.equal('screenshotPngBase64' in buildPayload({ text: 'x', screenshotPngBase64: over }), false);
});

test('isAllowedLink accepts GitHub issue and PR URLs only', () => {
  assert.ok(isAllowedLink('https://github.com/example-org/example-app/pull/12'));
  assert.ok(isAllowedLink('https://github.com/example-org/example.app/issues/3'));
  for (const bad of [
    'javascript:alert(1)',
    'JAVASCRIPT:alert(1)//https://github.com/a/b/pull/1',
    'http://github.com/a/b/pull/1',
    'https://github.com.evil.example/a/b/pull/1',
    'https://evil.example/github.com/a/b/pull/1',
    'https://github.com@evil.example/a/b/pull/1',
    'https://github.com/a/b/pull/1#frag',
    'https://github.com/a/b/pull/1?x=1',
    'https://github.com/a/b/commits/1',
    'https://github.com/a/b/pull/1\n',
    'https://github.com/a/b/pull/',
    '',
    null,
    undefined,
  ]) {
    assert.equal(isAllowedLink(bad), false, String(bad));
  }
});

test('ringBuffer keeps the newest lines within the byte cap', () => {
  const ring = ringBuffer(20);
  ring.push('first line');
  ring.push('second');
  ring.push('third');
  assert.ok(bytes(ring.text()) <= 20);
  assert.equal(ring.text(), 'second\nthird');
  ring.push('x'.repeat(100));
  assert.ok(bytes(ring.text()) <= 20);
  ring.clear();
  assert.equal(ring.text(), '');
});

test('ringBuffer stays within 4 KiB under many errors', () => {
  const ring = ringBuffer(CAPS.consoleErrors);
  for (let i = 0; i < 1000; i++) ring.push(`Error ${i}: something € failed`);
  assert.ok(bytes(ring.text()) <= CAPS.consoleErrors);
  assert.match(ring.text(), /Error 999/);
});

// A fake element tree: tagName, id, parentElement, children.
function el(tagName, id, children = []) {
  const node = { tagName: tagName.toUpperCase(), id: id || '', children, parentElement: null };
  for (const child of children) child.parentElement = node;
  return node;
}

test('cssSelector stops at the nearest plain id', () => {
  const target = el('span');
  el('div', 'main', [el('p'), el('p', '', [target])]);
  assert.equal(cssSelector(target), '#main > p:nth-of-type(2) > span');
});

test('cssSelector walks to body and numbers same-tag siblings only', () => {
  const li2 = el('li');
  const ul = el('ul', '', [el('li'), li2, el('li')]);
  const body = el('body', '', [el('header'), ul]);
  el('html', '', [body]);
  assert.equal(cssSelector(li2), 'body > ul > li:nth-of-type(2)');
});

test('cssSelector skips ids that are not plain identifiers', () => {
  const target = el('a', '1"] , *');
  el('body', '', [target]);
  assert.equal(cssSelector(target), 'body > a');
});

// A fake node that records how it was written to.
function fakeNode() {
  const node = { writes: [], hidden: true, href: '' };
  Object.defineProperty(node, 'textContent', {
    set(v) { node.writes.push(['textContent', v]); node.text = v; },
    get() { return node.text; },
  });
  Object.defineProperty(node, 'innerHTML', {
    set(v) { node.writes.push(['innerHTML', v]); },
  });
  return node;
}

test('daemon text with markup is rendered as text, never as HTML', () => {
  const view = { status: fakeNode(), link: fakeNode(), undo: fakeNode() };
  const xss = '<img src=x onerror=alert(1)>';
  renderEvent(view, { seq: 1, type: 'state', state: 'failed', message: xss, terminal: true });
  assert.deepEqual(view.status.writes, [['textContent', `failed: ${xss}`]]);
  assert.ok(!view.link.writes.some(([kind]) => kind === 'innerHTML'));
  assert.equal(view.link.hidden, true);
  assert.equal(view.undo.hidden, true);
});

test('a landed event shows an allowed PR link and the Undo button', () => {
  const view = { status: fakeNode(), link: fakeNode(), undo: fakeNode() };
  const url = 'https://github.com/example-org/example-app/pull/7';
  renderEvent(view, { type: 'state', state: 'landed', message: 'Landed', prUrl: url, terminal: true });
  assert.equal(view.link.href, url);
  assert.deepEqual(view.link.writes, [['textContent', url]]);
  assert.equal(view.link.hidden, false);
  assert.equal(view.undo.hidden, false);
});

test('a landed event with a disallowed link shows no link', () => {
  const view = { status: fakeNode(), link: fakeNode(), undo: fakeNode() };
  renderEvent(view, { type: 'state', state: 'landed', message: 'Landed', prUrl: 'javascript:alert(1)', terminal: true });
  assert.equal(view.link.href, '');
  assert.equal(view.link.hidden, true);
});

test('undo events render their status and hide the Undo button', () => {
  const view = { status: fakeNode(), link: fakeNode(), undo: fakeNode() };
  view.undo.hidden = false;
  renderEvent(view, { type: 'undo', status: 'failed', message: 'conflicts with a later request', terminal: true });
  assert.equal(view.status.text, 'undo failed: conflicts with a later request');
  assert.equal(view.undo.hidden, true);
});

test('safeRoute masks every query value and keeps the names', () => {
  assert.equal(safeRoute('/cb', '?code=abc&state=x'), '/cb?code=…&state=…');
  assert.equal(safeRoute('/login', '?token=' + 'eyJ' + 'a'.repeat(40)), '/login?token=…');
});

test('safeRoute drops the fragment', () => {
  assert.equal(safeRoute('/cb', '?code=abc#access_token=secret'), '/cb?code=…');
  assert.equal(safeRoute('/cb', '#access_token=secret'), '/cb');
});

test('safeRoute returns the pathname alone for an empty query', () => {
  assert.equal(safeRoute('/settings', ''), '/settings');
  assert.equal(safeRoute('/settings', '?'), '/settings');
  assert.equal(safeRoute('/settings', undefined), '/settings');
});

test('safeRoute keeps repeated keys', () => {
  assert.equal(safeRoute('/s', '?tag=a&tag=b&flag'), '/s?tag=…&tag=…&flag=…');
});

test('safeRoute masks keys outside the safe key shape', () => {
  assert.equal(safeRoute('/s', '?a%20b=1&x%26y=2&caf%C3%A9=3'), '/s?…=…&…=…&…=…');
  assert.equal(safeRoute('/s', '?a+b=1'), '/s?…=…');
});

test('safeRoute keeps and encodes keys with brackets, dots and dashes', () => {
  assert.equal(safeRoute('/s', '?filter[tag]=x&a.b-c_d=1'), '/s?filter%5Btag%5D=…&a.b-c_d=…');
});

test('safeRoute masks a token used as a key', () => {
  const jwt = 'eyJhbGciOiJIUzI1NiJ9' + '.' + 'eyJzdWIiOiIxIn0' + '.' + 'c2lnbmF0dXJlc2ln';
  assert.equal(safeRoute('/cb', '?' + jwt), '/cb?…=…');
  assert.equal(safeRoute('/cb', '?' + 'k'.repeat(33) + '=1&' + 'k'.repeat(32) + '=2'), '/cb?…=…&' + 'k'.repeat(32) + '=…');
});

test('safeRoute keeps a normal key', () => {
  assert.equal(safeRoute('/list', '?page=3'), '/list?page=…');
});

// Shared with tests/test_redact.py: both tables must stay identical.
const UUID = '123e4567-e89b-12d3-a456-426614174000';
const SHARED_ROUTES = [
  ['/share/' + 'a1b2c3d4e5f6g7h8i9j0k1', '/share/…'],
  ['/share/' + UUID, '/share/…'],
  ['/files/' + '0123456789abcdef0123456789abcdef', '/files/…'],
  ['/files/' + 'deadbeef'.repeat(3), '/files/…'],
  ['/u/42/orders/7', '/u/42/orders/7'],
  ['/docs/terms-and-conditions-of-service', '/docs/terms-and-conditions-of-service'],
  ['/a/abc123def456', '/a/abc123def456'],
  ['/share/a1b2c3d4e5f6g7h8i9j/edit', '/share/a1b2c3d4e5f6g7h8i9j/edit'],
  ['/share/a1b2c3d4e5f6g7h8i9j0/edit?x=1', '/share/…/edit?x=…'],
  ['/x/' + 'a1'.repeat(10) + '/y/' + 'b2'.repeat(10), '/x/…/y/…'],
  ['/', '/'],
];

for (const [route, masked] of SHARED_ROUTES) {
  test(`safeRoute masks random path segments: ${route.slice(0, 40)}`, () => {
    const i = route.indexOf('?');
    assert.equal(i < 0 ? safeRoute(route, '') : safeRoute(route.slice(0, i), route.slice(i)), masked);
  });
}

// A fake element: just enough of the DOM for pickedHtml().
function fakeEl(tag, attrs = {}, children = []) {
  const el = {
    tagName: tag.toUpperCase(),
    attrs: { ...attrs },
    children,
    getAttribute: (k) => (k in el.attrs ? el.attrs[k] : null),
    setAttribute: (k, v) => { el.attrs[k] = v; },
    querySelectorAll: () => children.flatMap((c) => [c, ...c.querySelectorAll('input')]).filter((c) => c.tagName === 'INPUT'),
    cloneNode: () => fakeEl(tag, el.attrs, children.map((c) => c.cloneNode())),
    get outerHTML() {
      const a = Object.entries(el.attrs).map(([k, v]) => ` ${k}="${v}"`).join('');
      return `<${tag}${a}>${children.map((c) => c.outerHTML).join('')}</${tag}>`;
    },
  };
  return el;
}

test('pickedHtml clears password and hidden input values, keeps others, leaves the original', () => {
  const pw = fakeEl('input', { type: 'password', value: 'hunter2' });
  const hid = fakeEl('input', { value: 'csrf-123', type: 'HIDDEN' });
  const txt = fakeEl('input', { type: 'text', value: 'hello' });
  const form = fakeEl('form', {}, [pw, hid, txt]);
  const html = pickedHtml(form);
  assert.ok(!html.includes('hunter2'));
  assert.ok(!html.includes('csrf-123'));
  assert.ok(html.includes('value="hello"'));
  assert.equal(pw.attrs.value, 'hunter2');
});

test('pickedHtml clears the value when the picked element is itself a password input', () => {
  assert.ok(!pickedHtml(fakeEl('input', { type: 'password', value: 'secret-pw' })).includes('secret-pw'));
});
