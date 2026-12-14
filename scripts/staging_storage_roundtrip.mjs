import { randomBytes, randomUUID } from "node:crypto";

const baseUrl = (process.env.STAGING_URL || "").replace(/\/$/, "");
if (!baseUrl || !baseUrl.startsWith("https://")) {
  throw new Error("STAGING_URL must be an HTTPS URL.");
}
if (!baseUrl.includes("bolkeresolve-shopvoice-staging.onrender.com")) {
  throw new Error("This test is locked to the BolKeResolve ShopVoice staging hostname.");
}

const origin = baseUrl;
const timeoutMs = 30_000;
const password = `Staging-${randomBytes(32).toString("base64url")}!9a`;
const email = `shopvoice-storage-smoke+${Date.now()}-${randomUUID().slice(0, 8)}@example.com`;
let cookie = "";
let accountCreated = false;
let caseId = "";
let evidenceId = "";
let cleanupErrors = [];

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

async function fetchWithTimeout(url, options = {}) {
  return fetch(url, {
    ...options,
    signal: AbortSignal.timeout(timeoutMs),
  });
}

async function api(path, { method = "GET", json, headers = {}, body } = {}) {
  const requestHeaders = new Headers(headers);
  if (cookie) requestHeaders.set("cookie", cookie);
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    requestHeaders.set("origin", origin);
  }
  if (json !== undefined) {
    requestHeaders.set("content-type", "application/json");
    body = JSON.stringify(json);
  }
  const response = await fetchWithTimeout(baseUrl + path, {
    method,
    headers: requestHeaders,
    body,
  });
  const raw = await response.text();
  let data = null;
  try {
    data = raw ? JSON.parse(raw) : null;
  } catch {
    data = raw;
  }
  return { response, data };
}

async function expectStatus(result, expected, label) {
  assert(
    result.response.status === expected,
    `${label}: expected HTTP ${expected}, got ${result.response.status}. ${JSON.stringify(result.data).slice(0, 500)}`,
  );
}

async function deleteCase() {
  if (!caseId || !cookie) return;
  const result = await api(`/api/cases/${encodeURIComponent(caseId)}`, { method: "DELETE" });
  if (!result.response.ok && result.response.status !== 404) {
    throw new Error(`Case cleanup failed with HTTP ${result.response.status}.`);
  }
  caseId = "";
}

async function deleteAccount() {
  if (!accountCreated || !cookie) return;
  const result = await api("/api/auth/account", {
    method: "DELETE",
    json: { password },
  });
  if (!result.response.ok && result.response.status !== 404) {
    throw new Error(`Account cleanup failed with HTTP ${result.response.status}.`);
  }
  accountCreated = false;
  cookie = "";
}

try {
  const health = await api("/api/health");
  await expectStatus(health, 200, "staging health");
  assert(health.data?.database_ready === true, "Staging database is not ready.");
  assert(health.data?.authentication_required === true, "Staging authentication is not required.");
  assert(health.data?.mode === "staging-auth-protected", "Unexpected staging mode.");
  assert(health.data?.voice_access_allowed === false, "Voice access must remain disabled in this test.");

  const config = await api("/api/config");
  await expectStatus(config, 200, "staging config");
  assert(config.data?.environment === "staging", "The target is not reporting staging.");
  assert(config.data?.guided_voice_enabled === false, "Guided voice must remain disabled.");

  const registration = await api("/api/auth/register", {
    method: "POST",
    json: { email, password },
  });
  await expectStatus(registration, 201, "disposable account registration");
  assert(registration.data?.verification_required === false, "Staging unexpectedly requires email verification.");
  const setCookies = typeof registration.response.headers.getSetCookie === "function"
    ? registration.response.headers.getSetCookie()
    : [registration.response.headers.get("set-cookie") || ""];
  cookie = setCookies.map(value => value.split(";", 1)[0]).filter(Boolean).join("; ");
  assert(cookie.includes("bolke_session="), "Registration did not return an authenticated session cookie.");
  accountCreated = true;

  const created = await api("/api/cases", {
    method: "POST",
    json: {
      issue_type: "Synthetic staging storage verification",
      merchant: "Example Merchant (synthetic)",
      amount: 1,
      payment_date: "",
      language_code: "hi-IN",
      payment_status: "pending",
      description: "Synthetic staging evidence storage round-trip. No real payment, customer, identity, or contact data is included.",
      voice_input: false,
    },
  });
  await expectStatus(created, 201, "synthetic case creation");
  caseId = String(created.data?.case_id || "");
  assert(/^BR-[A-Za-z0-9]{8,20}$/.test(caseId), "Case creation did not return a valid case ID.");

  const pdfBytes = Buffer.from(
    "%PDF-1.4\n% BolKeResolve staging-only object-storage round-trip test.\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n",
    "utf8",
  );
  const form = new FormData();
  form.append("file", new Blob([pdfBytes], { type: "application/pdf" }), "staging-storage-smoke.pdf");
  form.append("capture_source", "user_upload");
  const uploaded = await api(`/api/cases/${encodeURIComponent(caseId)}/evidence`, {
    method: "POST",
    body: form,
  });
  await expectStatus(uploaded, 201, "synthetic evidence upload");
  evidenceId = String(uploaded.data?.uploaded_evidence_id || "");
  assert(/^[a-f0-9]{32}$/.test(evidenceId), "Upload did not return a valid evidence ID.");

  const download = await fetchWithTimeout(
    `${baseUrl}/api/cases/${encodeURIComponent(caseId)}/evidence/${encodeURIComponent(evidenceId)}`,
    { headers: { cookie } },
  );
  assert(download.status === 200, `Evidence download expected HTTP 200, got ${download.status}.`);
  const downloadedBytes = Buffer.from(await download.arrayBuffer());
  assert(downloadedBytes.equals(pdfBytes), "Downloaded evidence bytes do not match the uploaded bytes.");
  assert(
    (download.headers.get("content-type") || "").toLowerCase().includes("application/pdf"),
    "Evidence download returned an unexpected content type.",
  );

  const range = await fetchWithTimeout(
    `${baseUrl}/api/cases/${encodeURIComponent(caseId)}/evidence/${encodeURIComponent(evidenceId)}`,
    { headers: { cookie, range: "bytes=0-7" } },
  );
  assert(range.status === 206, `Evidence byte-range request expected HTTP 206, got ${range.status}.`);
  const rangeBytes = Buffer.from(await range.arrayBuffer());
  assert(rangeBytes.equals(pdfBytes.subarray(0, 8)), "Evidence byte-range response did not match the requested bytes.");

  const deletedCaseId = caseId;
  await deleteCase();
  const afterDelete = await fetchWithTimeout(
    `${baseUrl}/api/cases/${encodeURIComponent(deletedCaseId)}/evidence/${encodeURIComponent(evidenceId)}`,
    { headers: { cookie } },
  );
  assert(afterDelete.status === 404, `Deleted evidence should be unavailable; got HTTP ${afterDelete.status}.`);

  await deleteAccount();

  console.log("PASS: staging health and auth safeguards");
  console.log("PASS: disposable account and synthetic case lifecycle");
  console.log("PASS: private evidence upload/download byte-for-byte round-trip");
  console.log("PASS: evidence HTTP byte-range response");
  console.log("PASS: case and account cleanup completed");
} finally {
  try {
    await deleteCase();
  } catch (error) {
    cleanupErrors.push(error.message || String(error));
  }
  try {
    await deleteAccount();
  } catch (error) {
    cleanupErrors.push(error.message || String(error));
  }
  if (cleanupErrors.length) {
    throw new Error(`Cleanup failed: ${cleanupErrors.join("; ")}`);
  }
}
