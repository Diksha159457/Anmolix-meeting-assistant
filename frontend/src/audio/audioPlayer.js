/**
 * Sequential MP3 chunk player built on Web Audio API so chunks play gaplessly
 * and can be flushed/stopped instantaneously (<15ms).
 */
export class StreamingAudioPlayer {
  constructor({ onPlaybackChange } = {}) {
    this.onPlaybackChange = onPlaybackChange;
    this.ctx = null;
    this.queue = [];
    this.isPlaying = false;
    this.activeSource = null;
    this.generation = 0;
    this.decodeChain = Promise.resolve();
  }

  async ensureContext() {
    if (!this.ctx || this.ctx.state === "closed") {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AudioCtx();
    }
    if (this.ctx.state === "suspended") {
      try {
        await this.ctx.resume();
      } catch (err) {
        console.warn("[AudioPlayer] AudioContext resume blocked:", err);
      }
    }
    return this.ctx;
  }

  enqueueBase64Mp3(base64Audio) {
    if (!base64Audio) return Promise.resolve();
    const gen = this.generation;

    // Preserve strict chunk order even when decodeAudioData resolves asynchronously
    this.decodeChain = this.decodeChain
      .then(async () => {
        if (gen !== this.generation) return;
        const ctx = await this.ensureContext();
        if (ctx.state !== "running") {
          console.warn("[AudioPlayer] AudioContext state is:", ctx.state);
        }

        const binary = atob(base64Audio);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i += 1) {
          bytes[i] = binary.charCodeAt(i);
        }

        const audioBuffer = await ctx.decodeAudioData(bytes.buffer.slice(0));
        if (gen !== this.generation) return;

        this.queue.push(audioBuffer);
        if (!this.isPlaying) {
          await this._playNext();
        }
      })
      .catch((err) => {
        console.error("[AudioPlayer] Failed to decode/play MP3 chunk:", err);
      });

    return this.decodeChain;
  }

  async _playNext() {
    if (this.queue.length === 0) {
      this.isPlaying = false;
      this.activeSource = null;
      this.onPlaybackChange?.(false);
      return;
    }

    const ctx = await this.ensureContext();
    const buffer = this.queue.shift();
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);

    this.isPlaying = true;
    this.activeSource = source;
    this.onPlaybackChange?.(true);

    const gen = this.generation;
    source.onended = () => {
      if (gen !== this.generation) return;
      if (this.activeSource === source) {
        this.activeSource = null;
      }
      void this._playNext();
    };
    source.start(0);
  }

  flush() {
    this.generation += 1;
    this.queue = [];
    if (this.activeSource) {
      try {
        this.activeSource.onended = null;
        this.activeSource.stop(0);
      } catch {
        // Ignore already-stopped source
      }
      this.activeSource = null;
    }
    if (this.isPlaying) {
      this.isPlaying = false;
      this.onPlaybackChange?.(false);
    }
  }

  close() {
    this.flush();
    if (this.ctx) {
      void this.ctx.close();
      this.ctx = null;
    }
  }
}
