import { randomBytes, randomUUID } from "node:crypto";

const baseUrl = (process.env.STAGING_URL || "").replace(/\/$/, "");
const allowedHost = "bolkeresolve-shopvoice-staging.onrender.com";
if (!baseUrl.startsWith("https://") || !baseUrl.includes(allowedHost)) {
  throw new Error("This security test is locked to the HTTPS ShopVoice staging hostname.");
}
const origin = baseUrl;
const timeoutMs = 30_000;
const contexts = [];

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

async function request(path, { ctx, method = "GET", json, headers = {}, body, originHeader = "same" } = {}) {
  const requestHeaders = new Headers(headers);
  if (ctx?.cookie) requestHeaders.set("cookie", ctx.cookie);
  if (originHeader === "same") requestHeaders.set("origin", origin);
  else if (originHeader) requestHeaders.set("origin", originHeader);
  if (json !== undefined) {
    requestHeaders.set("content-type", "application/json");
    body = JSON.stringify(json);
  }
  const response = await fetch(baseUrl + path, {
    method,
    headers: requestHeaders,
    body,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const raw = await response.text();
  let data = null;
  try { data = raw ? JSON.parse(raw) : null; } catch { data = raw; }
  return { response, data };
}

async function register(label) {
  const password = `Tenant-Isolation-${randomBytes(32).toString("base64url")}!8A`;
  const email = `shopvoice-isolation+${Date.now()}-${randomUUID().slice(0, 8)}@${label}.example.com`;
  const result = await request("/api/auth/register", {
    method: "POST",
    json: { email, password },
    originHeader: "same",
  });
  assert(result.response.status === 201, `Account ${label} registration failed: HTTP ${result.response.status}.`);
  assert(result.data?.verification_required === false, "Staging unexpectedly requires email verification.");
  const setCookies = typeof result.response.headers.getSetCookie === "function"
    ? result.response.headers.getSetCookie()
    : [result.response.headers.get("set-cookie") || ""];
  const cookie = setCookies.map(value => value.split(";", 1)[0]).filter(Boolean).join("; ");
  assert(cookie.includes("bolke_session="), `Account ${label} did not receive a session cookie.`);
  const ctx = { label, password, email, cookie, caseId: "", evidenceId: "" };
  contexts.push(ctx);
  return ctx;
}

async function createSyntheticCase(ctx) {
  const created = await request("/api/cases", {
    ctx,
    method: "POST",
    json: {
      issue_type: "Synthetic tenant isolation QA",
      merchant: `Synthetic Merchant ${ctx.label}`,
      amount: 1,
      payment_date: "",
      language_code: "hi-IN",
      payment_status: "pending",
      description: `Synthetic account ${ctx.label} test data for staging tenant isolation. Contains no customer or payment credentials.`,
      voice_input: false,
    },
  });
  assert(created.response.status === 201, `Case creation for ${ctx.label} failed: HTTP ${created.response.status}.`);
  ctx.caseId = String(created.data?.case_id || "");
  assert(/^BR-[A-Za-z0-9]{8,20}$/.test(ctx.caseId), `Account ${ctx.label} received an invalid case ID.`);
}

async function uploadSyntheticEvidence(ctx) {
  const pdf = Buffer.from(
    `%PDF-1.4\n% synthetic tenant ${ctx.label} isolation object\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n`,
    "utf8",
  );
  const form = new FormData();
  form.append("file", new Blob([pdf], { type: "application/pdf" }), `tenant-${ctx.label}.pdf`);
  form.append("capture_source", "user_upload");
  const uploaded = await request(`/api/cases/${encodeURIComponent(ctx.caseId)}/evidence`, {
    ctx, method: "POST", body: form,
  });
  assert(uploaded.response.status === 201, `Evidence upload for ${ctx.label} failed: HTTP ${uploaded.response.status}.`);
  ctx.evidenceId = String(uploaded.data?.uploaded_evidence_id || "");
  assert(/^[a-f0-9]{32}$/.test(ctx.evidenceId), `Evidence upload for ${ctx.label} did not return an ID.`);
}

async function cleanup(ctx) {
  if (!ctx.cookie) return;
  if (ctx.caseId) {
    const deleted = await request(`/api/cases/${encodeURIComponent(ctx.caseId)}`, {
      ctx, method: "DELETE",
    });
    if (!deleted.response.ok && deleted.response.status !== 404) {
      throw new Error(`Case cleanup for ${ctx.label} failed: HTTP ${deleted.response.status}.`);
    }
    ctx.caseId = "";
  }
  const deletedAccount = await request("/api/auth/account", {
    ctx, method: "DELETE", json: { password: ctx.password },
  });
  if (!deletedAccount.response.ok && deletedAccount.response.status !== 404) {
    throw new Error(`Account cleanup for ${ctx.label} failed: HTTP ${deletedAccount.response.status}.`);
  }
  ctx.cookie = "";
}

try {
  const health = await request("/api/health");
  assert(health.response.status === 200 && health.data?.database_ready === true, "Staging health/database check failed.");
  assert(health.data?.authentication_required === true, "Staging must require authentication.");
  assert(health.data?.mode === "staging-auth-protected", "Unexpected staging security mode.");
  assert(health.data?.voice_access_allowed === false, "Voice access must remain disabled.");

  const anonymousCases = await request("/api/cases");
  assert(anonymousCases.response.status === 401, `Anonymous case listing should return 401, got ${anonymousCases.response.status}.`);

  const accountA = await register("alpha");
  const accountB = await register("beta");
  await createSyntheticCase(accountA);
  await createSyntheticCase(accountB);
  await uploadSyntheticEvidence(accountA);
  await uploadSyntheticEvidence(accountB);

  const ownCaseA = await request(`/api/cases/${encodeURIComponent(accountA.caseId)}`, { ctx: accountA });
  const ownCaseB = await request(`/api/cases/${encodeURIComponent(accountB.caseId)}`, { ctx: accountB });
  assert(ownCaseA.response.status === 200, "Account A cannot read its own case.");
  assert(ownCaseB.response.status === 200, "Account B cannot read its own case.");

  const anonymousPrivateCase = await request(`/api/cases/${encodeURIComponent(accountA.caseId)}`);
  assert(anonymousPrivateCase.response.status === 401, "Anonymous request unexpectedly read a private case.");

  const crossCaseRead = await request(`/api/cases/${encodeURIComponent(accountB.caseId)}`, { ctx: accountA });
  assert(crossCaseRead.response.status === 404, `Cross-account case read should return 404, got ${crossCaseRead.response.status}.`);

  const crossEvidenceRead = await request(
    `/api/cases/${encodeURIComponent(accountB.caseId)}/evidence/${encodeURIComponent(accountB.evidenceId)}`,
    { ctx: accountA },
  );
  assert(crossEvidenceRead.response.status === 404, `Cross-account evidence read should return 404, got ${crossEvidenceRead.response.status}.`);

  const crossCaseDelete = await request(`/api/cases/${encodeURIComponent(accountB.caseId)}`, {
    ctx: accountA, method: "DELETE",
  });
  assert(crossCaseDelete.response.status === 404, `Cross-account delete should return 404, got ${crossCaseDelete.response.status}.`);
  const caseBStillExists = await request(`/api/cases/${encodeURIComponent(accountB.caseId)}`, { ctx: accountB });
  assert(caseBStillExists.response.status === 200, "Cross-account delete changed or removed Account B's case.");

  const invalidRange = await fetch(
    `${baseUrl}/api/cases/${encodeURIComponent(accountB.caseId)}/evidence/${encodeURIComponent(accountB.evidenceId)}`,
    {
      headers: { cookie: accountB.cookie, range: "bytes=999999-" },
      signal: AbortSignal.timeout(timeoutMs),
    },
  );
  assert(invalidRange.status === 416, `Unsatisfiable evidence byte range should return 416, got ${invalidRange.status}.`);
  assert(invalidRange.headers.get("content-range")?.startsWith("bytes */"), "416 response omitted the total-size Content-Range.");

  const invalidPdf = new FormData();
  invalidPdf.append("file", new Blob(["this is not a PDF"], { type: "application/pdf" }), "bad.pdf");
  const badUpload = await request(`/api/cases/${encodeURIComponent(accountA.caseId)}/evidence`, {
    ctx: accountA, method: "POST", body: invalidPdf,
  });
  assert(badUpload.response.status === 400, `Invalid PDF signature should return 400, got ${badUpload.response.status}.`);

  const noOriginWrite = await request("/api/cases", {
    ctx: accountA, method: "POST", originHeader: null,
    json: {
      issue_type: "Synthetic CSRF rejection probe",
      merchant: "Synthetic",
      payment_status: "unknown",
      description: "This request has no Origin header and must not create a case.",
      language_code: "hi-IN",
    },
  });
  assert(noOriginWrite.response.status === 403, `Missing Origin mutation should return 403, got ${noOriginWrite.response.status}.`);

  const badOriginWrite = await request("/api/cases", {
    ctx: accountA, method: "POST", originHeader: "https://attacker.invalid",
    json: {
      issue_type: "Synthetic CSRF rejection probe",
      merchant: "Synthetic",
      payment_status: "unknown",
      description: "This request has a hostile Origin and must not create a case.",
      language_code: "hi-IN",
    },
  });
  assert(badOriginWrite.response.status === 403, `Untrusted Origin mutation should return 403, got ${badOriginWrite.response.status}.`);

  console.log("PASS: anonymous private-case access is rejected");
  console.log("PASS: two synthetic tenants can access only their own cases");
  console.log("PASS: cross-tenant evidence reads and case deletion are rejected without disclosure");
  console.log("PASS: unsatisfiable byte ranges return HTTP 416 with Content-Range");
  console.log("PASS: malformed PDF signatures are rejected before persistence");
  console.log("PASS: missing and hostile Origin mutations are rejected");
} finally {
  const errors = [];
  for (const ctx of [...contexts].reverse()) {
    try { await cleanup(ctx); }
    catch (error) { errors.push(error.message || String(error)); }
  }
  if (errors.length) throw new Error(`Staging tenant-test cleanup failed: ${errors.join("; ")}`);
}
