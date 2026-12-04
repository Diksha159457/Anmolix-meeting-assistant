/**
 * In-memory query response + pre-synthesized Polly phrase cache.
 * Structured so Step 3 DynamoDB / S3 caching can implement the same interface.
 */

export function normalizeCacheQuery(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export class InMemoryResponseCache {
  constructor({ maxQueryEntries = 256, maxPhraseEntries = 256 } = {}) {
    this.maxQueryEntries = maxQueryEntries;
    this.maxPhraseEntries = maxPhraseEntries;
    this.queryCache = new Map();
    this.phraseAudioCache = new Map();
    this.counters = {
      queryHits: 0,
      queryMisses: 0,
      phraseHits: 0,
      phraseMisses: 0,
    };
  }

  _queryKey({ kbVersion, language, query }) {
    const norm = normalizeCacheQuery(query);
    if (!norm) return "";
    return `${kbVersion || "default"}::${(language || "en").toLowerCase()}::${norm}`;
  }

  _phraseKey({ voiceId, languageCode, speechText }) {
    const norm = String(speechText || "").trim();
    if (!norm) return "";
    return `${voiceId || "Kajal"}::${languageCode || "en-IN"}::${norm}`;
  }

  getQueryResult({ kbVersion, language, query }) {
    const key = this._queryKey({ kbVersion, language, query });
    if (!key) return null;
    const hit = this.queryCache.get(key);
    if (!hit) {
      this.counters.queryMisses += 1;
      return null;
    }
    this.counters.queryHits += 1;
    // Refresh insertion order for LRU behavior
    this.queryCache.delete(key);
    this.queryCache.set(key, hit);
    return hit;
  }

  setQueryResult({ kbVersion, language, query, result }) {
    const key = this._queryKey({ kbVersion, language, query });
    if (!key || !result) return;
    if (this.queryCache.has(key)) {
      this.queryCache.delete(key);
    } else if (this.queryCache.size >= this.maxQueryEntries) {
      const oldestKey = this.queryCache.keys().next().value;
      if (oldestKey !== undefined) this.queryCache.delete(oldestKey);
    }
    this.queryCache.set(key, {
      ...result,
      cachedAtIso: new Date().toISOString(),
    });
  }

  getPhraseAudio({ voiceId, languageCode, speechText }) {
    const key = this._phraseKey({ voiceId, languageCode, speechText });
    if (!key) return null;
    const hit = this.phraseAudioCache.get(key);
    if (!hit) {
      this.counters.phraseMisses += 1;
      return null;
    }
    this.counters.phraseHits += 1;
    return hit;
  }

  setPhraseAudio({ voiceId, languageCode, speechText, mp3Buffer }) {
    const key = this._phraseKey({ voiceId, languageCode, speechText });
    if (!key || !mp3Buffer || mp3Buffer.length === 0) return;
    if (this.phraseAudioCache.has(key)) {
      this.phraseAudioCache.delete(key);
    } else if (this.phraseAudioCache.size >= this.maxPhraseEntries) {
      const oldestKey = this.phraseAudioCache.keys().next().value;
      if (oldestKey !== undefined) this.phraseAudioCache.delete(oldestKey);
    }
    this.phraseAudioCache.set(key, Buffer.from(mp3Buffer));
  }

  stats() {
    return {
      ...this.counters,
      queryEntries: this.queryCache.size,
      phraseEntries: this.phraseAudioCache.size,
    };
  }
}
