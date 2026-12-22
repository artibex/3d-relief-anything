// Calls of the server. All URLs are relative, so any sub path works.

export class ApiError extends Error {
  constructor(code, field, retryAfter) {
    super(code);
    this.code = code;
    this.field = field;
    this.retryAfter = retryAfter;
  }
}

// Turn network failures and error answers into ApiError.
async function request(url, options = {}) {
  let response;
  try {
    response = await fetch(url, options);
  } catch (failure) {
    // An aborted preview is not an error the user should see.
    if (failure.name === "AbortError") throw failure;
    throw new ApiError("network");
  }
  if (response.ok) return response;
  const body = await response.json().catch(() => ({}));
  const retryAfter = Number(response.headers.get("Retry-After")) || 0;
  throw new ApiError(body.error?.code ?? "internal_error", body.error?.field, retryAfter);
}

const json = (body, extra = {}) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
  ...extra,
});

export const getConfig = async () => (await request("api/config")).json();
export const getPrinters = async () => (await request("api/printers")).json();

export async function uploadImage(file, options) {
  const form = new FormData();
  form.append("file", file, file.name || "clipboard.png");
  const query = new URLSearchParams(options);
  const response = await request(`api/uploads?${query}`, { method: "POST", body: form });
  return response.json();
}

export async function analyseAgain(uploadId, options) {
  return (await request(`api/uploads/${uploadId}/analysis`, json(options))).json();
}

export async function previewImage(uploadId, relief, variant, signal) {
  const body = { request: relief, variant };
  return (await request(`api/uploads/${uploadId}/preview`, json(body, { signal }))).blob();
}

export async function startJob(uploadId, relief) {
  return (await request("api/jobs", json({ upload_id: uploadId, request: relief }))).json();
}

export const jobStatus = async (jobId) => (await request(`api/jobs/${jobId}`)).json();

export async function cancelJob(jobId) {
  return (await request(`api/jobs/${jobId}/cancel`, { method: "POST" })).json();
}

export async function viewerModel(jobId, variant) {
  return (await request(`api/jobs/${jobId}/model/${variant}`)).arrayBuffer();
}
