const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'live.js'), 'utf8');
const captureScript = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'capture-worklet.js'), 'utf8');

class Element {
  constructor() { this.options = []; this.children = []; this.listeners = {}; this.value = ''; }
  append(child) {
    this.children.push(child);
    this.options.push(child);
    if (!this.value && child.value) this.value = child.value;
  }
  replaceChildren() { this.children = []; this.options = []; this.value = ''; }
  set selectedIndex(index) { this.value = this.options[index].value; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
}

function setup({
  realCapture = false,
  fetchModule = async () => new Response(captureScript, {headers: {'content-type': 'text/javascript'}}),
  moduleError = null,
} = {}) {
  const names = ['devices', 'device', 'speaker', 'start', 'stop', 'status', 'timer', 'timer-label',
    'transcript', 'result', 'result-empty', 'model-used', 'intent', 'title', 'content', 'citation', 'server-timing',
    'level', 'audio-status', 'progress'];
  const elements = Object.fromEntries(names.map(name => [name, new Element()]));
  elements.speaker.value = 'customer';
  const tracks = [];
  const nodes = [];
  const contexts = [];
  const timers = new Map();
  const intervals = new Map();
  const requests = [];
  const moduleLoads = [];
  const objectUrls = new Map();
  const revokedUrls = [];
  const model = {value: 'Decision-1.1', locks: 0};
  const modelSelection = {
    value: () => model.value,
    lock: () => { model.locks++; },
    unlock: () => { model.locks--; },
  };
  let moduleSource;
  let nextTimer = 0;
  let nextInterval = 0;
  let now = 1000;
  let socket;
  class Socket {
    static OPEN = 1;
    static CLOSING = 2;
    constructor(url, protocol) {
      this.url = url;
      this.protocol = protocol;
      this.readyState = 1;
      this.bufferedAmount = 0;
      this.sent = [];
      socket = this;
    }
    send(data) { this.sent.push(data); }
    close() { this.readyState = 3; }
    event(value) { this.onmessage({data: JSON.stringify(value)}); }
  }
  class Node {
    constructor(_context, _name, options) {
      this.speaker = options.processorOptions.speaker;
      this.posted = [];
      this.listeners = {};
      this.port = {
        postMessage: value => {
          this.posted.push(value);
          if (this.processor) {
            this.processor.port.onmessage({data: value});
            return;
          }
          if (value === 'flush') {
            this.port.onmessage({data: {type: 'audio', speaker: this.speaker, bytes: new ArrayBuffer(960)}});
            this.port.onmessage({data: {type: 'flushed'}});
          }
        },
      };
      if (realCapture) {
        let Processor;
        const host = this;
        vm.runInNewContext(moduleSource, {
          AudioWorkletProcessor: class {
            constructor() {
              this.port = {postMessage: data => host.port.onmessage({data})};
            }
          },
          sampleRate: 48000, ArrayBuffer, DataView, Math,
          registerProcessor: (_name, value) => { Processor = value; },
        });
        this.processor = new Processor(options);
      }
      nodes.push(this);
    }
    connect() {}
    addEventListener(name, callback) { this.listeners[name] = callback; }
  }
  const stream = () => {
    const track = {stopped: false, stop() { this.stopped = true; }, addEventListener() {}};
    tracks.push(track);
    return {getTracks: () => [track], getAudioTracks: () => [track]};
  };
  class Context {
    constructor() {
      this.audioWorklet = {addModule: async url => {
        moduleLoads.push(url);
        assert.ok(objectUrls.has(url), 'Worklet must load the authenticated download, not fetch the URL again');
        moduleSource = await objectUrls.get(url).text();
        if (moduleError) throw moduleError;
      }};
      this.destination = {};
      this.state = 'running';
      contexts.push(this);
    }
    createGain() { return {gain: {}, connect() {}}; }
    createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
    createBiquadFilter() { return {frequency: {}, connect() {}}; }
    resume() { return Promise.resolve(); }
    close() { return Promise.resolve(); }
  }
  vm.runInNewContext(script, {
    document: {querySelector: selector => elements[selector.slice(6)], createElement: () => new Element()},
    navigator: {mediaDevices: {
      getUserMedia: async () => stream(),
      enumerateDevices: async () => [
        {kind: 'audioinput', deviceId: 'customer', label: 'Customer'},
        {kind: 'audioinput', deviceId: 'csr', label: 'CSR'},
      ],
    }},
    window: {isSecureContext: true, intentModelSelection: modelSelection, addEventListener() {}},
    location: {protocol: 'https:', host: 'demo.test'},
    AudioContext: Context, AudioWorkletNode: Node, WebSocket: Socket,
    fetch: async (url, options) => {
      requests.push({url, options});
      return fetchModule(url, options);
    },
    URL: {
      createObjectURL: blob => {
        const url = `blob:audio-module-${objectUrls.size}`;
        objectUrls.set(url, blob);
        return url;
      },
      revokeObjectURL: url => {
        revokedUrls.push(url);
        objectUrls.delete(url);
      },
    },
    AbortSignal,
    performance: {now: () => now},
    setInterval: callback => { const id = ++nextInterval; intervals.set(id, callback); return id; },
    clearInterval: id => intervals.delete(id),
    setTimeout: callback => { const id = ++nextTimer; timers.set(id, callback); return id; },
    clearTimeout: id => timers.delete(id), Uint8Array, ArrayBuffer,
  });
  return {
    elements, nodes, contexts, tracks, timers, requests, moduleLoads, objectUrls, revokedUrls, model,
    socket: () => socket,
    advance: milliseconds => {
      now += milliseconds;
      for (const callback of [...intervals.values()]) callback();
    },
  };
}

test('reports silent microphone audio separately from missing backend delivery', async () => {
  const {elements, nodes, socket, advance} = setup();
  await elements.devices.listeners.click();
  elements['timer-label'].textContent = 'Elapsed until live analysis finished without a useful result.';
  await elements.start.listeners.click();
  assert.match(elements['timer-label'].textContent, /Elapsed from live capture/);
  socket().event({type: 'ready'});
  for (let i = 0; i < 50; i++) {
    nodes[0].port.onmessage({data: {type: 'audio', speaker: 0, bytes: new ArrayBuffer(960)}});
  }
  socket().event({type: 'audio_received', frames: 50});
  advance(3500);
  assert.equal(elements.level.value, 0);
  assert.match(elements['audio-status'].textContent, /silent or very quiet.*headset mute/);
  assert.match(elements.progress.textContent, /sent: 50; server received: 50; speech segments: 0/);
  assert.equal(socket().readyState, 1);
});

test('shows measured input level and separate speech/transcription progress', async () => {
  const {elements, nodes, socket, advance} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  const bytes = new ArrayBuffer(960);
  const view = new DataView(bytes);
  for (let i = 0; i < view.byteLength; i += 2) view.setInt16(i, 2048, true);
  nodes[0].port.onmessage({data: {type: 'audio', speaker: 0, bytes}});
  socket().event({type: 'audio_received', frames: 1});
  socket().event({type: 'transcribing', speaker: 'customer'});
  socket().event({type: 'transcript', speaker: 'customer', text: 'Synthetic question'});
  advance(500);
  assert.ok(elements.level.value > 0.5);
  assert.match(elements['audio-status'].textContent, /-24 dBFS/);
  assert.match(elements.progress.textContent, /sent: 1; server received: 1; speech segments: 1; transcript turns: 1/);
});

test('fails explicitly when the graph produces no frames instead of listening indefinitely', async () => {
  const {elements, tracks, socket, advance} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  advance(5001);
  assert.match(elements.status.textContent, /produced no audio frames/);
  assert.ok(tracks.every(track => track.stopped));
});

test('reports a muted microphone and a suspended audio engine', async () => {
  const {elements, contexts, tracks, socket, advance} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  tracks.at(-1).muted = true;
  advance(500);
  assert.match(elements['audio-status'].textContent, /microphone reports muted/);
  contexts[0].state = 'suspended';
  advance(500);
  assert.match(elements.status.textContent, /audio engine stopped running/);
  assert.ok(tracks.every(track => track.stopped));
});

test('processor failure stops capture with an explicit error', async () => {
  const {elements, nodes, tracks, socket} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  nodes[0].listeners.processorerror();
  assert.match(elements.status.textContent, /capture processor failed/);
  assert.ok(tracks.every(track => track.stopped));
});

test('downloads the worklet with same-origin credentials and releases its module URL', async () => {
  const {elements, requests, moduleLoads, objectUrls, revokedUrls, socket} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/static/capture-worklet.js');
  assert.equal(requests[0].options.credentials, 'same-origin');
  assert.equal(requests[0].options.mode, 'same-origin');
  assert.equal(requests[0].options.redirect, 'error');
  assert.equal(requests[0].options.cache, 'no-store');
  assert.ok(requests[0].options.signal instanceof AbortSignal);
  assert.deepEqual(revokedUrls, moduleLoads);
  assert.equal(objectUrls.size, 0);
  assert.ok(socket());
});

for (const status of [401, 403, 404]) {
  test(`HTTP ${status} during module download is explicit and releases the microphone`, async () => {
    const {elements, tracks, moduleLoads, socket} = setup({
      fetchModule: async () => new Response('', {status}),
    });
    await elements.devices.listeners.click();
    await elements.start.listeners.click();
    assert.match(elements.status.textContent, status === 404 ? /HTTP 404/ : /access was denied.*Sign in again/);
    assert.ok(tracks.every(track => track.stopped));
    assert.equal(moduleLoads.length, 0);
    assert.equal(socket(), undefined);
  });
}

test('rejects a sign-in HTML response instead of evaluating it as a worklet', async () => {
  const {elements, moduleLoads, tracks} = setup({
    fetchModule: async () => new Response('<html>Sign in</html>', {headers: {'content-type': 'text/html'}}),
  });
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  assert.match(elements.status.textContent, /not JavaScript.*Sign in again/);
  assert.equal(moduleLoads.length, 0);
  assert.ok(tracks.every(track => track.stopped));
});

test('reports network failure and releases the microphone before opening a socket', async () => {
  const {elements, tracks, socket} = setup({
    fetchModule: async () => { throw new TypeError('Failed to fetch'); },
  });
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  assert.match(elements.status.textContent, /Unable to download.*private-network connection/);
  assert.ok(tracks.every(track => track.stopped));
  assert.equal(socket(), undefined);
});

test('releases the downloaded module URL when worklet initialization fails', async () => {
  const {elements, tracks, moduleLoads, objectUrls, revokedUrls, socket} = setup({
    moduleError: new Error('Module rejected'),
  });
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  assert.match(elements.status.textContent, /could not be initialized/);
  assert.deepEqual(revokedUrls, moduleLoads);
  assert.equal(objectUrls.size, 0);
  assert.ok(tracks.every(track => track.stopped));
  assert.equal(socket(), undefined);
});

test('real capture worklet waits for server readiness, not just an open socket', async () => {
  const {elements, nodes, tracks, socket} = setup({realCapture: true});
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  const render = () => {
    for (let i = 0; i < 100; i++) nodes[0].processor.process([[new Float32Array(128)]]);
  };
  socket().readyState = 0;
  render();
  assert.equal(socket().sent.length, 0);
  assert.ok(tracks.some(track => !track.stopped));
  assert.equal(nodes[0].processor.samples, 0);
  socket().readyState = 1;
  render();
  assert.equal(socket().sent.length, 0);
  assert.equal(nodes[0].processor.samples, 0);
  socket().event({type: 'ready'});
  render();
  assert.equal(socket().sent[0], '{"type":"speaker","speaker":"customer"}');
  assert.ok(socket().sent.slice(1).length > 0);
  assert.ok(socket().sent.slice(1).every(frame => frame[0] === 0 && frame.length === 961));
  assert.match(elements.status.textContent, /Listening/);
  elements.stop.listeners.click();
  assert.equal(socket().sent.at(-1), '{"type":"stop"}');
});

test('captures one microphone, changes speaker, shows cited result, and flushes before stop', async () => {
  const {elements, nodes, tracks, socket, model} = setup();
  model.value = 'gpt-6-luna';
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  assert.equal(socket().url, 'wss://demo.test/live?model=gpt-6-luna');
  assert.equal(model.locks, 1);
  assert.equal(socket().protocol, 'live-pcm-v2');
  socket().event({type: 'ready'});
  assert.equal(nodes.length, 1);
  assert.equal(tracks.length, 2); // One permission probe and one live microphone.
  elements.speaker.value = 'representative';
  elements.speaker.listeners.change();
  assert.equal(elements.speaker.disabled, true);
  nodes[0].port.onmessage({data: {type: 'audio', speaker: 0, bytes: new ArrayBuffer(960)}});
  nodes[0].speaker = 1;
  nodes[0].port.onmessage({data: {type: 'speaker_changed', speaker: 1}});
  assert.equal(elements.speaker.disabled, false);
  socket().event({type: 'match', model: 'gpt-6-luna', content_id: 'test-01', category: 'address_change', title: 'Source',
    content: 'Guidance', endpoint_to_result_ms: 500});
  socket().event({type: 'transcript', speaker: 'representative', text: 'Hello'});
  elements.stop.listeners.click();
  assert.deepEqual(socket().sent.map(frame => typeof frame === 'string' ? frame : frame[0]),
    ['{"type":"speaker","speaker":"customer"}', 0,
      '{"type":"speaker","speaker":"representative"}', 1, '{"type":"stop"}']);
  assert.equal(elements.citation.children[0].href, '/sources/test-01');
  assert.equal(elements['model-used'].textContent, 'gpt-6-luna');
  assert.match(elements.transcript.textContent, /CSR: Hello/);
  assert.ok(tracks.every(track => track.stopped));
  socket().event({type: 'stopping', reason: 'requested'});
  socket().event({type: 'finished', matched: true});
  assert.match(elements.status.textContent, /complete/);
  assert.equal(model.locks, 0);
});

test('fails visibly and stops capture when the network buffer is full', async () => {
  const {elements, nodes, tracks, socket} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  socket().bufferedAmount = 64001;
  nodes[0].port.onmessage({data: {type: 'audio', speaker: 0, bytes: new ArrayBuffer(960)}});
  assert.match(elements.status.textContent, /not keeping up/);
  assert.ok(tracks.every(track => track.stopped));
  assert.equal(socket().sent.length, 1);
});

test('server deadline cancels a pending client flush timeout', async () => {
  const {elements, nodes, timers, socket} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  for (const node of nodes) node.port.postMessage = () => {};
  elements.stop.listeners.click();
  assert.equal(timers.size, 2);
  socket().event({type: 'stopping', reason: 'time_limit'});
  assert.equal(timers.size, 0);
  for (const node of nodes) node.port.onmessage({data: {type: 'flushed'}});
  assert.equal(socket().sent.length, 1);
  socket().event({type: 'finished', matched: false});
  assert.match(elements.status.textContent, /complete.*captured audio may not have been processed/);
});

test('stop while a speaker change is pending preserves the switch before the final frame', async () => {
  const {elements, nodes, socket} = setup();
  await elements.devices.listeners.click();
  await elements.start.listeners.click();
  socket().event({type: 'ready'});
  elements.speaker.value = 'representative';
  elements.speaker.listeners.change();
  const node = nodes[0];
  node.port.postMessage = value => node.posted.push(value);
  elements.stop.listeners.click();
  node.port.onmessage({data: {type: 'audio', speaker: 0, bytes: new ArrayBuffer(960)}});
  node.port.onmessage({data: {type: 'speaker_changed', speaker: 1}});
  node.port.onmessage({data: {type: 'audio', speaker: 1, bytes: new ArrayBuffer(960)}});
  node.port.onmessage({data: {type: 'flushed'}});
  assert.deepEqual(socket().sent.map(frame => typeof frame === 'string' ? frame : frame[0]),
    ['{"type":"speaker","speaker":"customer"}', 0,
      '{"type":"speaker","speaker":"representative"}', 1, '{"type":"stop"}']);
  assert.equal(elements.speaker.disabled, true);
});
