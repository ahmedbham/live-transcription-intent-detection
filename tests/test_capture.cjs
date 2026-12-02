const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'capture-worklet.js'), 'utf8');

function processor(rate, start = true) {
  let Processor;
  const messages = [];
  class AudioWorkletProcessor {
    constructor() { this.port = {postMessage: message => messages.push(message)}; }
  }
  vm.runInNewContext(script, {
    AudioWorkletProcessor, sampleRate: rate, ArrayBuffer, DataView, Math,
    registerProcessor: (_name, value) => { Processor = value; },
  });
  const node = new Processor();
  if (start) node.port.onmessage({data: 'start'});
  return {node, messages};
}

test('does not buffer or emit input until explicitly started', () => {
  const {node, messages} = processor(48000, false);
  for (let i = 0; i < 1000; i++) node.process([[new Float32Array(128).fill(0.5)]]);
  assert.equal(messages.length, 0);
  assert.equal(node.samples, 0);
  assert.equal(node.input.length, 0);
  assert.equal(node.output.length, 0);
  node.port.onmessage({data: 'start'});
  for (let i = 0; i < 8; i++) node.process([[new Float32Array(128).fill(-0.5)]]);
  assert.equal(messages.length, 1);
  assert.ok(new DataView(messages[0].bytes).getInt16(0, true) < 0);
});

for (const rate of [24000, 44100, 48000]) {
  test(`resamples ${rate} Hz into 20 ms PCM frames and flushes once`, () => {
    const {node, messages} = processor(rate);
    for (let offset = 0; offset < rate; offset += 128) {
      const length = Math.min(128, rate - offset);
      const samples = Float32Array.from({length}, (_, i) => 0.5 * Math.sin(2 * Math.PI * 440 * (offset + i) / rate));
      node.process([[samples]]);
    }
    node.port.onmessage({data: 'flush'});
    const frames = messages.filter(message => message.type === 'audio');
    assert.equal(frames.length, 50);
    assert.ok(frames.every(frame => frame.bytes.byteLength === 960));
    const values = frames.flatMap(frame => {
      const view = new DataView(frame.bytes);
      return Array.from({length: 480}, (_, i) => view.getInt16(i * 2, true));
    });
    const crossings = values.slice(1).filter((value, i) => values[i] <= 0 && value > 0).length;
    assert.ok(crossings >= 439 && crossings <= 441);
    assert.equal(messages.at(-1).type, 'flushed');
    assert.equal(node.process([[new Float32Array(128)]]), true);
  });
}

test('stops rather than accumulating unbounded worklet messages', () => {
  const {node, messages} = processor(48000);
  for (let offset = 0; offset < 96000; offset += 128) {
    node.process([[new Float32Array(128)]]);
  }
  assert.equal(messages.filter(message => message.type === 'audio').length, 50);
  assert.equal(messages.filter(message => message.type === 'overload').length, 1);
});

test('flushes the old speaker before switching and never relabels queued audio', () => {
  const {node, messages} = processor(24000);
  node.process([[new Float32Array(128).fill(0.5)]]);
  node.port.onmessage({data: {type: 'speaker', speaker: 1}});
  node.process([[new Float32Array(128).fill(-0.5)]]);
  node.port.onmessage({data: 'flush'});
  assert.deepEqual(messages.map(message => [message.type, message.speaker]),
    [['audio', 0], ['speaker_changed', 1], ['audio', 1], ['flushed', undefined]]);
  assert.ok(new DataView(messages[0].bytes).getInt16(0, true) > 0);
  assert.ok(new DataView(messages[2].bytes).getInt16(0, true) < 0);
});

test('flush does not capture past the two-minute sample limit', () => {
  const {node, messages} = processor(24000);
  node.samples = 120 * 24000 - 1;
  node.input = [0.5, 0.5];
  node.port.onmessage({data: 'flush'});
  assert.equal(node.samples, 120 * 24000);
  const view = new DataView(messages[0].bytes);
  assert.ok(view.getInt16(0, true) > 0);
  assert.equal(view.getInt16(2, true), 0);
});

test('capture stops at two minutes even if the page timer is delayed', () => {
  const {node, messages} = processor(24000);
  let observed = 0;
  for (let offset = 0; offset < 120 * 24000 + 256; offset += 128) {
    node.process([[new Float32Array(128)]]);
    while (observed < messages.length) {
      if (messages[observed++].type === 'audio') node.port.onmessage({data: 'ack'});
    }
  }
  assert.equal(messages.filter(message => message.type === 'audio').length, 6000);
  assert.equal(messages.filter(message => message.type === 'limit').length, 1);
  node.port.onmessage({data: 'flush'});
  assert.equal(messages.at(-1).type, 'flushed');
  assert.equal(messages.filter(message => message.type === 'audio').length, 6000);
});
