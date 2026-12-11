// <app-improve>: the "Improve this app" box for a Vite dev page.
//
// Served by app-improve.vite.js at /__app-improve/widget.js, outside Vite's
// module graph, so it never enters a production bundle. The pure helpers are
// named exports so `node --test` can check them without a DOM.
//
// Every string that comes from the daemon or the agent is rendered with
// textContent. The only innerHTML in this file is the fixed template below.

const API = '/__app-improve';
const HISTORY_KEY = 'app-improve:history';
const HISTORY_MAX = 10;

// Field caps match the daemon's intake limits (pipeline.py).
export const CAPS = {
  text: 8 * 1024,
  route: 1024,
  selector: 1024,
  buildSha: 1024,
  domSubtree: 16 * 1024,
  consoleErrors: 4 * 1024,
};
export const SCREENSHOT_MAX_BYTES = 5 * 1024 * 1024;

const encoder = new TextEncoder();

// Cut a string to at most maxBytes of UTF-8 without splitting a character.
// encodeInto writes whole characters only, and `read` counts the UTF-16
// units it consumed, so the slice never ends mid-surrogate.
export function capBytes(value, maxBytes) {
  const str = String(value ?? '');
  if (str.length * 3 <= maxBytes) return str;
  const { read } = encoder.encodeInto(str, new Uint8Array(maxBytes));
  return str.slice(0, read);
}

// A query key kept as-is; any other key may itself be a token (`?eyJhbGciOi…`).
const SAFE_QUERY_KEY = /^[A-Za-z0-9_.\-[\]]{1,32}$/;

// The route to send: the pathname plus the safe query names, every value and
// every other key replaced by `…`, no fragment. Query strings carry OAuth
// codes, magic-link tokens and session ids, and the route ends up in a GitHub
// issue. Same output as redact.py's mask_query().
export function safeRoute(pathname, search) {
  pathname = String(pathname).split('/').map(maskSegment).join('/');
  const query = String(search ?? '').split('#')[0];
  const names = [...new URLSearchParams(query).keys()];
  if (names.length === 0) return pathname;
  const shown = names.map((k) => (SAFE_QUERY_KEY.test(k) ? encodeURIComponent(k) : '…'));
  return `${pathname}?${shown.map((k) => `${k}=…`).join('&')}`;
}

// `…` for a path segment of 20+ characters that looks random: a UUID, a hex
// string, or letters mixed with digits. Same rule as redact.py's _mask_segment().
const UUID_SEGMENT = /^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$/;
const HEX_SEGMENT = /^[0-9A-Fa-f]{20,}$/;
function maskSegment(seg) {
  if ([...seg].length < 20) return seg;
  if (UUID_SEGMENT.test(seg) || HEX_SEGMENT.test(seg) || (/[A-Za-z]/.test(seg) && /[0-9]/.test(seg))) return '…';
  return seg;
}

// The picked element's HTML with the value of every password and hidden
// input blanked, on a clone so the page keeps its values. The daemon masks
// them again in redact.py.
export function pickedHtml(el) {
  const clone = el.cloneNode(true);
  for (const input of [clone, ...clone.querySelectorAll('input')]) {
    if (String(input.tagName).toUpperCase() !== 'INPUT') continue;
    const type = String(input.getAttribute('type') ?? '').trim().toLowerCase();
    if ((type === 'password' || type === 'hidden') && input.getAttribute('value') !== null) {
      input.setAttribute('value', '');
    }
  }
  return clone.outerHTML;
}

function base64DecodedLength(b64) {
  const padding = b64.endsWith('==') ? 2 : b64.endsWith('=') ? 1 : 0;
  return Math.floor((b64.length * 3) / 4) - padding;
}

// The POST body. Caps every field, drops empty ones and never sends appId
// (the dev server adds it). A screenshot over the cap is dropped, since a
// cut PNG is useless.
export function buildPayload(fields) {
  const payload = { text: capBytes(fields.text, CAPS.text) };
  for (const key of ['route', 'selector', 'buildSha', 'domSubtree', 'consoleErrors']) {
    const value = fields[key];
    if (value !== undefined && value !== null && String(value) !== '') {
      payload[key] = capBytes(value, CAPS[key]);
    }
  }
  const shot = fields.screenshotPngBase64;
  if (typeof shot === 'string' && shot && base64DecodedLength(shot) <= SCREENSHOT_MAX_BYTES) {
    payload.screenshotPngBase64 = shot;
  }
  return payload;
}

const LINK_RE = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/(issues|pull)\/\d+$/;

export function isAllowedLink(url) {
  return typeof url === 'string' && LINK_RE.test(url);
}

// A byte-capped log of recent lines; the oldest lines go first.
export function ringBuffer(maxBytes) {
  const lines = [];
  let size = 0;
  const bytes = (s) => encoder.encode(s).length + 1; // +1 for the joining newline
  return {
    push(line) {
      const entry = capBytes(line, maxBytes - 1);
      lines.push(entry);
      size += bytes(entry);
      while (size > maxBytes && lines.length) size -= bytes(lines.shift());
    },
    text() {
      return lines.join('\n');
    },
    clear() {
      lines.length = 0;
      size = 0;
    },
  };
}

const SIMPLE_ID_RE = /^[A-Za-z][A-Za-z0-9_-]*$/;

// A CSS selector for an element: the nearest ancestor with a plain id, then
// tag names with :nth-of-type where siblings share a tag. Takes any object
// with tagName, id, parentElement and children, so tests need no DOM.
export function cssSelector(el) {
  const parts = [];
  let node = el;
  while (node && node.tagName) {
    const tag = String(node.tagName).toLowerCase();
    if (node.id && SIMPLE_ID_RE.test(node.id)) {
      parts.unshift(`#${node.id}`);
      break;
    }
    if (tag === 'html' || tag === 'body') {
      parts.unshift(tag);
      break;
    }
    let part = tag;
    const parent = node.parentElement;
    if (parent && parent.children) {
      const same = Array.from(parent.children).filter((c) => String(c.tagName).toLowerCase() === tag);
      if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`;
    }
    parts.unshift(part);
    node = parent;
  }
  return parts.join(' > ');
}

const isMac = (platform) => /mac/i.test(String(platform || ''));

// Cmd+Shift+I on macOS; Ctrl+Alt+I elsewhere, because Ctrl+Shift+I opens
// DevTools there and the widget must never swallow it. Matching by code too
// keeps Ctrl+Alt+I working on layouts where it types another character.
export function isHotkey(event, platform) {
  const isI = event.code === 'KeyI' || String(event.key).toLowerCase() === 'i';
  if (!isI) return false;
  if (isMac(platform)) return event.metaKey && event.shiftKey && !event.altKey && !event.ctrlKey;
  return event.ctrlKey && event.altKey && !event.shiftKey && !event.metaKey;
}

export function hotkeyLabel(platform) {
  return isMac(platform) ? 'Cmd+Shift+I' : 'Ctrl+Alt+I';
}

function currentPlatform() {
  return (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '';
}

// Show one daemon event. `view` holds the status, link and undo nodes.
// Daemon text only ever goes through textContent.
export function renderEvent(view, ev) {
  const label = ev.type === 'undo' ? `undo ${ev.status || ''}`.trim() : ev.state || '';
  view.status.textContent = ev.message ? `${label}: ${ev.message}` : label;
  const url = ev.prUrl || ev.issueUrl;
  if (ev.state === 'landed' && isAllowedLink(url)) {
    view.link.href = url;
    view.link.textContent = url;
    view.link.hidden = false;
  } else if (ev.type !== 'undo') {
    view.link.hidden = true;
  }
  view.undo.hidden = !(ev.type === 'state' && ev.state === 'landed');
}

// One step of following a job's stream, given the last seq already shown.
// Every connection replays the job's events from the start, so events at or
// below lastSeq are skipped. That includes the stored terminal `landed`
// event when Undo reconnects, which must not close the new stream.
export function streamStep(lastSeq, ev) {
  if (typeof ev.seq === 'number' && ev.seq <= lastSeq) return { show: false, close: false, lastSeq };
  const next = typeof ev.seq === 'number' ? ev.seq : lastSeq;
  return { show: true, close: Boolean(ev.terminal), lastSeq: next };
}

function describe(arg) {
  if (arg instanceof Error) return arg.stack || `${arg.name}: ${arg.message}`;
  if (typeof arg === 'string') return arg;
  try {
    return JSON.stringify(arg);
  } catch {
    return String(arg);
  }
}

function buildSha() {
  const fromEnv = import.meta.env?.VITE_BUILD_SHA;
  if (fromEnv) return String(fromEnv);
  const meta = typeof document !== 'undefined' && document.querySelector('meta[name="build-sha"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

function loadHistory() {
  try {
    const list = JSON.parse(sessionStorage.getItem(HISTORY_KEY) || '[]');
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

function saveHistory(list) {
  try {
    sessionStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, HISTORY_MAX)));
  } catch {
    // Storage full or blocked: history is a convenience, not a requirement.
  }
}

// Fixed markup with no dynamic data in it.
const TEMPLATE = `
<style>
  :host { all: initial; }
  .fab { position: fixed; right: 16px; bottom: 16px; z-index: 2147483646; width: 40px; height: 40px;
    border-radius: 50%; border: 1px solid #888; background: #222; color: #fff; font: 20px/1 system-ui, sans-serif;
    cursor: pointer; }
  .fab:focus-visible, button:focus-visible, textarea:focus-visible { outline: 2px solid #4c9ffe; outline-offset: 2px; }
  .panel { position: fixed; right: 16px; bottom: 64px; z-index: 2147483647; width: 340px; max-height: 70vh; overflow: auto;
    background: #1b1b1b; color: #eee; border: 1px solid #555; border-radius: 8px; padding: 12px;
    font: 13px/1.4 system-ui, sans-serif; box-shadow: 0 6px 24px rgba(0,0,0,.4); }
  .panel[hidden], [hidden] { display: none !important; }
  textarea { box-sizing: border-box; width: 100%; min-height: 80px; background: #111; color: #eee; border: 1px solid #555;
    border-radius: 4px; padding: 6px; font: inherit; resize: vertical; }
  .row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  button { background: #333; color: #eee; border: 1px solid #666; border-radius: 4px; padding: 4px 8px; font: inherit; cursor: pointer; }
  button[aria-pressed="true"] { background: #4c4c9f; }
  .submit { background: #2d6cdf; border-color: #2d6cdf; }
  .note, .status { margin-top: 8px; word-break: break-word; }
  .note { color: #aaa; }
  a { color: #8ab4ff; word-break: break-all; }
  ul { margin: 8px 0 0; padding-left: 16px; color: #aaa; }
  .highlight { position: fixed; z-index: 2147483645; pointer-events: none; border: 2px solid #4c9ffe;
    background: rgba(76,159,254,.12); }
</style>
<button class="fab" type="button" aria-label="Improve this app" aria-expanded="false">&#x2726;</button>
<div class="panel" role="dialog" aria-label="Improve this app" hidden>
  <textarea aria-label="What should change?" placeholder="What should change?"></textarea>
  <div class="row">
    <button class="dictate" type="button" aria-pressed="false" hidden>Dictate</button>
    <button class="pick" type="button" aria-pressed="false">Pick element</button>
    <button class="shot" type="button">Attach screenshot</button>
    <button class="submit" type="button">Submit</button>
  </div>
  <div class="note" aria-live="polite"></div>
  <div class="status" aria-live="polite"></div>
  <a class="link" target="_blank" rel="noopener noreferrer" hidden></a>
  <div class="row"><button class="undo" type="button" hidden>Undo</button></div>
  <ul class="history" aria-label="Requests from this tab"></ul>
</div>
<div class="highlight" hidden></div>
`;

function defineElement() {
  class AppImprove extends HTMLElement {
    constructor() {
      super();
      this.consoleLog = ringBuffer(CAPS.consoleErrors);
      this.picked = null; // { selector, domSubtree }
      this.screenshot = null;
      this.current = null; // { id, lastSeq }
      this.source = null;
      this.recognition = null;
      this.cleanups = [];
      this.pickCleanup = null;
    }

    connectedCallback() {
      if (this.shadowRoot) return;
      const root = this.attachShadow({ mode: 'open' });
      root.innerHTML = TEMPLATE;
      const $ = (sel) => root.querySelector(sel);
      this.ui = {
        fab: $('.fab'), panel: $('.panel'), text: $('textarea'), dictate: $('.dictate'), pick: $('.pick'),
        shot: $('.shot'), submit: $('.submit'), note: $('.note'), status: $('.status'), link: $('.link'),
        undo: $('.undo'), history: $('.history'), highlight: $('.highlight'),
      };
      this.ui.fab.addEventListener('click', () => this.toggle());
      this.ui.pick.addEventListener('click', () => (this.pickCleanup ? this.stopPick() : this.startPick()));
      this.ui.shot.addEventListener('click', () => this.attachScreenshot());
      this.ui.submit.addEventListener('click', () => this.submit());
      this.ui.undo.addEventListener('click', () => this.undo());
      this.ui.panel.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !this.pickCleanup) this.toggle(false);
      });
      this.setupDictation();
      const platform = currentPlatform();
      const label = `Improve this app (${hotkeyLabel(platform)})`;
      this.ui.fab.setAttribute('aria-label', label);
      this.ui.fab.setAttribute('title', label);
      this.listen(window, 'keydown', (e) => {
        if (isHotkey(e, platform)) {
          e.preventDefault();
          this.toggle();
        }
      });
      this.captureConsole();
      this.renderHistory();
    }

    disconnectedCallback() {
      this.stopPick();
      this.closeStream();
      if (this.recognition) this.recognition.abort();
      for (const undo of this.cleanups.splice(0)) undo();
    }

    listen(target, type, fn, opts) {
      target.addEventListener(type, fn, opts);
      this.cleanups.push(() => target.removeEventListener(type, fn, opts));
    }

    toggle(open = this.ui.panel.hidden) {
      this.ui.panel.hidden = !open;
      this.ui.fab.setAttribute('aria-expanded', String(open));
      if (open) this.ui.text.focus();
      else this.stopPick();
    }

    note(message) {
      this.ui.note.textContent = message;
    }

    // --- console errors ---

    captureConsole() {
      const log = this.consoleLog;
      const original = console.error;
      const wrapped = function (...args) {
        try {
          log.push(args.map(describe).join(' '));
        } catch {
          // never let capture break the page's own logging
        }
        return original.apply(this, args);
      };
      console.error = wrapped;
      this.cleanups.push(() => {
        if (console.error === wrapped) console.error = original;
      });
      this.listen(window, 'error', (e) => log.push(e.error ? describe(e.error) : String(e.message)));
      this.listen(window, 'unhandledrejection', (e) => log.push(`Unhandled rejection: ${describe(e.reason)}`));
    }

    // --- dictation ---

    setupDictation() {
      const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Recognition) return;
      const button = this.ui.dictate;
      button.hidden = false;
      button.addEventListener('click', () => {
        if (this.recognition) {
          this.recognition.stop();
          return;
        }
        const rec = new Recognition();
        rec.interimResults = false;
        rec.continuous = true;
        rec.lang = document.documentElement.lang || navigator.language || 'en-US';
        rec.onresult = (e) => {
          for (let i = e.resultIndex; i < e.results.length; i++) {
            if (!e.results[i].isFinal) continue;
            const spoken = e.results[i][0].transcript.trim();
            const current = this.ui.text.value;
            this.ui.text.value = current ? `${current} ${spoken}` : spoken;
          }
        };
        rec.onerror = (e) => this.note(`Dictation stopped: ${e.error}`);
        rec.onend = () => {
          this.recognition = null;
          button.setAttribute('aria-pressed', 'false');
        };
        this.recognition = rec;
        button.setAttribute('aria-pressed', 'true');
        try {
          rec.start();
        } catch (err) {
          rec.onend();
          this.note(`Dictation unavailable: ${err.message}`);
        }
      });
    }

    // --- pick element ---

    startPick() {
      const isOwn = (e) => e.composedPath().includes(this);
      const highlight = this.ui.highlight;
      const over = (e) => {
        if (isOwn(e)) return;
        const r = e.target.getBoundingClientRect();
        Object.assign(highlight.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px` });
        highlight.hidden = false;
      };
      const click = (e) => {
        if (isOwn(e)) return;
        e.preventDefault();
        e.stopPropagation();
        const el = e.target;
        this.picked = { selector: cssSelector(el), domSubtree: capBytes(pickedHtml(el), CAPS.domSubtree) };
        this.stopPick();
        this.note(`Picked ${this.picked.selector}`);
      };
      const key = (e) => {
        if (e.key !== 'Escape') return;
        e.preventDefault();
        e.stopPropagation();
        this.stopPick();
        this.note('Pick cancelled');
      };
      const opts = { capture: true };
      document.addEventListener('mouseover', over, opts);
      document.addEventListener('click', click, opts);
      document.addEventListener('keydown', key, opts);
      this.pickCleanup = () => {
        document.removeEventListener('mouseover', over, opts);
        document.removeEventListener('click', click, opts);
        document.removeEventListener('keydown', key, opts);
        highlight.hidden = true;
      };
      this.ui.pick.setAttribute('aria-pressed', 'true');
      this.note('Click an element to pick it; Escape cancels');
    }

    stopPick() {
      if (!this.pickCleanup) return;
      this.pickCleanup();
      this.pickCleanup = null;
      this.ui.pick.setAttribute('aria-pressed', 'false');
    }

    // --- screenshot: one frame of this tab, only on the owner's click ---

    async attachScreenshot() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
        this.note('Screen capture is not available in this browser');
        return;
      }
      let stream;
      try {
        stream = await navigator.mediaDevices.getDisplayMedia({ preferCurrentTab: true, video: true });
        const video = document.createElement('video');
        video.muted = true;
        video.playsInline = true;
        video.srcObject = stream;
        await video.play();
        const canvas = document.createElement('canvas');
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext('2d').drawImage(video, 0, 0);
        video.srcObject = null;
        const b64 = canvas.toDataURL('image/png').split(',')[1] || '';
        if (!b64 || base64DecodedLength(b64) > SCREENSHOT_MAX_BYTES) {
          this.screenshot = null;
          this.note('Screenshot is larger than 5 MiB; not attached');
        } else {
          this.screenshot = b64;
          this.note('Screenshot attached');
        }
      } catch (err) {
        this.note(`No screenshot: ${err.message}`);
      } finally {
        if (stream) for (const track of stream.getTracks()) track.stop();
      }
    }

    // --- submit and follow ---

    async submit() {
      const text = this.ui.text.value.trim();
      if (!text) {
        this.note('Type or say what should change');
        return;
      }
      const payload = buildPayload({
        text,
        route: safeRoute(location.pathname, location.search),
        selector: this.picked && this.picked.selector,
        domSubtree: this.picked && this.picked.domSubtree,
        consoleErrors: this.consoleLog.text(),
        screenshotPngBase64: this.screenshot,
        buildSha: buildSha(),
      });
      this.ui.submit.disabled = true;
      try {
        const res = await fetch(`${API}/requests`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok || typeof body.id !== 'string') {
          this.ui.status.textContent = `Not sent: ${body.error || `HTTP ${res.status}`}`;
          return;
        }
        this.ui.text.value = '';
        this.picked = null;
        this.screenshot = null;
        this.note('');
        this.remember({ id: body.id, text: capBytes(text, 200), state: 'queued' });
        this.follow(body.id);
      } catch (err) {
        this.ui.status.textContent = `Not sent: ${err.message}`;
      } finally {
        this.ui.submit.disabled = false;
      }
    }

    follow(id, lastSeq = -1) {
      this.closeStream();
      this.current = { id, lastSeq };
      this.ui.link.hidden = true;
      this.ui.undo.hidden = true;
      const source = new EventSource(`${API}/requests/${encodeURIComponent(id)}/events`);
      this.source = source;
      const onEvent = (e) => {
        let ev;
        try {
          ev = JSON.parse(e.data);
        } catch {
          return;
        }
        const step = streamStep(this.current.lastSeq, ev);
        if (!step.show) return;
        this.current.lastSeq = step.lastSeq;
        renderEvent(this.ui, ev);
        const entry = { id, state: ev.type === 'undo' ? `undo ${ev.status}` : ev.state };
        if (isAllowedLink(ev.prUrl)) entry.prUrl = ev.prUrl;
        this.remember(entry);
        if (step.close) this.closeStream();
      };
      source.addEventListener('state', onEvent);
      source.addEventListener('undo', onEvent);
      source.onerror = () => {
        if (source.readyState === EventSource.CLOSED) {
          this.ui.status.textContent = 'Lost the connection to the app-improve daemon';
          this.closeStream();
        }
      };
    }

    closeStream() {
      if (this.source) this.source.close();
      this.source = null;
    }

    async undo() {
      if (!this.current) return;
      const { id, lastSeq } = this.current;
      this.ui.undo.disabled = true;
      try {
        const res = await fetch(`${API}/requests/${encodeURIComponent(id)}/undo`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: '{}',
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
          this.ui.status.textContent = `Undo refused: ${body.error || `HTTP ${res.status}`}`;
          return;
        }
        // Resume after what was shown, so the replayed terminal `landed`
        // event does not close the stream before the undo result arrives.
        this.follow(id, lastSeq);
      } catch (err) {
        this.ui.status.textContent = `Undo failed: ${err.message}`;
      } finally {
        this.ui.undo.disabled = false;
      }
    }

    // --- this tab's history ---

    remember(entry) {
      const list = loadHistory();
      const i = list.findIndex((item) => item.id === entry.id);
      if (i >= 0) list[i] = { ...list[i], ...entry };
      else list.unshift(entry);
      saveHistory(list);
      this.renderHistory();
    }

    renderHistory() {
      const ul = this.ui.history;
      ul.replaceChildren();
      for (const item of loadHistory()) {
        const li = document.createElement('li');
        li.textContent = `${item.state || ''} - ${item.text || item.id}`;
        if (isAllowedLink(item.prUrl)) {
          const a = document.createElement('a');
          a.href = item.prUrl;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = ' PR';
          li.append(a);
        }
        ul.append(li);
      }
    }
  }

  customElements.define('app-improve', AppImprove);
}

function mount() {
  if (!document.querySelector('app-improve')) document.body.append(document.createElement('app-improve'));
}

if (typeof customElements !== 'undefined' && typeof document !== 'undefined' && !customElements.get('app-improve')) {
  defineElement();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount, { once: true });
  else mount();
}
