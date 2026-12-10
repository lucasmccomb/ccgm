// Tests for the app-improve Vite plugin: a fake daemon on a unix socket and
// a plain node http server running the plugin's middleware.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { EventEmitter } from 'node:events';

import appImprove, { parseRoute, findAppId, defaultSocketPath } from './app-improve.vite.js';

let tmp;
let socketPath;
let daemon;
let received = [];
let releaseSecondEvent;
let devServer;
let port;
let plugin;

function startDaemon() {
  daemon = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      const body = Buffer.concat(chunks).toString('utf8');
      received.push({ method: req.method, url: req.url, headers: req.headers, body });
      if (req.method === 'POST' && req.url === '/requests') {
        res.writeHead(202, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ id: 'job1' }));
      }
      if (req.url === '/requests/job1/events') {
        res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
        res.write('id: 1\nevent: state\ndata: {"seq":1,"type":"state","state":"queued","message":"Queued","terminal":false}\n\n');
        releaseSecondEvent = () => {
          res.end('id: 2\nevent: state\ndata: {"seq":2,"type":"state","state":"failed","message":"Failed","terminal":true}\n\n');
        };
        return undefined;
      }
      if (req.url === '/requests/job1') {
        res.writeHead(200, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ id: 'job1', state: 'queued' }));
      }
      if (req.url === '/requests/job1/undo') {
        res.writeHead(202, { 'Content-Type': 'application/json' });
        return res.end(JSON.stringify({ id: 'job1' }));
      }
      res.writeHead(404, { 'Content-Type': 'application/json' });
      res.end('{"error":"not found"}');
    });
  });
  return new Promise((resolve) => daemon.listen(socketPath, resolve));
}

function stopDaemon() {
  return new Promise((resolve) => {
    daemon.closeAllConnections();
    daemon.close(() => resolve());
  });
}

before(async () => {
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aiw-'));
  const repo = path.join(tmp, 'repo');
  fs.mkdirSync(path.join(repo, '.git'), { recursive: true });
  fs.mkdirSync(path.join(repo, 'apps', 'web'), { recursive: true });
  fs.writeFileSync(path.join(repo, '.app-improve.json'), JSON.stringify({ version: 1, id: 'example-app' }));
  socketPath = path.join(tmp, 'd.sock');
  await startDaemon();

  plugin = appImprove({ socketPath });
  const middlewares = [];
  devServer = http.createServer((req, res) => {
    let i = 0;
    const next = () => {
      const fn = middlewares[i++];
      if (fn) return fn(req, res, next);
      res.statusCode = 404;
      res.end('vite fallthrough');
    };
    next();
  });
  await new Promise((resolve) => devServer.listen(0, '127.0.0.1', resolve));
  port = devServer.address().port;
  plugin.configureServer({
    config: { root: path.join(repo, 'apps', 'web'), server: { port: 1 } },
    httpServer: devServer,
    middlewares: { use: (fn) => middlewares.push(fn) },
  });
});

after(async () => {
  devServer.closeAllConnections();
  await new Promise((resolve) => devServer.close(resolve));
  if (daemon.listening) await stopDaemon();
  fs.rmSync(tmp, { recursive: true, force: true });
});

// One request to the dev server; resolves { status, headers, body, json }.
function call({ method = 'GET', url, headers = {}, body }) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, method, path: url, headers: { Host: `localhost:${port}`, ...headers } }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let json;
        try { json = JSON.parse(text); } catch { json = undefined; }
        resolve({ status: res.statusCode, headers: res.headers, body: text, json });
      });
    });
    req.on('error', reject);
    req.end(body);
  });
}

function postJson(url, obj, extra = {}) {
  return call({
    method: 'POST',
    url,
    headers: { Origin: `http://localhost:${port}`, 'Content-Type': 'application/json', ...extra },
    body: JSON.stringify(obj),
  });
}

test('POST is proxied with the app id from .app-improve.json; a client appId is ignored', async () => {
  received = [];
  const res = await postJson('/__app-improve/requests', { text: 'make it blue', route: '/', appId: 'someone-else' });
  assert.equal(res.status, 202);
  assert.deepEqual(res.json, { id: 'job1' });
  assert.equal(received.length, 1);
  assert.equal(received[0].url, '/requests');
  const forwarded = JSON.parse(received[0].body);
  assert.equal(forwarded.appId, 'example-app');
  assert.equal(forwarded.text, 'make it blue');
});

test('the three loopback host forms are accepted as Origin', async () => {
  for (const host of ['127.0.0.1', '[::1]']) {
    const res = await postJson('/__app-improve/requests', { text: 'x' }, { Origin: `http://${host}:${port}`, Host: `${host}:${port}` });
    assert.equal(res.status, 202, host);
  }
});

test('browser headers such as Cookie are not forwarded to the daemon', async () => {
  received = [];
  await postJson('/__app-improve/requests', { text: 'x' }, { Cookie: 'session=secret' });
  assert.equal(received[0].headers.cookie, undefined);
});

test('a foreign Origin is rejected with 403 and never reaches the daemon', async () => {
  received = [];
  const res = await postJson('/__app-improve/requests', { text: 'x' }, { Origin: 'http://evil.example' });
  assert.equal(res.status, 403);
  assert.match(res.json.error, /Origin/);
  assert.equal(received.length, 0);
});

test('an Origin on another port is rejected', async () => {
  const res = await postJson('/__app-improve/requests', { text: 'x' }, { Origin: `http://localhost:${port + 1}` });
  assert.equal(res.status, 403);
});

test('a POST without Origin is rejected with 403', async () => {
  received = [];
  const res = await call({
    method: 'POST',
    url: '/__app-improve/requests',
    headers: { 'Content-Type': 'application/json' },
    body: '{"text":"x"}',
  });
  assert.equal(res.status, 403);
  assert.equal(res.json.error, 'Origin header is required');
  assert.equal(received.length, 0);
});

test('a rebinding Host header is rejected with 403, GET included', async () => {
  received = [];
  const post = await postJson('/__app-improve/requests', { text: 'x' }, { Host: `evil.example:${port}` });
  assert.equal(post.status, 403);
  const get = await call({ url: '/__app-improve/requests/job1', headers: { Host: `evil.example:${port}` } });
  assert.equal(get.status, 403);
  const widget = await call({ url: '/__app-improve/widget.js', headers: { Host: `evil.example:${port}` } });
  assert.equal(widget.status, 403);
  assert.equal(received.length, 0);
});

test('a non-loopback peer is rejected with 403', async () => {
  const res = await new Promise((resolve) => {
    const req = { method: 'GET', url: '/__app-improve/widget.js', headers: { host: `localhost:${port}` }, socket: { remoteAddress: '192.168.1.20' } };
    const out = new EventEmitter();
    const headers = {};
    Object.assign(out, {
      statusCode: 200,
      headersSent: false,
      setHeader: (k, v) => { headers[k.toLowerCase()] = v; },
      end: (body) => resolve({ status: out.statusCode, body: String(body) }),
    });
    // Reuse the registered middleware through a fresh plugin instance.
    const fns = [];
    appImprove({ socketPath }).configureServer({
      config: { root: tmp, server: { port } },
      httpServer: { address: () => ({ port }) },
      middlewares: { use: (fn) => fns.push(fn) },
    });
    fns[0](req, out, () => resolve({ status: 'next' }));
  });
  assert.equal(res.status, 403);
  assert.match(res.body, /loopback/);
});

test('a non-JSON content type is rejected with 415', async () => {
  received = [];
  const res = await call({
    method: 'POST',
    url: '/__app-improve/requests',
    headers: { Origin: `http://localhost:${port}`, 'Content-Type': 'text/plain' },
    body: '{"text":"x"}',
  });
  assert.equal(res.status, 415);
  assert.equal(received.length, 0);
});

test('a body over 8 MiB is rejected with 413', async () => {
  received = [];
  const big = JSON.stringify({ text: 'x'.repeat(8 * 1024 * 1024 + 10) });
  const res = await postJson('/__app-improve/requests', JSON.parse(big)).catch((err) => ({ status: err.code }));
  assert.equal(res.status, 413);
  assert.equal(received.length, 0);
});

test('a chunked body that grows past 8 MiB is rejected with 413', async () => {
  received = [];
  const res = await new Promise((resolve, reject) => {
    const req = http.request({
      host: '127.0.0.1', port, method: 'POST', path: '/__app-improve/requests',
      headers: { Host: `localhost:${port}`, Origin: `http://localhost:${port}`, 'Content-Type': 'application/json' },
    }, (r) => {
      const chunks = [];
      r.on('data', (c) => chunks.push(c));
      r.on('end', () => resolve({ status: r.statusCode, body: Buffer.concat(chunks).toString() }));
    });
    req.on('error', reject);
    const piece = Buffer.alloc(1024 * 1024, 'x');
    for (let i = 0; i < 9; i++) req.write(piece);
    req.end();
  });
  assert.equal(res.status, 413);
  assert.equal(received.length, 0);
});

test('a bad id segment is rejected with 400', async () => {
  received = [];
  for (const id of ['..', 'a.b', '%2e%2e', 'x'.repeat(65)]) {
    const res = await call({ url: `/__app-improve/requests/${id}` });
    assert.equal(res.status, 400, id);
  }
  assert.equal(received.length, 0);
});

test('GET request and undo are proxied with the prefix stripped', async () => {
  received = [];
  const get = await call({ url: '/__app-improve/requests/job1' });
  assert.equal(get.status, 200);
  assert.equal(get.json.state, 'queued');
  const undo = await postJson('/__app-improve/requests/job1/undo', {});
  assert.equal(undo.status, 202);
  assert.deepEqual(received.map((r) => `${r.method} ${r.url}`), ['GET /requests/job1', 'POST /requests/job1/undo']);
});

test('the wrong method on a route is 405', async () => {
  const res = await call({ method: 'GET', url: '/__app-improve/requests/job1/undo' });
  assert.equal(res.status, 405);
});

test('paths outside the prefix fall through to Vite', async () => {
  const res = await call({ url: '/src/main.js' });
  assert.equal(res.body, 'vite fallthrough');
});

// A buffering proxy would never deliver the first event, the daemon would
// never send the second, and the timeout fails the test.
test('server-sent events stream through without buffering', { timeout: 5000 }, async () => {
  const stream = await new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: '/__app-improve/requests/job1/events', headers: { Host: `localhost:${port}` } }, (res) => {
      assert.equal(res.statusCode, 200);
      assert.match(res.headers['content-type'], /text\/event-stream/);
      let seen = '';
      res.on('data', (c) => {
        seen += c.toString('utf8');
        // The daemon holds the second event until the first one arrives here.
        if (seen.includes('"queued"') && releaseSecondEvent) {
          const release = releaseSecondEvent;
          releaseSecondEvent = null;
          release();
        }
      });
      res.on('end', () => resolve(seen));
    });
    req.on('error', reject);
    req.end();
  });
  assert.match(stream, /"queued"/);
  assert.match(stream, /"failed"/);
});

test('widget.js is served from the sibling file', async () => {
  const res = await call({ url: '/__app-improve/widget.js' });
  assert.equal(res.status, 200);
  assert.match(res.headers['content-type'], /javascript/);
  const onDisk = fs.readFileSync(new URL('./app-improve-widget.js', import.meta.url), 'utf8');
  assert.equal(res.body, onDisk);
});

test('the script tag is injected while the socket exists', () => {
  const tags = plugin.transformIndexHtml('<html><body></body></html>');
  assert.equal(tags.length, 1);
  assert.equal(tags[0].tag, 'script');
  assert.deepEqual(tags[0].attrs, { type: 'module', src: '/__app-improve/widget.js' });
});

test('with no socket the plugin answers 503 and injects nothing', async () => {
  await stopDaemon();
  assert.equal(fs.existsSync(socketPath), false);
  received = [];
  const post = await postJson('/__app-improve/requests', { text: 'x' });
  assert.equal(post.status, 503);
  assert.deepEqual(post.json, { error: 'app-improve daemon not running' });
  const widget = await call({ url: '/__app-improve/widget.js' });
  assert.equal(widget.status, 503);
  assert.deepEqual(plugin.transformIndexHtml('<html></html>'), []);
  await startDaemon();
});

test('plugin shape: serve-only, named app-improve', () => {
  const p = appImprove();
  assert.equal(p.name, 'app-improve');
  assert.equal(p.apply, 'serve');
  assert.equal(typeof p.configureServer, 'function');
  assert.equal(typeof p.transformIndexHtml, 'function');
});

test('parseRoute matches raw segments only', () => {
  assert.equal(parseRoute('/other'), null);
  assert.equal(parseRoute('/__app-improvex/requests'), null);
  assert.deepEqual(parseRoute('/__app-improve/requests?x=1'), { route: 'create' });
  assert.deepEqual(parseRoute('/__app-improve/requests/abc_D-9/events'), { route: 'events', id: 'abc_D-9' });
  assert.deepEqual(parseRoute('/__app-improve/requests/../widget.js'), { route: 'bad-id' });
  assert.deepEqual(parseRoute('/__app-improve/requests/abc/other'), { route: 'unknown' });
});

test('findAppId walks up to the git root and stops there', () => {
  const repo = path.join(tmp, 'repo');
  assert.equal(findAppId(path.join(repo, 'apps', 'web')), 'example-app');
  const nested = path.join(tmp, 'other', 'pkg');
  fs.mkdirSync(path.join(tmp, 'other', '.git'), { recursive: true });
  fs.mkdirSync(nested, { recursive: true });
  assert.equal(findAppId(nested), null);
});

test('socket path: APP_IMPROVE_SOCKET, then APP_IMPROVE_STATE_DIR, then the home default', () => {
  assert.equal(defaultSocketPath({ APP_IMPROVE_SOCKET: '/x/s.sock', APP_IMPROVE_STATE_DIR: '/y' }), '/x/s.sock');
  assert.equal(defaultSocketPath({ APP_IMPROVE_STATE_DIR: '/y' }), '/y/daemon.sock');
  assert.equal(defaultSocketPath({}), path.join(os.homedir(), '.local', 'state', 'app-improve', 'daemon.sock'));
});
