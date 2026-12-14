const expectedOrigin = "https://bolkeresolve-shopvoice-staging.onrender.com";
let targetUrl;

try {
  targetUrl = new URL(process.env.STAGING_URL || "");
} catch {
  throw new Error("STAGING_URL must be the exact HTTPS ShopVoice staging origin.");
}

if (
  targetUrl.origin !== expectedOrigin ||
  targetUrl.pathname !== "/" ||
  targetUrl.search ||
  targetUrl.hash ||
  targetUrl.username ||
  targetUrl.password
) {
  throw new Error("Health monitor is locked to the exact HTTPS ShopVoice staging origin.");
}

const baseUrl = targetUrl.origin;

async function get(path) {
  const response = await fetch(baseUrl + path, {
    headers: { "cache-control": "no-cache" },
    signal: AbortSignal.timeout(15_000),
  });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return { response, data, text };
}

function requireCheck(condition, message) {
  if (!condition) throw new Error(message);
}

const health = await get("/api/health");
requireCheck(health.response.status === 200, `Health endpoint returned HTTP ${health.response.status}.`);
requireCheck(health.data?.ok === true, "Application health flag is not true.");
requireCheck(health.data?.database_ready === true, "Primary database is not ready.");
requireCheck(health.data?.voice_confirmation_storage_ready === true, "Encrypted voice-confirmation storage is not ready.");
requireCheck(health.data?.authentication_required === true, "Authentication is not required on staging.");
requireCheck(health.data?.accounts_enabled === true, "Account registration is disabled on staging.");
requireCheck(health.data?.mode === "staging-auth-protected", `Unexpected app mode: ${health.data?.mode || "missing"}.`);
requireCheck(health.data?.voice_access_allowed === false, "Unauthenticated voice access must remain disabled.");
requireCheck(health.data?.voice_input_configured === false, "Voice input must remain disabled on staging.");

const config = await get("/api/config");
requireCheck(config.response.status === 200, `Config endpoint returned HTTP ${config.response.status}.`);
requireCheck(config.data?.environment === "staging", "The public configuration does not identify the staging environment.");
requireCheck(config.data?.guided_voice_enabled === false, "Guided voice must remain disabled.");
requireCheck(config.data?.voice_provider_configured === false, "No live speech provider should be configured on staging.");

const anonymousCases = await get("/api/cases");
requireCheck(anonymousCases.response.status === 401, `Anonymous case access returned HTTP ${anonymousCases.response.status}, expected 401.`);

const homepage = await get("/");
requireCheck(homepage.response.status === 200, `Homepage returned HTTP ${homepage.response.status}.`);
requireCheck(homepage.text.includes("STAGING ENVIRONMENT") && homepage.text.includes("SYNTHETIC DATA ONLY"), "Staging-only warning marker is missing from the homepage HTML.");

console.log("PASS: staging application and PostgreSQL readiness");
console.log("PASS: encrypted confirmation storage readiness");
console.log("PASS: authentication and anonymous case-access safeguards");
console.log("PASS: staging environment and synthetic-data warning");
console.log("PASS: voice provider and guided voice remain disabled");
console.log(`Observed deployment revision: ${health.data.deployment_revision || "unknown"}`);
