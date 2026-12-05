const liveElements = Object.fromEntries([
  'devices', 'device', 'speaker', 'start', 'stop', 'status', 'timer', 'timer-label',
  'transcript', 'result', 'result-empty', 'model-used', 'intent', 'title', 'content', 'citation', 'server-timing',
  'level', 'audio-status', 'progress',
].map(name => [name, document.querySelector(`#live-${name}`)]));
let liveSession = null;
const liveModelSelection = window.intentModelSelection;

function liveControls(busy) {
  liveElements.devices.disabled = busy;
  liveElements.device.disabled = busy || !liveElements.device.options.length;
  liveElements.speaker.disabled = busy;
  liveElements.start.disabled = busy || !liveElements.device.options.length;
  liveElements.stop.disabled = !busy;
}

liveElements.devices.addEventListener('click', async () => {
  let temporary;
  liveElements.devices.disabled = true;
  try {
    if (!navigator.mediaDevices || !window.isSecureContext) {
      throw new Error('Audio capture requires HTTPS or localhost and a supported browser.');
    }
    temporary = await navigator.mediaDevices.getUserMedia({audio: true});
    const devices = (await navigator.mediaDevices.enumerateDevices())
      .filter(device => device.kind === 'audioinput' && device.deviceId);
    liveElements.device.replaceChildren();
    for (const device of devices) {
      const option = document.createElement('option');
      option.value = device.deviceId;
      option.textContent = device.label || `Audio input ${liveElements.device.options.length + 1}`;
      liveElements.device.append(option);
    }
    liveElements.status.textContent = devices.length
      ? 'Select a microphone and the first speaker.' : 'An audio input is required.';
  } catch (error) {
    liveElements.status.textContent = `Unable to list inputs: ${error.message}`;
  } finally {
    if (temporary) temporary.getTracks().forEach(track => track.stop());
    liveControls(false);
  }
});

function liveCleanup(session) {
  if (session.cleaned) return;
  session.cleaned = true;
  clearInterval(session.interval);
  clearInterval(session.monitor);
  clearTimeout(session.flushTimer);
  clearTimeout(session.limitTimer);
  liveElements.level.value = 0;
  for (const source of session.sources) source.disconnect();
  for (const stream of session.streams) stream.getTracks().forEach(track => track.stop());
  if (session.context) session.context.close().catch(() => {
    liveElements.status.textContent += ' Audio cleanup failed.';
  });
  if (session.socket && session.socket.readyState < WebSocket.CLOSING) session.socket.close();
  if (liveSession === session) {
    liveSession = null;
    liveControls(false);
  }
  liveModelSelection.unlock();
}

function liveStopTimer(session) {
  if (session.interval) {
    liveElements.timer.textContent = `${((performance.now() - session.started) / 1000).toFixed(1)} s`;
    clearInterval(session.interval);
    session.interval = null;
  }
}

function liveFail(session, message) {
  if (session.cleaned) return;
  liveStopTimer(session);
  liveElements.status.textContent = `Live session failed: ${message}`;
  if (!session.matched) liveElements['result-empty'].textContent = 'Processing did not complete.';
  liveCleanup(session);
}

function liveProgress(session) {
  liveElements.progress.textContent = `Audio frames sent: ${session.sentFrames}; server received: ${session.receivedFrames}; speech segments: ${session.segments}; transcript turns: ${session.turns}.`;
}

function liveMonitor(session) {
  if (session.cleaned || session.stopping) return;
  const now = performance.now();
  if (session.context.state !== 'running') {
    liveFail(session, 'The browser audio engine stopped running. Check your audio device and restart live capture.');
    return;
  }
  if (now - session.lastFrameAt > 5000) {
    liveFail(session, 'The microphone capture produced no audio frames for five seconds. Check browser microphone access and try another input.');
    return;
  }
  const db = session.peak > 0 ? 20 * Math.log10(session.peak) : -Infinity;
  liveElements.level.value = Math.max(0, Math.min(1, (db + 60) / 60));
  session.peak = 0;
  if (session.streams.some(stream => stream.getAudioTracks().some(track => track.muted))) {
    liveElements['audio-status'].textContent = 'The microphone reports muted. Check the headset mute/boom and operating-system microphone settings.';
  } else if (now - session.lastSignalAt > 3000) {
    liveElements['audio-status'].textContent = 'Microphone is silent or very quiet. Check headset mute/boom, input volume, or select another microphone.';
  } else {
    liveElements['audio-status'].textContent = `Microphone input: ${Number.isFinite(db) ? `${db.toFixed(0)} dBFS` : 'silent'}. The meter measures sound, not recognized speech.`;
  }
  liveProgress(session);
}

function liveSendFrame(session, speaker, bytes) {
  if (session.cleaned || session.serverStopping) return false;
  if (session.socket.readyState !== WebSocket.OPEN || session.socket.bufferedAmount > 64000) {
    liveFail(session, 'The audio connection is not keeping up; no audio was silently discarded.');
    return false;
  }
  const frame = new Uint8Array(961);
  frame[0] = speaker;
  frame.set(new Uint8Array(bytes), 1);
  try {
    session.socket.send(frame);
    const view = new DataView(bytes);
    let squares = 0;
    for (let i = 0; i < view.byteLength; i += 2) squares += (view.getInt16(i, true) / 32768) ** 2;
    const rms = Math.sqrt(squares / (view.byteLength / 2));
    session.peak = Math.max(session.peak, rms);
    session.lastFrameAt = performance.now();
    if (rms >= 0.001) session.lastSignalAt = session.lastFrameAt;
    session.sentFrames++;
    return true;
  } catch {
    liveFail(session, 'Unable to send captured audio.');
    return false;
  }
}

function liveSendSpeaker(session, speaker) {
  if (session.cleaned || session.serverStopping) return false;
  if (session.socket.readyState !== WebSocket.OPEN || session.socket.bufferedAmount > 64000) {
    liveFail(session, 'The audio connection is not keeping up.');
    return false;
  }
  try {
    session.socket.send(JSON.stringify({type: 'speaker', speaker}));
    return true;
  } catch {
    liveFail(session, 'Unable to select the speaker.');
    return false;
  }
}

function liveStopCapture(session, flush) {
  if (session.stopping || session.cleaned) return;
  session.stopping = true;
  clearInterval(session.monitor);
  liveElements.level.value = 0;
  liveElements['audio-status'].textContent = 'Microphone capture stopped.';
  liveElements.stop.disabled = true;
  liveElements.speaker.disabled = true;
  for (const source of session.sources) source.disconnect();
  for (const stream of session.streams) stream.getTracks().forEach(track => track.stop());
  if (!flush) return;
  session.flushes = session.nodes.length;
  session.flushTimer = setTimeout(() => liveFail(session, 'Audio capture could not be finalized.'), 2000);
  for (const node of session.nodes) node.port.postMessage('flush');
}

function liveEvent(session, event) {
  if (event.type === 'ready') {
    if (session.stopping) return;
    if (!liveSendSpeaker(session, session.speaker)) return;
    session.started = performance.now();
    session.lastFrameAt = session.lastSignalAt = session.started;
    for (let i = 0; i < session.sources.length; i++) session.sources[i].connect(session.filters[i]);
    for (const node of session.nodes) node.port.postMessage('start');
    session.interval = setInterval(() => {
      liveElements.timer.textContent = `${((performance.now() - session.started) / 1000).toFixed(1)} s`;
    }, 100);
    session.monitor = setInterval(() => liveMonitor(session), 500);
    session.limitTimer = setTimeout(() => liveStopCapture(session, true), 119000);
    liveElements.stop.disabled = false;
    liveElements.speaker.disabled = false;
    liveElements.status.textContent = 'Listening for intent; capture stops after two minutes.';
  } else if (event.type === 'stopping') {
    session.serverStopping = true;
    clearTimeout(session.limitTimer);
    clearTimeout(session.flushTimer);
    liveStopCapture(session, false);
    if (event.reason === 'time_limit' && !session.stopSent) {
      session.warning = 'Some captured audio may not have been processed before the time limit.';
    }
    liveElements.status.textContent = `Capture stopped; finishing pending transcription and detection...${session.warning ? ` Warning: ${session.warning}` : ''}`;
  } else if (event.type === 'audio_received') {
    session.receivedFrames = event.frames;
    liveProgress(session);
  } else if (event.type === 'transcribing') {
    session.segments++;
    liveProgress(session);
  } else if (event.type === 'transcript') {
    session.turns++;
    liveProgress(session);
    liveElements.transcript.textContent += `${event.speaker === 'representative' ? 'CSR' : 'Customer'}: ${event.text}\n`;
    window.sopAssistant?.turn(event);
  } else if (event.type === 'match') {
    if (!/^[a-z0-9_-]+$/.test(event.content_id)) {
      liveFail(session, 'The result has an invalid source identifier.');
      return;
    }
    session.matched = true;
    liveStopTimer(session);
    liveElements['timer-label'].textContent = 'Elapsed from starting live capture to receiving this result.';
    liveElements['model-used'].textContent = event.model || session.model;
    liveElements.intent.textContent = event.category.replaceAll('_', ' ');
    liveElements.title.textContent = event.title;
    liveElements.content.textContent = event.content;
    liveElements.citation.textContent = 'Source: ';
    const link = document.createElement('a');
    link.href = `/sources/${encodeURIComponent(event.content_id)}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = `${event.title} [${event.content_id}]`;
    liveElements.citation.append(link);
    liveElements['server-timing'].textContent = event.endpoint_to_result_ms == null
      ? 'Server endpoint-to-result time unavailable.'
      : `Server endpoint-to-result: ${(event.endpoint_to_result_ms / 1000).toFixed(2)} s.`;
    liveElements.result.hidden = false;
    liveElements['result-empty'].hidden = true;
    liveElements.status.textContent = session.stopping
      ? 'Useful guidance found; finishing pending transcription...'
      : 'Useful guidance found; transcription continues until capture stops.';
  } else if (event.type === 'warning') {
    session.warning = event.message;
    liveElements.status.textContent = `Analysis warning: ${event.message}`;
  } else if (event.type === 'error') {
    liveFail(session, event.message);
  } else if (event.type === 'finished') {
    liveStopTimer(session);
    if (!session.matched) {
      liveElements['timer-label'].textContent = 'Elapsed until live analysis finished without a useful result.';
      liveElements['result-empty'].textContent = 'No useful result was found.';
    }
    liveElements.status.textContent = `Live analysis complete.${session.warning ? ` Warning: ${session.warning}` : ''}`;
    liveCleanup(session);
  }
}

async function liveLoadWorklet(context) {
  let response;
  try {
    response = await fetch('/static/capture-worklet.js', {
      credentials: 'same-origin', mode: 'same-origin', redirect: 'error',
      cache: 'no-store', signal: AbortSignal.timeout(15000),
    });
  } catch {
    throw new Error('Unable to download the audio module. Check your private-network connection and sign in again.');
  }
  if (response.status === 401 || response.status === 403) {
    throw new Error('Audio module access was denied. Sign in again with an account authorized for this app.');
  }
  if (!response.ok) throw new Error(`Unable to download the audio module (HTTP ${response.status}).`);
  const contentType = (response.headers.get('content-type') || '').split(';')[0].trim().toLowerCase();
  if (!/^(text|application)\/(javascript|ecmascript)$/.test(contentType)) {
    throw new Error('The audio module response was not JavaScript. Sign in again and reload the page.');
  }
  const moduleUrl = URL.createObjectURL(await response.blob());
  try {
    await context.audioWorklet.addModule(moduleUrl);
  } catch {
    throw new Error('The downloaded audio module could not be initialized. Reload the page and check browser audio-worklet support.');
  } finally {
    URL.revokeObjectURL(moduleUrl);
  }
}

liveElements.start.addEventListener('click', async () => {
  if (liveSession) return;
  const session = {
    streams: [], sources: [], filters: [], nodes: [], speaker: liveElements.speaker.value,
    model: liveModelSelection.value(),
    sentFrames: 0, receivedFrames: 0, segments: 0, turns: 0, peak: 0,
  };
  liveSession = session;
  window.sopAssistant?.reset();
  liveModelSelection.lock();
  liveControls(true);
  liveElements.stop.disabled = true;
  liveElements.transcript.textContent = '';
  liveElements.result.hidden = true;
  liveElements['result-empty'].hidden = false;
  liveElements['result-empty'].textContent = 'Waiting for a useful result...';
  liveElements.timer.textContent = '0.0 s';
  liveElements['timer-label'].textContent = 'Elapsed from live capture until a useful result arrives.';
  liveElements.level.value = 0;
  liveElements['audio-status'].textContent = 'Waiting for microphone audio...';
  liveProgress(session);
  liveElements.status.textContent = 'Opening the microphone...';
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {deviceId: {exact: liveElements.device.value}, channelCount: 1, echoCancellation: false,
        noiseSuppression: false, autoGainControl: false},
    });
    if (session.cleaned) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    session.streams.push(stream);
    for (const track of stream.getAudioTracks()) {
      track.addEventListener('ended', () => liveFail(session, 'The microphone was disconnected.'));
    }
    session.context = new AudioContext();
    await liveLoadWorklet(session.context);
    if (session.cleaned) return;
    const mute = session.context.createGain();
    mute.gain.value = 0;
    mute.connect(session.context.destination);
    session.streams.forEach(stream => {
      const source = session.context.createMediaStreamSource(stream);
      const filter = session.context.createBiquadFilter();
      filter.type = 'lowpass';
      filter.frequency.value = 10000;
      const node = new AudioWorkletNode(session.context, 'capture-pcm', {
        processorOptions: {speaker: session.speaker === 'customer' ? 0 : 1},
      });
      node.addEventListener('processorerror', () => liveFail(session, 'The audio capture processor failed. Reload the page and restart live capture.'));
      filter.connect(node);
      node.connect(mute);
      node.port.onmessage = event => {
        if (event.data.type === 'audio' && liveSendFrame(session, event.data.speaker, event.data.bytes)) {
          node.port.postMessage('ack');
        }
        if (event.data.type === 'overload') liveFail(session, 'Audio capture could not keep up.');
        if (event.data.type === 'limit') liveStopCapture(session, true);
        if (event.data.type === 'speaker_changed' && !session.serverStopping && !session.cleaned) {
          const speaker = event.data.speaker === 0 ? 'customer' : 'representative';
          if (!liveSendSpeaker(session, speaker)) return;
          session.speaker = speaker;
          if (!session.stopping) {
            liveElements.speaker.disabled = false;
            liveElements.status.textContent = `${speaker === 'customer' ? 'Customer' : 'CSR'} selected; ready for the next turn.`;
          }
        }
        if (event.data.type === 'flushed' && --session.flushes === 0 && !session.serverStopping) {
          clearTimeout(session.flushTimer);
          try {
            session.socket.send('{"type":"stop"}');
            session.stopSent = true;
          } catch {
            liveFail(session, 'Unable to finish the audio connection.');
          }
        }
      };
      session.sources.push(source);
      session.filters.push(filter);
      session.nodes.push(node);
    });
    await session.context.resume();
    if (session.cleaned) return;
    const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
    session.socket = new WebSocket(
      `${scheme}//${location.host}/live?model=${encodeURIComponent(session.model)}`,
      'live-pcm-v2',
    );
    session.socket.onopen = () => { liveElements.status.textContent = 'Preparing transcription...'; };
    session.socket.onmessage = message => {
      try {
        liveEvent(session, JSON.parse(message.data));
      } catch {
        liveFail(session, 'The server sent an invalid event.');
      }
    };
    session.socket.onerror = () => liveFail(session, 'Unable to open the live connection (another session may be active).');
    session.socket.onclose = () => {
      if (!session.cleaned) liveFail(session, 'The live connection ended unexpectedly.');
    };
  } catch (error) {
    liveFail(session, error.message);
  }
});

liveElements.speaker.addEventListener('change', () => {
  const session = liveSession;
  if (!session || session.cleaned || session.stopping) return;
  liveElements.speaker.disabled = true;
  liveElements.status.textContent = 'Switching speakers; wait before speaking...';
  session.nodes[0].port.postMessage({
    type: 'speaker', speaker: liveElements.speaker.value === 'customer' ? 0 : 1,
  });
});

liveElements.stop.addEventListener('click', () => {
  if (liveSession) liveStopCapture(liveSession, true);
});

window.addEventListener('pagehide', () => {
  if (liveSession) liveCleanup(liveSession);
});
