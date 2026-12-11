import path from "node:path";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "..", "..");

dotenv.config({ path: path.join(REPO_ROOT, ".env"), override: false });

function normalizeEnvAliases() {
  const region = process.env.AWS_REGION || process.env.AWS_DEFAULT_REGION || "ap-south-1";
  process.env.AWS_REGION = region;
  process.env.AWS_DEFAULT_REGION = process.env.AWS_DEFAULT_REGION || region;

  // Support either AWS_BEARER_TOKEN_BEDROCK or BEDROCK_API_KEY in .env
  const bearerToken = process.env.AWS_BEARER_TOKEN_BEDROCK || process.env.BEDROCK_API_KEY || "";
  if (bearerToken && !process.env.AWS_BEARER_TOKEN_BEDROCK) {
    process.env.AWS_BEARER_TOKEN_BEDROCK = bearerToken;
  }
}

normalizeEnvAliases();

function normalizeSttWorkerWsUrl(rawValue, fallback = "ws://127.0.0.1:8001/ws/stt") {
  const withoutFragment = String(rawValue || "").split("#")[0].trim();
  if (!withoutFragment) return fallback;

  let withScheme = withoutFragment;
  if (/^https?:\/\//i.test(withScheme)) {
    withScheme = withScheme.replace(/^http/i, "ws");
  } else if (!/^wss?:\/\//i.test(withScheme)) {
    const isLocal = /^(localhost|127\.0\.0\.1)(:|\/|$)/i.test(withScheme);
    withScheme = `${isLocal ? "ws" : "wss"}://${withScheme}`;
  }

  try {
    const parsed = new URL(withScheme);
    parsed.hash = "";
    if (!parsed.pathname || parsed.pathname === "/") {
      parsed.pathname = "/ws/stt";
    }
    return parsed.toString();
  } catch {
    return withScheme;
  }
}

export function loadConfig() {
  const awsRegion = process.env.AWS_REGION || process.env.AWS_DEFAULT_REGION || "ap-south-1";
  const bedrockModelId =
    process.env.BEDROCK_MODEL_ID ||
    process.env.MODEL_ID ||
    "meta.llama3-70b-instruct-v1:0";
  const bedrockBearerToken =
    process.env.AWS_BEARER_TOKEN_BEDROCK || process.env.BEDROCK_API_KEY || "";

  return {
    port: Number(process.env.PORT || process.env.BACKEND_PORT || 8080),
    sttWorkerWsUrl: normalizeSttWorkerWsUrl(process.env.STT_WORKER_WS_URL),
    awsRegion,
    bedrockModelId,
    bedrockBearerToken,
    bedrockKbId: (process.env.BEDROCK_KB_ID || "").trim(),
    bedrockGuardrailId: (process.env.BEDROCK_GUARDRAIL_ID || "").trim(),
    bedrockGuardrailVersion: (process.env.BEDROCK_GUARDRAIL_VERSION || "DRAFT").trim(),
    useFakeBedrock: (process.env.ANMOLIX_FAKE_BEDROCK || "false").toLowerCase() === "true",
    localKbDir: process.env.LOCAL_KB_DIR || path.resolve(__dirname, "..", "kb"),
    minKbScore: Number(process.env.MIN_KB_SCORE || 0.2),
    polly: {
      region: process.env.POLLY_REGION || awsRegion,
      accessKeyId: (process.env.POLLY_AWS_ACCESS_KEY_ID || "").trim(),
      secretAccessKey: (process.env.POLLY_AWS_SECRET_ACCESS_KEY || "").trim(),
      voiceId: process.env.POLLY_VOICE_ID || "Kajal",
      engine: process.env.POLLY_ENGINE || "neural",
      defaultLanguage: process.env.POLLY_DEFAULT_LANGUAGE || "en",
    },
    ownerName: process.env.ANMOLIX_OWNER_NAME || "Diksha",
    companyName: process.env.ANMOLIX_COMPANY_NAME || "Anmolix",
    requireWakeWord: (process.env.REQUIRE_WAKE_WORD || "false").toLowerCase() === "true",
    qaCooldownMs: Number(process.env.ANMOLIX_QA_COOLDOWN_SECONDS || 1) * 1000,
  };
}
