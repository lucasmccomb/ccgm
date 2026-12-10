// app-improve dev-server plugin for Vite.
//
// The daemon listens on a 0600 unix socket that no browser can open. This
// plugin is the only browser-reachable surface: it serves the widget and
// proxies same-origin /__app-improve/* requests to the socket after checking
// the peer address, Host, Origin and Content-Type. It adds the app id from
// the repo's .app-improve.json, so the page never chooses which app a
// request belongs to.
//
// apply: 'serve' keeps it out of production builds. With no daemon socket it
// injects nothing and answers 503, so other machines and CI run unchanged.
// Node >= 20 built-ins only; no build step.

import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PREFIX = '/__app-improve';
const MAX_BODY_BYTES = 8 * 1024 * 1024;
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const LOOPBACK = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1']);
const WIDGET_FILE = fileURLToPath(new URL('./app-improve-widget.js', import.meta.url));
const CONFIG_NAME = '.app-improve.json';

function expandHome(p) {
  if (p === '~') return os.homedir();
  if (p.startsWith('~/')) return path.join(os.homedir(), p.slice(2));
  return p;
}

export function defaultSocketPath(env = process.env) {
  if (env.APP_IMPROVE_SOCKET) return expandHome(env.APP_IMPROVE_SOCKET);
  const stateDir = env.APP_IMPROVE_STATE_DIR
    ? expandHome(env.APP_IMPROVE_STATE_DIR)
    : path.join(os.homedir(), '.local', 'state', 'app-improve');
  return path.join(stateDir, 'daemon.sock');
}

function socketExists(socketPath) {
  try {
    return fs.statSync(socketPath).isSocket();
  } catch {
    return false;
  }
}

// Walk up from the Vite root to the git root (the first folder holding .git)
// and read the app id from .app-improve.json. Returns null when not found.
export function findAppId(root) {
  let dir = path.resolve(root);
  for (;;) {
    const candidate = path.join(dir, CONFIG_NAME);
    if (fs.existsSync(candidate)) {
      try {
        const id = JSON.parse(fs.readFileSync(candidate, 'utf8')).id;
        return typeof id === 'string' && id ? id : null;
      } catch {
        return null;
      }
    }
    if (fs.existsSync(path.join(dir, '.git'))) return null;
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

function sendJson(res, status, obj) {
  const body = JSON.stringify(obj) + '\n';
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json');
  res.setHeader('Content-Length', Buffer.byteLength(body));
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.end(body);
}

// Map a path under the prefix to { route, id } or null when it is not an
// app-improve path. Segments are matched raw, never URL-decoded, so dot
// segments and escapes cannot reach the daemon.
export function parseRoute(url) {
  const pathname = (url || '').split('?')[0];
  if (pathname !== PREFIX && !pathname.startsWith(PREFIX + '/')) return null;
  const parts = pathname.slice(PREFIX.length + 1).split('/');
  if (parts.length === 1 && parts[0] === 'widget.js') return { route: 'widget' };
  if (parts[0] !== 'requests') return { route: 'unknown' };
  if (parts.length === 1) return { route: 'create' };
  const id = parts[1];
  if (!ID_RE.test(id)) return { route: 'bad-id' };
  if (parts.length === 2) return { route: 'get', id };
  if (parts.length === 3 && parts[2] === 'events') return { route: 'events', id };
  if (parts.length === 3 && parts[2] === 'undo') return { route: 'undo', id };
  return { route: 'unknown' };
}

const METHODS = { widget: 'GET', create: 'POST', get: 'GET', events: 'GET', undo: 'POST' };

function allowedHosts(port) {
  return [`localhost:${port}`, `127.0.0.1:${port}`, `[::1]:${port}`];
}

// The peer, Host and (for non-GET) Origin and Content-Type checks. Returns
// [status, message] for a rejection, or null when the request may proceed.
export function checkRequest(req, { port, scheme }) {
  const peer = req.socket && req.socket.remoteAddress;
  if (!LOOPBACK.has(peer)) return [403, 'app-improve accepts loopback connections only'];
  if (!port) return [403, 'app-improve cannot determine the dev server port'];
  const hosts = allowedHosts(port);
  const host = String(req.headers.host || '').toLowerCase();
  if (!hosts.includes(host)) return [403, 'Host header does not name this dev server'];
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    const origin = req.headers.origin;
    if (!origin) return [403, 'Origin header is required'];
    if (!hosts.map((h) => `${scheme}://${h}`).includes(String(origin).toLowerCase())) {
      return [403, 'Origin is not this dev server'];
    }
    const ctype = String(req.headers['content-type'] || '').split(';')[0].trim().toLowerCase();
    if (ctype !== 'application/json') return [415, 'Content-Type must be application/json'];
  }
  return null;
}

// Read the body up to the cap. Resolves to a Buffer, or null after a 413
// response has been sent.
function readBody(req, res) {
  return new Promise((resolve, reject) => {
    const declared = Number(req.headers['content-length']);
    if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
      rejectTooLarge(req, res);
      resolve(null);
      return;
    }
    const chunks = [];
    let size = 0;
    let done = false;
    req.on('data', (chunk) => {
      if (done) return;
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        done = true;
        rejectTooLarge(req, res);
        resolve(null);
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      if (!done) {
        done = true;
        resolve(Buffer.concat(chunks));
      }
    });
    req.on('error', (err) => {
      if (!done) {
        done = true;
        reject(err);
      }
    });
  });
}

// Answer 413, then read and discard the rest so the client sees the answer
// instead of a reset. A sender that keeps going far past the cap is cut off.
function rejectTooLarge(req, res) {
  sendJson(res, 413, { error: `body is larger than ${MAX_BODY_BYTES} bytes` });
  let drained = 0;
  req.on('data', (chunk) => {
    drained += chunk.length;
    if (drained > 4 * MAX_BODY_BYTES) req.destroy();
  });
  req.resume();
}

// Forward one request to the daemon and stream the answer back unbuffered,
// which is what keeps server-sent events live.
function proxy(req, res, { socketPath, method, upstreamPath, body }) {
  const headers = { Accept: req.headers.accept || '*/*' };
  if (body) {
    headers['Content-Type'] = 'application/json';
    headers['Content-Length'] = body.length;
  }
  const upstream = http.request({ socketPath, path: upstreamPath, method, headers }, (up) => {
    res.statusCode = up.statusCode || 502;
    for (const name of ['content-type', 'content-length', 'cache-control']) {
      if (up.headers[name] !== undefined) res.setHeader(name, up.headers[name]);
    }
    res.setHeader('X-Content-Type-Options', 'nosniff');
    if (String(up.headers['content-type'] || '').startsWith('text/event-stream')) {
      res.setHeader('X-Accel-Buffering', 'no');
      res.flushHeaders();
    }
    up.on('data', (chunk) => res.write(chunk));
    up.on('end', () => res.end());
    up.on('error', () => res.destroy());
  });
  // The page closed the stream (tab closed, EventSource.close()): stop reading.
  res.on('close', () => upstream.destroy());
  upstream.on('error', () => {
    if (!res.headersSent) sendJson(res, 503, { error: 'app-improve daemon not running' });
    else res.destroy();
  });
  upstream.end(body || undefined);
}

export default function appImprove(options = {}) {
  // options.socketPath overrides the environment; tests use it.
  const socketPath = () => options.socketPath || defaultSocketPath();

  return {
    name: 'app-improve',
    apply: 'serve',

    configureServer(server) {
      const root = server.config.root || process.cwd();
      const scheme = server.config.server && server.config.server.https ? 'https' : 'http';
      // The bound port can differ from the configured one when it was taken.
      const port = () => {
        const addr = server.httpServer && server.httpServer.address();
        if (addr && typeof addr === 'object' && addr.port) return addr.port;
        return server.config.server && server.config.server.port;
      };

      server.middlewares.use((req, res, next) => {
        const match = parseRoute(req.url);
        if (!match) return next();
        handle(req, res, match).catch(() => {
          if (!res.headersSent) sendJson(res, 500, { error: 'app-improve plugin error' });
          else res.destroy();
        });
      });

      async function handle(req, res, match) {
        const rejection = checkRequest(req, { port: port(), scheme });
        if (rejection) return sendJson(res, rejection[0], { error: rejection[1] });
        if (match.route === 'bad-id') return sendJson(res, 400, { error: 'bad request id' });
        if (match.route === 'unknown') return sendJson(res, 404, { error: 'not found' });
        if (req.method !== METHODS[match.route]) {
          res.setHeader('Allow', METHODS[match.route]);
          return sendJson(res, 405, { error: 'method not allowed' });
        }
        const sock = socketPath();
        if (!socketExists(sock)) return sendJson(res, 503, { error: 'app-improve daemon not running' });

        if (match.route === 'widget') {
          const source = await fs.promises.readFile(WIDGET_FILE);
          res.statusCode = 200;
          res.setHeader('Content-Type', 'text/javascript; charset=utf-8');
          res.setHeader('Cache-Control', 'no-store');
          res.setHeader('X-Content-Type-Options', 'nosniff');
          return res.end(source);
        }

        if (match.route === 'create') {
          const raw = await readBody(req, res);
          if (raw === null) return;
          let payload;
          try {
            payload = JSON.parse(raw.toString('utf8'));
          } catch {
            return sendJson(res, 400, { error: 'body is not valid JSON' });
          }
          if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
            return sendJson(res, 400, { error: 'request body must be a JSON object' });
          }
          const appId = findAppId(root);
          if (!appId) return sendJson(res, 500, { error: `${CONFIG_NAME} with an id not found above ${root}` });
          const body = Buffer.from(JSON.stringify({ ...payload, appId }));
          return proxy(req, res, { socketPath: sock, method: 'POST', upstreamPath: '/requests', body });
        }

        if (match.route === 'undo') {
          const raw = await readBody(req, res);
          if (raw === null) return;
          const body = raw.length ? raw : Buffer.from('{}');
          return proxy(req, res, { socketPath: sock, method: 'POST', upstreamPath: `/requests/${match.id}/undo`, body });
        }

        const upstreamPath = match.route === 'events' ? `/requests/${match.id}/events` : `/requests/${match.id}`;
        return proxy(req, res, { socketPath: sock, method: 'GET', upstreamPath });
      }
    },

    transformIndexHtml() {
      if (!socketExists(socketPath())) return [];
      return [{ tag: 'script', attrs: { type: 'module', src: `${PREFIX}/widget.js` }, injectTo: 'body' }];
    },
  };
}
