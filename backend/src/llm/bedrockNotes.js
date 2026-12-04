import {
  BedrockRuntimeClient,
  ConverseStreamCommand,
} from "@aws-sdk/client-bedrock-runtime";

const NOTES_SYSTEM_PROMPT = `You are an accurate executive meeting note-taker for {owner_name} at {company_name}.
Analyze the meeting transcript and produce ONLY valid JSON with this exact schema:
{
  "summary": "2-4 sentence factual summary of what happened",
  "key_decisions": ["concise decision made during the meeting (only if explicitly stated)"],
  "action_items": ["Owner: task (only if explicitly stated in transcript)"],
  "open_questions": ["unresolved question raised in the meeting"]
}

Rules:
- Base every item strictly on the provided transcript and Q&A turns.
- Preserve speaker attribution (e.g. "[Host] Diksha: ..." or "[Guest] Rohan: ...") in action items and decisions when known.
- Never invent commitments, dates, pricing, or owners that were not explicitly spoken.
- If a list has no items, return [].
- Output raw JSON only, without Markdown fences or prose before or after.`;

function extractJsonObject(rawText) {
  let text = String(rawText || "").trim();
  const fenceMatch = text.match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);
  if (fenceMatch) {
    text = fenceMatch[1].trim();
  }
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  if (start !== -1 && end !== -1 && end > start) {
    return text.slice(start, end + 1);
  }
  return text;
}

export function parseNotesJson({ meetingId, rawText, modelId, inputTokens = 0, outputTokens = 0 }) {
  const cleaned = extractJsonObject(rawText);
  try {
    const payload = JSON.parse(cleaned);
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new Error("Notes payload is not a JSON object");
    }
    const toStringArray = (val) =>
      Array.isArray(val) ? val.map((x) => String(x).trim()).filter(Boolean) : [];

    return {
      meetingId,
      summary: String(payload.summary || "").trim() || "Meeting summary generated.",
      keyDecisions: toStringArray(payload.key_decisions || payload.key_points),
      actionItems: toStringArray(payload.action_items),
      openQuestions: toStringArray(payload.open_questions),
      modelId,
      inputTokens,
      outputTokens,
      generatedAtIso: new Date().toISOString(),
    };
  } catch {
    return {
      meetingId,
      summary: String(rawText || "").trim() || "Summary generated in unstructured format.",
      keyDecisions: [],
      actionItems: [],
      openQuestions: [],
      modelId,
      inputTokens,
      outputTokens,
      generatedAtIso: new Date().toISOString(),
    };
  }
}

export function formatNotesMarkdown(notes) {
  const listOrNone = (items) =>
    items && items.length > 0 ? items.map((item) => `- ${item}`).join("\n") : "- None";

  return [
    `# Anmolix Meeting Notes — ${notes.meetingId}`,
    `- **Generated:** ${notes.generatedAtIso}`,
    `- **Model:** \`${notes.modelId}\``,
    "",
    "## Summary",
    notes.summary,
    "",
    "## Key Decisions",
    listOrNone(notes.keyDecisions),
    "",
    "## Action Items",
    listOrNone(notes.actionItems),
    "",
    "## Open Questions",
    listOrNone(notes.openQuestions),
    "",
  ].join("\n");
}

export class BedrockNotesGenerator {
  constructor(config) {
    this.modelId = config.bedrockModelId;
    this.region = config.awsRegion;
    this.bearerToken = config.bedrockBearerToken;
    this.useFake = config.useFakeBedrock;
    this.ownerName = config.ownerName;
    this.companyName = config.companyName;
    this._client = null;
  }

  _getClient() {
    if (!this._client) {
      const opts = { region: this.region };
      if (this.bearerToken) {
        opts.authSchemePreference = ["httpBearerAuth"];
      }
      this._client = new BedrockRuntimeClient(opts);
    }
    return this._client;
  }

  async generate({ meetingId, utterances = [], qaTurns = [], ownerName }) {
    const resolvedOwner = ownerName || this.ownerName;
    if ((!utterances || utterances.length === 0) && (!qaTurns || qaTurns.length === 0)) {
      const emptyNotes = {
        meetingId,
        summary: "No transcript utterances were captured during this meeting.",
        keyDecisions: [],
        actionItems: [],
        openQuestions: [],
        modelId: this.modelId,
        inputTokens: 0,
        outputTokens: 0,
        generatedAtIso: new Date().toISOString(),
      };
      return { notes: emptyNotes, markdown: formatNotesMarkdown(emptyNotes) };
    }

    if (this.useFake) {
      const speakers = Array.from(new Set(utterances.map((u) => u.speaker || "Speaker")));
      const fakeNotes = {
        meetingId,
        summary: `Captured ${utterances.length} utterances from ${speakers.join(", ") || "participants"} for ${resolvedOwner}.`,
        keyDecisions: [],
        actionItems: [],
        openQuestions: [],
        modelId: "fake-local-summarizer",
        inputTokens: 0,
        outputTokens: 0,
        generatedAtIso: new Date().toISOString(),
      };
      return { notes: fakeNotes, markdown: formatNotesMarkdown(fakeNotes) };
    }

    const transcriptLines = utterances.map(
      (u) => `${u.attributedSpeaker || u.speaker || "Speaker"}: ${u.text}`
    );
    const qaLines = qaTurns.map(
      (q) =>
        `Q (${q.attributedSpeaker || q.speaker || "Participant"}): ${q.question}\n[AI] ${resolvedOwner} AI: ${q.answer}`
    );
    const combined = [
      "Meeting Transcript:",
      transcriptLines.length > 0 ? transcriptLines.join("\n") : "(none)",
      "",
      "AI Assistant Q&A Turns:",
      qaLines.length > 0 ? qaLines.join("\n") : "(none)",
    ].join("\n");

    const systemPrompt = NOTES_SYSTEM_PROMPT
      .replaceAll("{owner_name}", resolvedOwner)
      .replaceAll("{company_name}", this.companyName);

    const command = new ConverseStreamCommand({
      modelId: this.modelId,
      system: [{ text: systemPrompt }],
      messages: [
        {
          role: "user",
          content: [{ text: `Generate structured notes from this session:\n\n${combined}` }],
        },
      ],
      inferenceConfig: {
        temperature: 0.1,
        maxTokens: 1200,
      },
    });

    const response = await this._getClient().send(command);
    const chunks = [];
    let inputTokens = 0;
    let outputTokens = 0;

    if (response.stream) {
      for await (const event of response.stream) {
        if (event.contentBlockDelta?.delta?.text) {
          chunks.push(event.contentBlockDelta.delta.text);
        } else if (event.metadata?.usage) {
          inputTokens = Number(event.metadata.usage.inputTokens ?? inputTokens);
          outputTokens = Number(event.metadata.usage.outputTokens ?? outputTokens);
        }
      }
    }

    const notes = parseNotesJson({
      meetingId,
      rawText: chunks.join(""),
      modelId: this.modelId,
      inputTokens,
      outputTokens,
    });
    return { notes, markdown: formatNotesMarkdown(notes) };
  }
}
