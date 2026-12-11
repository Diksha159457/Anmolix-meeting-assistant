/**
 * Sequential MP3 chunk player built on Web Audio API so chunks play gaplessly
 * and can be flushed/stopped instantaneously (<15ms).
 */
export class StreamingAudioPlayer {
  constructor({ onPlaybackChange, onBlockedChange, onError } = {}) {
    this.onPlaybackChange = onPlaybackChange;
    this.onBlockedChange = onBlockedChange;
    this.onError = onError;
    this.ctx = null;
    this.queue = [];
    this.isPlaying = false;
    this.activeSource = null;
    this.activeFallbackAudio = null;
    this.activeFallbackUrl = null;
    this.generation = 0;
    this.decodeChain = Promise.resolve();
  }

  _primeSilence(ctx) {
    try {
      const silent = ctx.createBuffer(1, 1, ctx.sampleRate || 44100);
      const src = ctx.createBufferSource();
      src.buffer = silent;
      src.connect(ctx.destination);
      src.start(0);
    } catch {
      // Ignore silent-prime errors when context is not yet unlocked
    }
  }

  async ensureContext({ prime = false } = {}) {
    if (!this.ctx || this.ctx.state === "closed") {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.ctx = new AudioCtx();
      this.ctx.onstatechange = () => {
        if (!this.ctx) return;
        if (this.ctx.state === "running") {
          this.onBlockedChange?.(false);
          if (this.queue.length > 0 && !this.isPlaying) {
            void this._playNext();
          }
        }
      };
    }
    if (this.ctx.state === "suspended" || this.ctx.state === "interrupted") {
      try {
        await this.ctx.resume();
      } catch (err) {
        console.warn("[AudioPlayer] AudioContext resume blocked:", err);
      }
    }
    if (prime && this.ctx.state === "running") {
      this._primeSilence(this.ctx);
      this.onBlockedChange?.(false);
    }
    return this.ctx;
  }

  async unlock() {
    const ctx = await this.ensureContext({ prime: true });
    if (ctx.state === "running") {
      this.onBlockedChange?.(false);
      if (this.queue.length > 0 && !this.isPlaying) {
        await this._playNext();
      }
      return true;
    }
    this.onBlockedChange?.(true);
    return false;
  }

  enqueueBase64Mp3(base64Audio) {
    if (!base64Audio) return Promise.resolve();
    const gen = this.generation;

    // Preserve strict chunk order even when decodeAudioData resolves asynchronously
    this.decodeChain = this.decodeChain
      .then(async () => {
        if (gen !== this.generation) return;
        const ctx = await this.ensureContext();

        const binary = atob(base64Audio);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i += 1) {
          bytes[i] = binary.charCodeAt(i);
        }

        try {
          const audioBuffer = await ctx.decodeAudioData(bytes.buffer.slice(0));
          if (gen !== this.generation) return;
          this.queue.push({ kind: "buffer", audioBuffer });
        } catch (decodeErr) {
          console.warn("[AudioPlayer] decodeAudioData failed, using HTMLAudio fallback:", decodeErr);
          if (gen !== this.generation) return;
          this.queue.push({ kind: "blob", bytes });
        }

        if (!this.isPlaying) {
          await this._playNext();
        }
      })
      .catch((err) => {
        console.error("[AudioPlayer] Failed to decode/play MP3 chunk:", err);
        this.onError?.(`Audio playback error: ${err.message}`);
      });

    return this.decodeChain;
  }

  _playFallbackBlob(bytes, gen) {
    const blob = new Blob([bytes], { type: "audio/mpeg" });
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    this.activeFallbackAudio = audio;
    this.activeFallbackUrl = url;
    this.isPlaying = true;
    this.onPlaybackChange?.(true);

    const cleanup = () => {
      if (this.activeFallbackUrl === url) {
        URL.revokeObjectURL(url);
        this.activeFallbackUrl = null;
      }
      if (this.activeFallbackAudio === audio) {
        this.activeFallbackAudio = null;
      }
    };

    audio.onended = () => {
      cleanup();
      if (gen !== this.generation) return;
      void this._playNext();
    };
    audio.onerror = () => {
      cleanup();
      if (gen !== this.generation) return;
      this.onError?.("Browser failed to decode AI audio.");
      void this._playNext();
    };

    audio.play().catch((err) => {
      cleanup();
      if (gen !== this.generation) return;
      this.isPlaying = false;
      this.onPlaybackChange?.(false);
      if (err?.name === "NotAllowedError") {
        this.queue.unshift({ kind: "blob", bytes });
        this.onBlockedChange?.(true);
      } else {
        this.onError?.(`Audio playback blocked: ${err.message}`);
      }
    });
  }

  async _playNext() {
    if (this.queue.length === 0) {
      this.isPlaying = false;
      this.activeSource = null;
      this.onPlaybackChange?.(false);
      return;
    }

    const gen = this.generation;
    const nextItem = this.queue[0];

    if (nextItem.kind === "blob") {
      this.queue.shift();
      this._playFallbackBlob(nextItem.bytes, gen);
      return;
    }

    const ctx = await this.ensureContext();
    if (gen !== this.generation) return;

    if (ctx.state !== "running") {
      this.isPlaying = false;
      this.activeSource = null;
      this.onBlockedChange?.(true);
      this.onPlaybackChange?.(false);
      return;
    }

    this.onBlockedChange?.(false);
    this.queue.shift();

    const source = ctx.createBufferSource();
    source.buffer = nextItem.audioBuffer;
    source.connect(ctx.destination);

    this.isPlaying = true;
    this.activeSource = source;
    this.onPlaybackChange?.(true);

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
    if (this.activeFallbackAudio) {
      try {
        this.activeFallbackAudio.onended = null;
        this.activeFallbackAudio.onerror = null;
        this.activeFallbackAudio.pause();
      } catch {
        // Ignore pause error
      }
      this.activeFallbackAudio = null;
    }
    if (this.activeFallbackUrl) {
      URL.revokeObjectURL(this.activeFallbackUrl);
      this.activeFallbackUrl = null;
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
