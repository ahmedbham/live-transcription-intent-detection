const select = document.querySelector('#recording');
const start = document.querySelector('#start');
const status = document.querySelector('#status');
const playbackStatus = document.querySelector('#playback-status');
const transcript = document.querySelector('#transcript');
const audio = document.querySelector('#audio');
const timer = document.querySelector('#timer');
const timerLabel = document.querySelector('#timer-label');
const result = document.querySelector('#result');
const resultEmpty = document.querySelector('#result-empty');
const modelUsed = document.querySelector('#model-used');
const intent = document.querySelector('#intent');
const contentTitle = document.querySelector('#content-title');
const content = document.querySelector('#content');
const citation = document.querySelector('#citation');
const serverTiming = document.querySelector('#server-timing');
const modelSelection = window.intentModelSelection;

function chooseRecording() {
  audio.src = `/audio/${encodeURIComponent(select.value)}`;
  playbackStatus.textContent = 'Use the audio controls to listen, or select Play and analyze.';
}

async function init() {
  try {
    const response = await fetch('/recordings');
    if (!response.ok) throw new Error(`Unable to load recordings (HTTP ${response.status}).`);
    for (const item of await response.json()) {
      const option = document.createElement('option');
      option.value = item.id;
      option.textContent = `${item.category.replaceAll('_', ' ')}: ${item.topic}`;
      select.append(option);
    }
    select.disabled = start.disabled = !select.options.length;
    status.textContent = start.disabled ? 'No recordings found.' : 'Ready.';
    if (!start.disabled) chooseRecording();
  } catch (error) {
    status.textContent = error.message;
  }
}

select.addEventListener('change', chooseRecording);
start.addEventListener('click', async () => {
  start.disabled = select.disabled = true;
  const selectedModel = modelSelection.value();
  modelSelection.lock();
  transcript.textContent = '';
  result.hidden = true;
  resultEmpty.hidden = false;
  resultEmpty.textContent = 'Waiting for a useful result...';
  status.textContent = 'Connecting to the analysis service...';
  playbackStatus.textContent = 'Starting playback...';
  const started = performance.now();
  const updateTimer = () => { timer.textContent = `${((performance.now() - started) / 1000).toFixed(1)} s`; };
  updateTimer();
  timerLabel.textContent = 'Elapsed from starting analysis until a useful result arrives.';
  let interval = setInterval(updateTimer, 100);
  let matched = false;
  let finished = false;
  let fatal = false;
  let warnings = 0;
  let lastError = '';
  const stopTimer = () => {
    if (interval !== null) {
      updateTimer();
      clearInterval(interval);
      interval = null;
    }
  };

  try {
    audio.currentTime = 0;
    const playing = audio.play();
    Promise.resolve(playing).then(() => {
      playbackStatus.textContent = 'Playing the recording. Audio controls do not control analysis.';
    }).catch(() => {
      playbackStatus.textContent = 'Playback was blocked. Use the audio controls to listen; analysis continues independently.';
    });

    const response = await fetch(`/run/${encodeURIComponent(select.value)}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({model: selectedModel}),
    });
    if (!response.ok) throw new Error(`Processing failed (HTTP ${response.status}).`);
    if (!response.body) throw new Error('The analysis response has no event stream.');
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    function handleEvent(line) {
      if (!line.trim()) return;
      const event = JSON.parse(line);
      if (event.type === 'ready') status.textContent = 'Listening for intent and retrieving guidance...';
      if (event.type === 'transcript') {
        const speaker = event.speaker === 'representative' ? 'CSR' : 'Customer';
        transcript.textContent += `${speaker}: ${event.text}\n`;
      }
      if (event.type === 'match') {
        if (typeof event.content_id !== 'string' || !/^[a-z0-9_-]+$/.test(event.content_id)) {
          throw new Error('The result has an invalid source identifier.');
        }
        matched = true;
        stopTimer();
        timerLabel.textContent = 'Elapsed from starting analysis to receiving this result.';
        modelUsed.textContent = event.model || selectedModel;
        intent.textContent = event.category.replaceAll('_', ' ');
        contentTitle.textContent = event.title;
        content.textContent = event.content;
        citation.textContent = 'Source: ';
        const link = document.createElement('a');
        link.href = `/sources/${encodeURIComponent(event.content_id)}`;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = `${event.title} [${event.content_id}]`;
        citation.append(link);
        serverTiming.textContent = event.endpoint_to_result_ms == null
          ? 'Server endpoint-to-result time unavailable.'
          : `Server endpoint-to-result: ${(event.endpoint_to_result_ms / 1000).toFixed(2)} s.`;
        resultEmpty.hidden = true;
        result.hidden = false;
        status.textContent = 'Useful guidance found; the transcript will continue until the recording ends.';
      }
      if (event.type === 'warning' || event.type === 'error') {
        warnings++;
        lastError = event.message;
        fatal ||= event.type === 'error';
        status.textContent = `${event.type === 'error' ? 'Analysis error' : 'Analysis warning'}: ${event.message}`;
      }
      if (event.type === 'finished') {
        finished = true;
        if (!matched) {
          stopTimer();
          timerLabel.textContent = 'Elapsed until analysis finished without a useful result.';
          resultEmpty.textContent = 'No useful result was found.';
        }
        status.textContent = `${matched ? 'Analysis complete with a result.' : 'Analysis complete without a useful result.'}${warnings ? ` ${warnings} warning(s): ${lastError}` : ''}`;
      }
    }

    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), {stream: !done});
      const lines = buffer.split('\n');
      buffer = lines.pop();
      for (const line of lines) handleEvent(line);
      if (done) {
        if (buffer.trim()) handleEvent(buffer);
        break;
      }
    }
    if (!finished) throw new Error(fatal ? lastError : 'The analysis stream ended unexpectedly.');
  } catch (error) {
    status.textContent = `Analysis failed: ${error.message}`;
    if (!matched) resultEmpty.textContent = 'Analysis did not produce a result.';
    if (!matched) timerLabel.textContent = 'Elapsed until analysis stopped.';
  } finally {
    stopTimer();
    start.disabled = select.disabled = false;
    modelSelection.unlock();
  }
});

init();
