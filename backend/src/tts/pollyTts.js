import { PollyClient, SynthesizeSpeechCommand } from "@aws-sdk/client-polly";
import { normalizeForSpeech } from "./textNormalizer.js";

const DEVANAGARI_RE = /[\u0900-\u097F]/;

async function streamToBuffer(audioStream) {
  if (!audioStream) return Buffer.alloc(0);
  if (typeof audioStream.transformToByteArray === "function") {
    const bytes = await audioStream.transformToByteArray();
    return Buffer.from(bytes);
  }
  const chunks = [];
  for await (const chunk of audioStream) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks);
}

/**
 * Lazy-initialized reusable Amazon Polly client (mirrors src/anmolix_clone/voice.py).
 * Uses Kajal (neural) in ap-south-1 for en-IN / hi-IN bilingual speech.
 */
export class PollyTtsClient {
  constructor(pollyConfig) {
    this.region = pollyConfig.region || "ap-south-1";
    this.accessKeyId = pollyConfig.accessKeyId || "";
    this.secretAccessKey = pollyConfig.secretAccessKey || "";
    this.voiceId = pollyConfig.voiceId || "Kajal";
    this.engine = pollyConfig.engine || "neural";
    this.defaultLanguage = pollyConfig.defaultLanguage || "en";
    this._client = null;
  }

  _getClient() {
    if (!this._client) {
      const opts = {
        region: this.region,
        maxAttempts: 2,
      };
      if (this.accessKeyId && this.secretAccessKey) {
        opts.credentials = {
          accessKeyId: this.accessKeyId,
          secretAccessKey: this.secretAccessKey,
        };
      }
      this._client = new PollyClient(opts);
    }
    return this._client;
  }

  resolveLanguageCode(text, explicitLang = "") {
    if (DEVANAGARI_RE.test(text)) return "hi-IN";
    const norm = (explicitLang || this.defaultLanguage || "en").toLowerCase();
    if (norm === "hi" || norm === "hi-in") return "hi-IN";
    return "en-IN";
  }

  async synthesizeSentenceMp3(rawText, { languageHint = "", abortSignal, onFirstByte } = {}) {
    const speechText = normalizeForSpeech(rawText);
    if (!speechText) {
      return { mp3Buffer: Buffer.alloc(0), speechText: "", languageCode: "en-IN" };
    }

    const languageCode = this.resolveLanguageCode(speechText, languageHint);
    const command = new SynthesizeSpeechCommand({
      Text: speechText,
      OutputFormat: "mp3",
      VoiceId: this.voiceId,
      Engine: this.engine,
      LanguageCode: languageCode,
    });

    const response = await this._getClient().send(command, { abortSignal });
    onFirstByte?.();
    const mp3Buffer = await streamToBuffer(response.AudioStream);
    return { mp3Buffer, speechText, languageCode };
  }
}
