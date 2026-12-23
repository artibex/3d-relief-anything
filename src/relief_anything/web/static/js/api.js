// Calls of the server. All URLs are relative, so any sub path works.

export class ApiError extends Error {
  constructor(code, field, retryAfter) {
    super(code);
    // The code is translated, never shown raw.
    this.code = code;
    this.field = field;
    this.retryAfter = retryAfter;
  }
}

// Turn network failures and error answers into ApiError.
async function request(url, options = {}) {
  let response;
  try {
    // A rejected fetch means no answer at all.
    response = await fetch(url, options);
  } catch (failure) {
    // An aborted preview is not an error the user should see.
    if (failure.name === "AbortError") throw failure;
    throw new ApiError("network");
  }
  if (response.ok) return response;
  // Proxies may answer with HTML instead of JSON.
  const body = await response.json().catch(() => ({}));
  const retryAfter = Number(response.headers.get("Retry-After")) || 0;
  throw new ApiError(body.error?.code ?? "internal_error", body.error?.field, retryAfter);
}

// Shared options of all JSON requests.
const json = (body, extra = {}) => ({
  // Settings travel as a JSON body.
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
  // An abort signal for previews.
  ...extra,
});

// The cut-out of the main subject: start it, ask for it, stop it.
export async function startSubject(uploadId) {
  return (await request(`api/uploads/${uploadId}/subject`, { method: "POST" })).json();
}

export const subjectStatus = async (uploadId) =>
  // Polled while the model runs.
  (await request(`api/uploads/${uploadId}/subject`)).json();

// The server answers after the model process is gone.
export async function cancelSubject(uploadId) {
  const call = { method: "POST" };
  return (await request(`api/uploads/${uploadId}/subject/cancel`, call)).json();
}

// Limits and printer list for the first screen.
export const getConfig = async () => (await request("api/config")).json();
export const getPrinters = async () => (await request("api/printers")).json();

export async function uploadImage(file, options) {
  // Multipart, like a file form.
  const form = new FormData();
  // A pasted picture has no file name.
  form.append("file", file, file.name || "clipboard.png");
  const query = new URLSearchParams(options);
  const response = await request(`api/uploads?${query}`, { method: "POST", body: form });
  // Id and analysis of the stored upload.
  return response.json();
}

// Same image, other analysis options; an outdated call can be aborted.
export async function analyseAgain(uploadId, options, signal) {
  const call = json(options, { signal });
  return (await request(`api/uploads/${uploadId}/analysis`, call)).json();
}

// The height picture of one variant for the 3D view, as bytes.
export async function surface(uploadId, relief, variant, signal) {
  const call = json({ request: relief, variant }, { signal });
  return (await request(`api/uploads/${uploadId}/surface`, call)).arrayBuffer();
}

// The flat picture is only used without WebGL.
export async function previewImage(uploadId, relief, variant, signal) {
  // One variant per preview.
  const body = { request: relief, variant };
  // The answer is the PNG itself.
  return (await request(`api/uploads/${uploadId}/preview`, json(body, { signal }))).blob();
}

export async function startJob(uploadId, relief) {
  return (await request("api/jobs", json({ upload_id: uploadId, request: relief }))).json();
}

// Progress is polled.
export const jobStatus = async (jobId) => (await request(`api/jobs/${jobId}`)).json();

// The server answers after the processes are gone.
export async function cancelJob(jobId) {
  return (await request(`api/jobs/${jobId}/cancel`, { method: "POST" })).json();
}
