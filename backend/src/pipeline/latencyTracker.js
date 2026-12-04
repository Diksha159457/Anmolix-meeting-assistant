import { performance } from "node:perf_hooks";

/**
 * Captures T0_speech_end through T7_audio_tx_start for every conversational turn.
 */
export class TurnLatencyTracker {
  constructor({ turnId, t0SpeechEndEpochMs, t1SttDoneEpochMs, sttMs }) {
    this.turnId = turnId;
    this.createdPerf = performance.now();
    this.t0EpochMs = t0SpeechEndEpochMs || Date.now();
    this.t1EpochMs = t1SttDoneEpochMs || Date.now();
    this.sttMs = typeof sttMs === "number" ? sttMs : Math.max(0, this.t1EpochMs - this.t0EpochMs);

    // Offset so every downstream perf_counter stage aligns cleanly from T0_speech_end
    this.marksPerf = {
      T0_speech_end: 0,
      T1_stt_done: this.sttMs,
    };
    this.epochMarks = {
      T0_speech_end: this.t0EpochMs,
      T1_stt_done: this.t1EpochMs,
    };
  }

  _elapsedFromT0Ms() {
    return Number((this.sttMs + (performance.now() - this.createdPerf)).toFixed(2));
  }

  mark(stageName) {
    if (this.marksPerf[stageName] !== undefined) return;
    this.marksPerf[stageName] = this._elapsedFromT0Ms();
    this.epochMarks[stageName] = Date.now();
  }

  summarize(extra = {}) {
    const m = this.marksPerf;
    const diff = (later, earlier) =>
      m[later] !== undefined && m[earlier] !== undefined
        ? Number((m[later] - m[earlier]).toFixed(2))
        : null;

    return {
      turnId: this.turnId,
      timestampsEpochMs: { ...this.epochMarks },
      relativeMsFromT0: { ...m },
      stageDurationsMs: {
        stt: diff("T1_stt_done", "T0_speech_end"),
        kbRetrieval: diff("T2_kb_done", "T1_stt_done"),
        llmFirstToken: diff("T3_llm_first_token", "T2_kb_done"),
        firstSentence: diff("T4_first_sentence", "T3_llm_first_token"),
        ttsFirstSentence: diff("T6_tts_sentence_done", "T5_tts_first_byte"),
        e2eFirstAudioTx: m.T7_audio_tx_start ?? null,
      },
      ...extra,
    };
  }
}
