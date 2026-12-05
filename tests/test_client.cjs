const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const modelScript = fs.readFileSync(
  path.join(__dirname, '..', 'transcription_demo', 'static', 'model.js'), 'utf8',
);
const script = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'client.js'), 'utf8');
const liveScript = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'live.js'), 'utf8');
const sopScript = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'sop.js'), 'utf8');

class Element {
  constructor() {
    this.children = [];
    this.options = this.children;
    this.listeners = {};
    this.value = '';
    this.hidden = false;
    this.disabled = false;
    this.textContent = '';
  }
  append(child) {
    this.children.push(child);
    if (!this.value && child.value) this.value = child.value;
  }
  replaceChildren() {
    this.children = [];
    this.options = this.children;
    this.value = '';
  }
  addEventListener(name, callback) { this.listeners[name] = callback; }
}

async function setup(chunks, playbackError = false) {
  const ids = ['recording', 'start', 'status', 'playback-status', 'transcript', 'audio', 'timer',
    'timer-label', 'result', 'result-empty', 'model-used', 'intent', 'content-title', 'content',
    'citation', 'server-timing'];
  const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
  elements.audio.play = () => playbackError ? Promise.reject(new Error('blocked')) : Promise.resolve();
  const requests = [];
  const model = {value: 'Decision-1.1', locks: 0};
  const modelSelection = {
    value: () => model.value,
    lock: () => { model.locks++; },
    unlock: () => { model.locks--; },
  };
  let time = 0;
  const fetch = async (url, options) => {
    requests.push({url, options});
    if (url === '/recordings') {
      return {ok: true, json: async () => [{id: 'test-01', category: 'address_change', topic: 'moving'}]};
    }
    let index = 0;
    return {ok: true, body: {getReader: () => ({read: async () => {
      time += 250;
      return index < chunks.length
        ? {value: new TextEncoder().encode(chunks[index++]), done: false}
        : {done: true};
    }})}};
  };
  vm.runInNewContext(script, {
    document: {querySelector: selector => elements[selector.slice(1)], createElement: () => new Element()},
    window: {intentModelSelection: modelSelection},
    fetch, performance: {now: () => time}, setInterval: () => 1, clearInterval: () => {},
    TextDecoder, Uint8Array, Promise,
  });
  await new Promise(resolve => setImmediate(resolve));
  return {elements, requests, model, modelSelection};
}

test('renders intent, retrieved source citation, transcript and elapsed time', async () => {
  const events = [
    {type: 'ready'},
    {type: 'transcript', speaker: 'representative', text: 'Hello'},
    {type: 'match', model: 'gpt-6-luna', category: 'address_change', content_id: 'test-01', title: 'Source title',
      content: '<b>Fictional guidance</b>', endpoint_to_result_ms: 820},
    {type: 'finished', matched: true},
  ].map(event => JSON.stringify(event)).join('\n');
  const {elements, requests, model, modelSelection} = await setup([events.slice(0, 60), events.slice(60)]);
  model.value = 'gpt-6-luna';
  assert.equal(elements.audio.src, '/audio/test-01');
  await elements.start.listeners.click();
  assert.equal(requests[0].url, '/recordings');
  assert.equal(requests[1].url, '/run/test-01');
  assert.equal(requests[1].options.method, 'POST');
  assert.deepEqual(JSON.parse(requests[1].options.body), {model: 'gpt-6-luna'});
  assert.equal(model.locks, 0);
  assert.equal(elements['model-used'].textContent, 'gpt-6-luna');
  assert.equal(elements.intent.textContent, 'address change');
  assert.equal(elements.content.textContent, '<b>Fictional guidance</b>');
  assert.equal(elements.citation.children[0].href, '/sources/test-01');
  assert.equal(elements.citation.children[0].textContent, 'Source title [test-01]');
  assert.match(elements.transcript.textContent, /CSR: Hello/);
  assert.match(elements.timer.textContent, / s$/);
  assert.match(elements['timer-label'].textContent, /receiving this result/);
  assert.match(elements['server-timing'].textContent, /0.82 s/);
  assert.equal(elements.result.hidden, false);
  assert.equal(elements.start.disabled, false);
});

test('page scripts initialize together and the audio input button lists microphones', async () => {
  const elements = new Map();
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, new Element());
    return elements.get(selector);
  };
  let stopped = false;
  const context = vm.createContext({
    document: {querySelector: element, createElement: () => new Element()},
    window: {isSecureContext: true, addEventListener() {}},
    navigator: {mediaDevices: {
      getUserMedia: async () => ({getTracks: () => [{stop() { stopped = true; }}]}),
      enumerateDevices: async () => [{kind: 'audioinput', deviceId: 'mic', label: 'Microphone'}],
    }},
    fetch: async () => ({ok: true, json: async () => []}),
  });
  for (const source of [modelScript, script, liveScript, sopScript]) vm.runInContext(source, context);
  assert.equal(typeof element('#start').listeners.click, 'function');
  await element('#live-devices').listeners.click();
  assert.equal(element('#live-device').options[0].value, 'mic');
  assert.equal(element('#live-start').disabled, false);
  assert.equal(element('#live-devices').disabled, false);
  assert.equal(stopped, true);
  assert.match(element('#live-status').textContent, /Select a microphone/);
});

test('keeps the shared model selector locked until all active analyses finish', () => {
  const select = new Element();
  select.value = 'Decision-1.1';
  const window = {};
  vm.runInNewContext(modelScript, {
    document: {querySelector: () => select},
    window,
  });
  window.intentModelSelection.lock();
  window.intentModelSelection.lock();
  assert.equal(select.disabled, true);
  assert.equal(window.intentModelSelection.value(), 'Decision-1.1');
  window.intentModelSelection.unlock();
  assert.equal(select.disabled, true);
  window.intentModelSelection.unlock();
  assert.equal(select.disabled, false);
});

test('reports blocked playback and an empty result without hiding warnings', async () => {
  const events = [
    {type: 'warning', message: 'Search unavailable'},
    {type: 'finished', matched: false},
  ].map(event => JSON.stringify(event)).join('\n');
  const {elements} = await setup([events], true);
  await elements.start.listeners.click();
  assert.match(elements['playback-status'].textContent, /blocked/);
  assert.match(elements.status.textContent, /without a useful result.*Search unavailable/);
  assert.match(elements['timer-label'].textContent, /without a useful result/);
  assert.equal(elements.result.hidden, true);
});

test('reports an interrupted stream rather than treating it as success', async () => {
  const {elements} = await setup([JSON.stringify({type: 'ready'})]);
  await elements.start.listeners.click();
  assert.match(elements.status.textContent, /stream ended unexpectedly/);
  assert.match(elements['timer-label'].textContent, /analysis stopped/);
  assert.equal(elements.start.disabled, false);
});
