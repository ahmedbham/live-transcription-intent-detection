class CaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.input = [];
    this.position = 0;
    this.output = [];
    this.capturing = false;
    this.finished = false;
    this.pending = 0;
    this.samples = 0;
    this.speaker = options?.processorOptions?.speaker ?? 0;
    this.port.onmessage = event => {
      if (event.data === 'start' && !this.finished) {
        this.capturing = true;
      } else if (event.data === 'ack') {
        this.pending--;
      } else if (event.data?.type === 'speaker' && !this.finished) {
        if (!this.flushAudio()) return;
        this.speaker = event.data.speaker;
        this.port.postMessage({type: 'speaker_changed', speaker: this.speaker});
      } else if (event.data === 'flush') {
        this.finished = true;
        if (!this.flushAudio()) return;
        this.port.postMessage({type: 'flushed'});
      }
    };
  }

  send() {
    if (this.pending >= 50) {
      this.finished = true;
      this.port.postMessage({type: 'overload'});
      return false;
    }
    const bytes = new ArrayBuffer(960);
    const view = new DataView(bytes);
    this.output.forEach((value, index) => {
      const sample = Math.max(-1, Math.min(1, value));
      view.setInt16(index * 2, sample < 0 ? sample * 32768 : sample * 32767, true);
    });
    this.output = [];
    this.pending++;
    this.port.postMessage({type: 'audio', speaker: this.speaker, bytes}, [bytes]);
    return true;
  }

  flushAudio() {
    while (this.position < this.input.length && this.samples < 120 * 24000) {
      this.output.push(this.input[Math.floor(this.position)]);
      this.samples++;
      this.position += sampleRate / 24000;
      if (this.output.length === 480 && !this.send()) return false;
    }
    this.input = [];
    this.position = 0;
    if (this.output.length) {
      while (this.output.length < 480) this.output.push(0);
      if (!this.send()) return false;
    }
    return true;
  }

  process(inputs) {
    if (!this.capturing || this.finished) return true;
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    this.input.push(...channel);
    const step = sampleRate / 24000;
    while (this.position + 1 < this.input.length) {
      const index = Math.floor(this.position);
      const fraction = this.position - index;
      this.output.push(this.input[index] * (1 - fraction) + this.input[index + 1] * fraction);
      this.samples++;
      this.position += step;
      if (this.output.length === 480 && !this.send()) return true;
      if (this.samples >= 120 * 24000) {
        this.finished = true;
        this.input = [];
        this.position = 0;
        this.port.postMessage({type: 'limit'});
        return true;
      }
    }
    const consumed = Math.min(Math.floor(this.position), this.input.length - 1);
    this.input.splice(0, consumed);
    this.position -= consumed;
    return true;
  }
}

registerProcessor('capture-pcm', CaptureProcessor);
