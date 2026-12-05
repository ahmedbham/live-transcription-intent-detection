const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '..', 'transcription_demo', 'static', 'sop.js'), 'utf8');

class Element {
  constructor(name = 'div') {
    this.nodeName = name.toUpperCase();
    this.nodeType = 1;
    this.children = [];
    this.childNodes = this.children;
    this.listeners = {};
    this.attributes = {};
    this.value = '';
    this.checked = false;
  }
  append(child) { this.children.push(child); }
  replaceChildren() { this.children.length = 0; }
  addEventListener(name, handler) { this.listeners[name] = handler; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
}

const tick = () => new Promise(resolve => setImmediate(resolve));
function setup(queryFetch) {
  const elements = new Map();
  const el = key => {
    if (!elements.has(key)) elements.set(key, new Element());
    return elements.get(key);
  };
  const window = {};
  const requests = [];
  vm.runInNewContext(script, {
    document: {
      querySelector: selector => el(selector.slice(5)),
      createElement: name => new Element(name),
      createTextNode: value => ({nodeType: 3, textContent: value}),
    },
    window, AbortController, performance: {now: () => 1},
    fetch: async (url, options) => {
      if (url === '/sop/status') return {ok: true, json: async () => ({enabled: true})};
      requests.push(options);
      return queryFetch(options);
    },
  });
  return {el, window, requests};
}

const procedure = {
  procedure_id: 'p', document_id: 'source', document_title: 'Source',
  title: 'Source section', heading: 'Heading', version: '1', effective_date: '2025-01-01',
  pages: [1, 2], markdown: '<script>not executable</script>', requires: {}, warnings: [], dependencies: [],
};
const ready = {status: 'ready', primary: procedure, alternatives: [], warnings: [], questions: []};
const response = result => ({ok: true, json: async () => result});

test('SOP renderer uses text and rebuilds tables without active attributes or elements', async () => {
  const {el} = setup(async () => response({...ready, primary: {
    ...procedure, markdown: 'source <img onerror=bad()>\n<table><tr><td onclick="bad()" rowspan="10000" colspan="2">12 visits<img src="https://invalid.test/x"></td></tr></table>footnote',
  }}));
  await tick();
  assert.equal(el('panel').hidden, false);
  el('query').value = 'needle treatment';
  await el('search').listeners.click();
  const article = el('result').children[0];
  assert.equal(article.children[1].href, '/sop/sources/source#page=1');
  assert.match(article.children[2].textContent, /<img onerror/);
  const rebuilt = article.children[3];
  assert.equal(rebuilt.nodeName, 'TABLE');
  const row = rebuilt.children.find(child => child.nodeName === 'TR');
  const cell = row.children.find(child => child.nodeName === 'TD');
  assert.deepEqual(cell.attributes, {colspan: '2'});
  assert.equal(cell.children[0].textContent, '12 visits<img src="https://invalid.test/x">');
  assert.ok(cell.children.every(child => child.nodeType === 3));
});

test('live SOP refinement searches only Customer turns and suppresses stale responses', async () => {
  const waiting = [];
  const {el, window, requests} = setup(() => new Promise(resolve => waiting.push(resolve)));
  el('live').checked = true;
  window.sopAssistant.turn({speaker: 'representative', text: 'Which request?'});
  assert.equal(requests.length, 0);
  window.sopAssistant.turn({speaker: 'customer', text: 'I moved'});
  window.sopAssistant.turn({speaker: 'customer', text: 'mail only'});
  assert.equal(requests.length, 2);
  assert.equal(requests[0].signal.aborted, true);
  waiting[1](response(ready));
  await tick();
  waiting[0](response({...ready, primary: {...procedure, title: 'stale'}}));
  await tick();
  assert.match(el('result').children[0].children[0].textContent, /Source section/);
  assert.match(JSON.parse(requests[1].body).query, /representative: Which request/);
  window.sopAssistant.reset();
  assert.equal(el('result').children.length, 0);
  assert.equal(el('query').value, '');
});

test('missing context and errors never leave a selected source visible', async () => {
  let result = ready;
  const {el} = setup(async () => result ? response(result) : {ok: false, status: 503});
  el('query').value = 'acupuncture benefit';
  await el('search').listeners.click();
  result = {status: 'needs_context', primary: null, alternatives: [], warnings: [], questions: ['Confirm state']};
  await el('search').listeners.click();
  assert.equal(el('result').children.length, 1);
  assert.equal(el('result').children[0].textContent, 'Confirm state');
  result = null;
  await el('search').listeners.click();
  assert.equal(el('result').children.length, 0);
  assert.match(el('status').textContent, /503/);
});
