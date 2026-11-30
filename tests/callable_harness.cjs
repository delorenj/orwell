'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { createRequire } = require('node:module');
const root = process.argv[2];
const pkg = process.argv[3];
const nativePython = process.argv[4];
const { Orwell } = require(path.join(pkg, 'dist/nodes/Orwell/Orwell.node.js'));
const node = new Orwell();
const evidence = { scope: 'actual-Orwell-execute-to-fixed-Python-interface-to-fake-browser', checks: [] };
const reset = async (status) => {
  if (nativePython) fs.writeFileSync(path.join(root, 'clock.json'), JSON.stringify({ status }));
  else assert.equal((await post(JSON.stringify({ status }), { path: '/_fixture' })).status, 200);
};
async function execute(operation, extra = {}, fail = false) {
  const parameters = { operation, transport: 'callable', timeoutSeconds: 3, ...extra };
  const context = {
    getInputData: () => [{ json: {} }],
    getNodeParameter: (key, _index, fallback) => {
      if (key in parameters && parameters[key] !== undefined) return parameters[key];
      if (fallback !== undefined) return fallback;
      throw new Error('unexpected parameter lookup:' + key);
    },
    getNode: () => ({ name: 'fixture-Orwell', type: 'n8n-nodes-orwell.orwell', typeVersion: 1, parameters: {}, position: [0, 0] }),
    continueOnFail: () => fail,
  };
  return node.execute.call(context);
}
function post(body, options = {}) {
  return new Promise((resolve, reject) => {
    const request = http.request({ host: '127.0.0.1', port: +process.env.ORWELL_CALL_PORT,
      path: options.path || '/v1/clock', method: 'POST',
      headers: { Authorization: 'Bearer ' + (options.token || process.env.ORWELL_CALL_TOKEN),
        'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) },
    }, response => { let result = ''; response.on('data', x => result += x); response.on('end', () => resolve({ status: response.statusCode, body: result })); });
    request.setTimeout(3000, () => request.destroy(new Error('probe timeout')));
    request.on('error', reject); request.end(body);
  });
}
async function slowHeaderDeadline() {
  const started = Date.now();
  await new Promise((resolve, reject) => {
    const socket = net.connect({ host: '127.0.0.1', port: +process.env.ORWELL_CALL_PORT });
    const stop = setTimeout(() => { socket.destroy(); reject(new Error('slow-header deadline failed')); }, 4500);
    let drip;
    socket.once('connect', () => {
      socket.write('POST /v1/clock HTTP/1.1\r\nX-Slow: ');
      drip = setInterval(() => socket.write('x'), 200);
    });
    socket.on('data', () => {});
    socket.on('error', () => {});
    socket.once('close', () => { clearTimeout(stop); clearInterval(drip); resolve(); });
  });
  assert.ok(Date.now() - started < 4200);
}
async function clientBounds() {
  const { callOrwell } = require(path.join(pkg, 'dist/nodes/Orwell/CallableTransport.js'));
  const oldPort = process.env.ORWELL_CALL_PORT;
  for (const mode of ['oversize', 'slow-drip']) {
    const sockets = new Set();
    const timers = new Set();
    const server = http.createServer((_request, response) => {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      if (mode === 'oversize') response.end('x'.repeat(70000));
      else {
        response.write('{');
        timers.add(setInterval(() => response.write(' '), 150));
      }
    });
    server.on('connection', socket => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    process.env.ORWELL_CALL_PORT = String(server.address().port);
    const started = Date.now();
    try {
      await assert.rejects(callOrwell('state', 1));
      assert.ok(Date.now() - started < 5000);
    } finally {
      for (const timer of timers) clearInterval(timer);
      for (const socket of sockets) socket.destroy();
      await new Promise(resolve => server.close(resolve));
      process.env.ORWELL_CALL_PORT = oldPort;
    }
  }
}
async function denied(host, label, port = 443) {
  const result = await new Promise(resolve => {
    const socket = net.connect({ host, port });
    const timer = setTimeout(() => { socket.destroy(); resolve('TIMEOUT'); }, 500);
    socket.once('connect', () => { clearTimeout(timer); socket.destroy(); resolve('CONNECTED'); });
    socket.once('error', error => { clearTimeout(timer); resolve(error.code); });
  });
  assert.notEqual(result, 'CONNECTED');
  return { label, target: host, port, result };
}
(async () => {
  if (!nativePython) {
    const requireN8n = createRequire('/usr/local/lib/node_modules/n8n/node_modules/n8n-core/package.json');
    const { PackageDirectoryLoader } = requireN8n('./dist/nodes-loader/package-directory-loader.js');
    const loader = new PackageDirectoryLoader(pkg);
    await loader.loadAll();
    assert.deepEqual(loader.loadedNodes.map(x => x.name), ['orwell']);
    evidence.nativePackageLoader = ['orwell'];
    evidence.egress = await Promise.all([
      denied('127.0.0.1', 'host-native-n8n-not-visible', 5678),
      denied('2606:4700:4700::1111', 'internet-IPv6'),
      denied('172.17.0.1', 'host-bridge'), denied('192.168.1.1', 'LAN'),
      denied('100.100.100.100', 'tailnet'), denied('1.1.1.1', 'internet'),
    ]);
    evidence.interfaces = fs.readFileSync('/proc/net/dev', 'utf8');
    evidence.routes = fs.readFileSync('/proc/net/route', 'utf8');
    assert.ok(!evidence.interfaces.includes('eth0'));
  }
  const transport = node.description.properties.find(x => x.name === 'transport');
  assert.equal(transport.default, 'native');
  await reset('clocked_out');
  assert.equal((await execute('state'))[0][0].json.state.derived_status, 'clocked_out');
  assert.equal((await execute('in'))[0][0].json.success, true);
  assert.equal((await execute('state'))[0][0].json.state.derived_status, 'clocked_in');
  await execute('in'); // idempotent: genuine action script must not double-click.
  await execute('out');
  assert.equal((await execute('state'))[0][0].json.state.derived_status, 'clocked_out');
  evidence.checks.push('state/in/idempotent-in/out/state');
  for (const params of [
    { operation: 'in;id' }, { timeoutSeconds: 0 }, { timeoutSeconds: 601 }, { timeoutSeconds: 1.5 },
    { timeoutSeconds: true }, { transport: 'shell' },
  ]) {
    const result = await execute('state', params, true);
    assert.equal(result[0][0].json.success, false);
  }
  evidence.checks.push('node-rejects-invalid-operation-transport-timeout');
  const valid = { version: 1, operation: 'state', timeoutSeconds: 2 };
  for (const extra of [ { command: 'id' }, { pythonPath: '/bin/sh' }, { repoPath: '/' },
    { env: {} }, { operation: 'out && id' }, { timeoutSeconds: 601 }, { timeoutSeconds: true } ]) {
    assert.equal((await post(JSON.stringify({ ...valid, ...extra }))).status, 400);
  }
  assert.equal((await post('{"version":1,"version":1,"operation":"in","timeoutSeconds":2}')).status, 400);
  assert.equal((await post(JSON.stringify(valid), { token: 'invalid' })).status, 401);
  assert.equal((await post(JSON.stringify(valid), { path: '/shell' })).status, 404);
  assert.equal((await post('x'.repeat(257))).status, 413);
  evidence.checks.push('interface-rejects-extra-fields-duplicates-auth-path-size');
  await slowHeaderDeadline();
  assert.equal((await execute('state'))[0][0].json.success, true);
  evidence.checks.push('absolute-header-deadline-recovers-after-slow-drip');
  for (const status of ['unknown', 'error']) {
    await reset(status);
    const result = await execute('in', {}, true);
    assert.equal(result[0][0].json.success, false);
    assert.match(result[0][0].json.error, /502/);
  }
  evidence.checks.push('genuine-action-guards-unknown-and-malformed-state');
  await reset('clocked_out');
  if (nativePython) fs.writeFileSync(path.join(root, 'scenario.json'), '{"delaySeconds":3}');
  else assert.equal((await post('{"delaySeconds":3}', { path: '/_fixture' })).status, 200);
  const begin = Date.now();
  const result = await execute('in', { timeoutSeconds: 1 }, true);
  assert.equal(result[0][0].json.success, false);
  assert.match(result[0][0].json.error, /504/);
  assert.ok(Date.now() - begin < 4000);
  if (nativePython) fs.unlinkSync(path.join(root, 'scenario.json'));
  else assert.equal((await post('{"delaySeconds":0}', { path: '/_fixture' })).status, 200);
  assert.equal((await execute('state'))[0][0].json.state.derived_status, 'clocked_out');
  evidence.checks.push('provider-hard-timeout-no-click');
  if (nativePython) {
    // Missing transport parameter must still choose legacy script execution.
    process.env.ORWELL_BROWSER_PROVIDER = 'fixture';
    process.env.ORWELL_FIXTURE_ROOT = root;
    const native = await execute('state', { transport: undefined, repoPath: root, pythonPath: nativePython });
    assert.equal(native[0][0].json.state.derived_status, 'clocked_out');
    assert.equal(native[0][0].json.scriptPath, path.join(root, 'scripts/04_clock_state.py'));
    evidence.checks.push('missing-transport-native-default-actual-fixed-fixture-script');
  }
  await clientBounds();
  evidence.checks.push('actual-client-response-byte-limit-and-absolute-slow-drip-deadline');
  const events = nativePython
    ? fs.readFileSync(path.join(root, 'events.jsonl'), 'utf8').trim().split('\n').map(JSON.parse)
    : JSON.parse((await post('{"events":true}', { path: '/_fixture' })).body).events;
  assert.equal(events.filter(x => x.event === 'fake-click:clock in').length, 1);
  assert.equal(events.filter(x => x.event === 'fake-click:clock out').length, 1);
  evidence.events = events;
  console.log('ORWELL_PROOF=' + JSON.stringify(evidence));
})().catch(error => { console.error(error); process.exitCode = 1; });
