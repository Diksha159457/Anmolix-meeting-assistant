import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import {
  BedrockAgentRuntimeClient,
  RetrieveCommand,
} from "@aws-sdk/client-bedrock-agent-runtime";

const STOP_WORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
  "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on",
  "or", "our", "please", "tell", "that", "the", "this", "to", "us", "was",
  "we", "what", "when", "where", "which", "who", "why", "will", "with", "you",
]);

function tokenize(text) {
  return (text || "")
    .toLowerCase()
    .replace(/[^a-z0-9\u0900-\u097f\s]/g, " ")
    .split(/\s+/)
    .filter((tok) => tok.length >= 2 && !STOP_WORDS.has(tok));
}

function splitIntoChunks(text, maxChars = 600) {
  const cleaned = String(text || "").trim();
  if (!cleaned) return [];
  if (cleaned.length <= maxChars) return [cleaned];

  const paragraphs = cleaned.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const chunks = [];
  let current = "";

  for (const para of paragraphs) {
    if ((current + "\n\n" + para).trim().length <= maxChars) {
      current = current ? `${current}\n\n${para}` : para;
    } else {
      if (current) chunks.push(current);
      current = para;
    }
  }
  if (current) chunks.push(current);
  return chunks;
}

/**
 * Local JSON/Markdown/TXT Knowledge Base retriever used until BEDROCK_KB_ID is configured.
 * Scores chunks by normalized lexical + bigram overlap so irrelevant queries fail closed.
 */
export class LocalJsonKbRetriever {
  constructor({ kbDir, minScore = 0.2 } = {}) {
    this.kbDir = kbDir;
    this.minScore = minScore;
    this.chunks = [];
    this.reload();
  }

  get sourceName() {
    return "local-kb";
  }

  get kbVersion() {
    return this._kbVersion || "local-empty";
  }

  reload() {
    this.chunks = [];
    const hash = crypto.createHash("sha256");
    if (!this.kbDir || !fs.existsSync(this.kbDir)) {
      this._kbVersion = "local-empty";
      return;
    }
    const entries = fs.readdirSync(this.kbDir).sort();
    for (const entry of entries) {
      const fullPath = path.join(this.kbDir, entry);
      if (!fs.statSync(fullPath).isFile()) continue;

      if (entry.endsWith(".json")) {
        const rawJson = fs.readFileSync(fullPath, "utf8");
        hash.update(entry).update(rawJson);
        const parsed = JSON.parse(rawJson);
        const docs = Array.isArray(parsed) ? parsed : parsed.documents || [];
        for (const doc of docs) {
          const textParts = splitIntoChunks(doc.content || doc.text || "");
          textParts.forEach((chunkText, idx) => {
            this.chunks.push({
              id: `${doc.id || entry}#${idx}`,
              title: doc.title || entry,
              owner: doc.owner || "",
              visibility: doc.visibility || "shared",
              text: chunkText,
              tokens: new Set(tokenize(`${doc.title || ""} ${chunkText}`)),
              lowerText: `${doc.title || ""} ${chunkText}`.toLowerCase(),
            });
          });
        }
      } else if (entry.endsWith(".md") || entry.endsWith(".txt")) {
        const raw = fs.readFileSync(fullPath, "utf8");
        hash.update(entry).update(raw);
        const parts = splitIntoChunks(raw);
        parts.forEach((chunkText, idx) => {
          this.chunks.push({
            id: `${entry}#${idx}`,
            title: entry,
            owner: "",
            visibility: "shared",
            text: chunkText,
            tokens: new Set(tokenize(chunkText)),
            lowerText: chunkText.toLowerCase(),
          });
        });
      }
    }
    this._kbVersion = `local-${hash.digest("hex").slice(0, 12)}`;
  }

  listDocumentsSummary() {
    return this.chunks.map((c) => ({
      id: c.id,
      title: c.title,
      visibility: c.visibility,
      preview: c.text.slice(0, 140),
    }));
  }

  async retrieve(query, { ownerName = "", topK = 4, minScore } = {}) {
    const threshold = minScore ?? this.minScore;
    const queryTokens = tokenize(query);
    if (queryTokens.length === 0) {
      return { source: this.sourceName, chunks: [] };
    }

    const normalizedOwner = ownerName.trim().toLowerCase();
    const visible = this.chunks.filter(
      (c) =>
        c.visibility === "shared" ||
        (normalizedOwner && c.owner.trim().toLowerCase() === normalizedOwner)
    );

    const uniqueQueryTokens = Array.from(new Set(queryTokens));
    const scored = [];

    for (const chunk of visible) {
      let hits = 0;
      for (const tok of uniqueQueryTokens) {
        if (chunk.tokens.has(tok) || chunk.lowerText.includes(tok)) {
          hits += 1;
        }
      }
      if (hits === 0) continue;

      // Recall ratio against query terms + mild bonus for matching multi-word phrases
      const recall = hits / uniqueQueryTokens.length;
      let bigramBonus = 0;
      for (let i = 0; i < queryTokens.length - 1; i += 1) {
        const pair = `${queryTokens[i]} ${queryTokens[i + 1]}`;
        if (chunk.lowerText.includes(pair)) {
          bigramBonus += 0.12;
        }
      }
      const score = Math.min(1.0, Number((recall * 0.88 + bigramBonus).toFixed(4)));
      if (score >= threshold) {
        scored.push({
          id: chunk.id,
          title: chunk.title,
          text: chunk.text,
          score,
        });
      }
    }

    scored.sort((a, b) => b.score - a.score);
    return {
      source: this.sourceName,
      chunks: scored.slice(0, topK),
    };
  }
}

/**
 * AWS Bedrock Knowledge Bases retriever (swap-in once BEDROCK_KB_ID is configured).
 */
export class BedrockKbRetriever {
  constructor({ knowledgeBaseId, region, minScore = 0.5, bearerToken = "" }) {
    this.knowledgeBaseId = knowledgeBaseId;
    this.minScore = minScore;
    const clientConfig = { region };
    if (bearerToken) {
      clientConfig.authSchemePreference = ["httpBearerAuth"];
    }
    this.client = new BedrockAgentRuntimeClient(clientConfig);
  }

  get sourceName() {
    return "bedrock-kb";
  }

  get kbVersion() {
    return `bedrock-${this.knowledgeBaseId}`;
  }

  async retrieve(query, { ownerName = "", topK = 4, minScore } = {}) {
    const cleaned = (query || "").trim();
    if (!cleaned) {
      return { source: this.sourceName, chunks: [] };
    }
    const threshold = minScore ?? this.minScore;

    const filterClauses = [{ equals: { key: "visibility", value: "shared" } }];
    if (ownerName.trim()) {
      filterClauses.unshift({ equals: { key: "owner", value: ownerName.trim() } });
    }

    const command = new RetrieveCommand({
      knowledgeBaseId: this.knowledgeBaseId,
      retrievalQuery: { text: cleaned },
      retrievalConfiguration: {
        vectorSearchConfiguration: {
          numberOfResults: topK,
          filter: filterClauses.length > 1 ? { orAll: filterClauses } : filterClauses[0],
        },
      },
    });

    const resp = await this.client.send(command);
    const chunks = [];
    for (const item of resp.retrievalResults || []) {
      const score = Number(item.score ?? 0);
      const text = String(item.content?.text || "").trim();
      if (text && score >= threshold) {
        chunks.push({
          id: item.location?.s3Location?.uri || `kb-${chunks.length}`,
          title: item.location?.s3Location?.uri || "Bedrock KB",
          text,
          score: Number(score.toFixed(4)),
        });
      }
    }
    return { source: this.sourceName, chunks };
  }
}

export function createKbRetriever(config) {
  if (config.bedrockKbId) {
    return new BedrockKbRetriever({
      knowledgeBaseId: config.bedrockKbId,
      region: config.awsRegion,
      minScore: config.minKbScore,
      bearerToken: config.bedrockBearerToken,
    });
  }
  return new LocalJsonKbRetriever({
    kbDir: config.localKbDir,
    minScore: config.minKbScore,
  });
}
