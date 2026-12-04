/**
 * AudioWorkletProcessor that downsamples mic input to 16 kHz mono Int16 PCM
 * and emits 512-sample (32 ms) buffers matching Silero VAD window size.
 */
class Pcm16DownsampleProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.outBuffer = new Int16Array(512);
    this.outIndex = 0;
    this.srcOffset = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }

    const channel = input[0];
    const ratio = sampleRate / this.targetRate;

    if (Math.abs(ratio - 1) < 0.001) {
      for (let i = 0; i < channel.length; i += 1) {
        this._pushSample(channel[i]);
      }
      return true;
    }

    // Linear interpolation resampling to 16 kHz
    let pos = this.srcOffset;
    while (pos < channel.length) {
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const s0 = channel[idx];
      const s1 = idx + 1 < channel.length ? channel[idx + 1] : s0;
      const sample = s0 + (s1 - s0) * frac;
      this._pushSample(sample);
      pos += ratio;
    }
    this.srcOffset = pos - channel.length;
    return true;
  }

  _pushSample(floatVal) {
    const clamped = Math.max(-1, Math.min(1, floatVal));
    this.outBuffer[this.outIndex] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    this.outIndex += 1;

    if (this.outIndex >= this.outBuffer.length) {
      const copy = this.outBuffer.slice();
      this.port.postMessage(copy.buffer, [copy.buffer]);
      this.outIndex = 0;
    }
  }
}

registerProcessor("pcm16-downsample-processor", Pcm16DownsampleProcessor);
