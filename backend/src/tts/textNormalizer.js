const ACRONYM_EXPANSIONS = new Map([
  ["AI", "A I"],
  ["API", "A P I"],
  ["APIs", "A P Is"],
  ["AWS", "A W S"],
  ["CPU", "C P U"],
  ["GPU", "G P U"],
  ["KB", "knowledge base"],
  ["LLM", "L L M"],
  ["PoC", "proof of concept"],
  ["POC", "proof of concept"],
  ["RAG", "rag"],
  ["SLA", "S L A"],
  ["STT", "speech to text"],
  ["TTS", "text to speech"],
  ["UI", "U I"],
  ["VAD", "V A D"],
]);

/**
 * Clean LLM output into natural spoken text before sending to Amazon Polly.
 */
export function normalizeForSpeech(rawText) {
  let text = String(rawText || "");

  // Strip Markdown links [label](url) -> label
  text = text.replace(/\[([^\]]+)\]\((?:[^)]+)\)/g, "$1");
  // Strip headings, bold/italic markers, code ticks, and bullet prefixes
  text = text.replace(/^#{1,6}\s+/gm, "");
  text = text.replace(/[*_`~]/g, "");
  text = text.replace(/^\s*[-•]\s+/gm, "");

  // Expand currency and common symbols cleanly for Indian English / Hindi
  text = text.replace(/₹\s*(\d[\d,]*)/g, "$1 rupees");
  text = text.replace(/\$\s*(\d[\d,]*)/g, "$1 dollars");
  text = text.replace(/(\d+(?:\.\d+)?)\s*%/g, "$1 percent");
  text = text.replace(/\s*&\s*/g, " and ");
  text = text.replace(/—|–/g, ", ");

  // Expand technical acronyms as standalone tokens
  text = text.replace(/\b([A-Za-z]{2,5})\b/g, (match) => {
    return ACRONYM_EXPANSIONS.get(match) ?? match;
  });

  // Collapse whitespace
  return text.replace(/\s+/g, " ").trim();
}

/**
 * Buffers streaming LLM tokens and emits complete sentences as soon as a boundary arrives.
 */
export class SentenceStreamSplitter {
  constructor({ minSentenceChars = 20 } = {}) {
    this.minSentenceChars = minSentenceChars;
    this.buffer = "";
  }

  push(tokenText) {
    if (!tokenText) return [];
    this.buffer += tokenText;

    const sentences = [];
    const boundaryRe = /([.!?।]+(?:\s+|$)|\n+)/g;

    let lastCut = 0;
    let match;
    while ((match = boundaryRe.exec(this.buffer)) !== null) {
      const endIdx = match.index + match[0].length;
      const candidate = this.buffer.slice(lastCut, endIdx).trim();

      // Avoid splitting tiny fragments like "Dr." or "1."
      if (candidate.length >= this.minSentenceChars) {
        sentences.push(candidate);
        lastCut = endIdx;
      }
    }

    if (lastCut > 0) {
      this.buffer = this.buffer.slice(lastCut);
    }
    return sentences;
  }

  flush() {
    const tail = this.buffer.trim();
    this.buffer = "";
    return tail ? [tail] : [];
  }
}
