(() => {
  const el = name => document.querySelector(`#sop-${name}`);
  const turns = [];
  let pending;
  let generation = 0;
  let lastResponse = '';

  function sourceLink(item, parent) {
    if (!/^[a-z0-9_-]+$/.test(item.document_id) || !Array.isArray(item.pages) ||
        !item.pages.length || !item.pages.every(page => Number.isInteger(page) && page > 0)) {
      throw new Error('Invalid SOP source citation.');
    }
    const link = document.createElement('a');
    link.href = `/sop/sources/${encodeURIComponent(item.document_id)}#page=${item.pages[0]}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = `${item.document_title} | ${item.heading} | v${item.version} | effective ${item.effective_date} | PDF pages ${item.pages.join(', ')}`;
    parent.append(link);
  }

  function text(tag, value, parent) {
    const node = document.createElement(tag);
    node.textContent = value;
    parent.append(node);
    return node;
  }

  function sourceContent(markdown, parent) {
    // Tokenize only structural table tags; never parse source HTML or load its resources.
    const parts = markdown.split(/(<table\b[\s\S]*?<\/table>)/gi);
    for (const part of parts) {
      if (!/^<table\b/i.test(part)) {
        text('pre', part, parent);
        continue;
      }
      const table = document.createElement('table');
      const stack = [table];
      const inner = part.replace(/^<table\b[^>]*>/i, '').replace(/<\/table>$/i, '');
      for (const token of inner.split(/(<\/?(?:caption|thead|tbody|tfoot|tr|th|td)\b[^>]*>)/gi)) {
        const tag = token.match(/^<(\/?)(caption|thead|tbody|tfoot|tr|th|td)\b([^>]*)>$/i);
        if (!tag) {
          const decoded = token.replace(/&(amp|lt|gt|quot|apos|#\d+|#x[0-9a-f]+);/gi, (whole, entity) => {
            const named = {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'"};
            const key = entity.toLowerCase();
            if (named[key]) return named[key];
            const number = key.startsWith('#x') ? parseInt(key.slice(2), 16) : Number(key.slice(1));
            return number > 0 && number <= 0x10ffff && !(number >= 0xd800 && number <= 0xdfff)
              ? String.fromCodePoint(number) : whole;
          });
          stack.at(-1).append(document.createTextNode(decoded));
        } else if (tag[1]) {
          if (stack.length > 1 && stack.at(-1).nodeName.toLowerCase() === tag[2].toLowerCase()) stack.pop();
        } else {
          const safe = document.createElement(tag[2].toLowerCase());
          for (const attr of ['rowspan', 'colspan']) {
            const match = tag[3].match(new RegExp(`\\b${attr}\\s*=\\s*["']?(\\d+)["']?(?:\\s|$)`, 'i'));
            const value = match ? Number(match[1]) : 0;
            if (Number.isInteger(value) && value > 0 && value <= 100) safe.setAttribute(attr, value);
          }
          stack.at(-1).append(safe);
          stack.push(safe);
        }
      }
      parent.append(table);
    }
  }

  function section(item, parent, label) {
    const article = document.createElement('article');
    text('h3', `${label}: ${item.title}`, article);
    if (Object.keys(item.requires || {}).length) {
      text('p', `Applies to: ${Object.entries(item.requires).map(([key, value]) => `${key}: ${value}`).join(', ')}`, article);
    }
    sourceLink(item, article);
    sourceContent(item.markdown, article);
    for (const warning of item.warnings || []) text('p', warning, article);
    parent.append(article);
  }

  async function search() {
    pending?.abort();
    const mine = ++generation;
    pending = new AbortController();
    const query = el('query').value.trim();
    if (query.length < 3) {
      el('result').replaceChildren();
      el('status').textContent = 'Enter a customer request of at least three characters.';
      lastResponse = '';
      return;
    }
    const context = {};
    for (const key of ['product', 'state']) {
      if (el(key).value.trim()) context[key] = el(key).value.trim();
    }
    el('status').textContent = 'Retrieving source procedures...';
    el('result').hidden = true;
    try {
      const response = await fetch('/sop/query', {
        method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({query, context}), signal: pending.signal,
      });
      if (!response.ok) throw new Error(`SOP retrieval failed (HTTP ${response.status}); no procedure selected.`);
      const result = await response.json();
      if (mine !== generation) return;
      const signature = JSON.stringify(result);
      el('result').hidden = false;
      el('status').textContent = result.status === 'ready'
        ? 'Candidate source procedure found. Review applicability and dependencies.'
        : result.status === 'needs_context' ? 'More applicability context is required.'
          : 'No useful approved SOP was found.';
      if (signature === lastResponse) return;
      lastResponse = signature;
      el('result').replaceChildren();
      for (const warning of result.warnings) text('p', warning, el('result'));
      for (const question of result.questions) text('p', question, el('result'));
      if (result.primary) {
        section(result.primary, el('result'), 'Primary source section');
        for (const dep of result.primary.dependencies) section(dep, el('result'), 'Linked prerequisite');
      }
      for (const item of result.alternatives) {
        const details = document.createElement('details');
        const summary = text('summary', `Alternative: ${item.title}`, details);
        sourceLink(item, summary);
        if (item.markdown) {
          section(item, details, 'Alternative source section');
          for (const dep of item.dependencies) section(dep, details, 'Linked prerequisite');
        } else {
          text('p', 'Retrieved candidate, not a selected procedure. Confirm the request and applicability first.', details);
        }
        el('result').append(details);
      }
    } catch (error) {
      if (mine === generation && error.name !== 'AbortError') {
        el('result').replaceChildren();
        lastResponse = '';
        el('status').textContent = error.message;
      }
    }
  }

  el('search').addEventListener('click', search);
  for (const key of ['product', 'state']) el(key).addEventListener('change', search);
  window.sopAssistant = {
    reset() {
      turns.length = 0;
      pending?.abort();
      generation++;
      lastResponse = '';
      el('result').replaceChildren();
      if (el('live').checked) el('query').value = '';
      el('status').textContent = 'Ready for a fictional request.';
    },
    turn(event) {
      if (!el('live').checked) return;
      const now = performance.now();
      turns.push({speaker: event.speaker, text: event.text, at: now});
      while (turns.length && now - turns[0].at > 60000) turns.shift();
      el('query').value = turns.map(turn => `${turn.speaker}: ${turn.text}`).join('\n').slice(-12000);
      if (event.speaker === 'customer') search();
    },
  };
  fetch('/sop/status', {credentials: 'same-origin'}).then(async response => {
    if (!response.ok) throw new Error(`Unable to check SOP availability (HTTP ${response.status}).`);
    const state = await response.json();
    el('panel').hidden = !state.enabled;
  }).catch(error => {
    el('panel').hidden = false;
    el('search').disabled = true;
    el('status').textContent = error.message;
  });
})();
