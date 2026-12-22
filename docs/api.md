# HTTP API

All URLs are relative to the page, so a sub path works. Requests that change
something are refused when another web page started them (`Sec-Fetch-Site` /
`Origin`). There is no login and no generated documentation page.

| Method and path | Body | Answer |
|---|---|---|
| `GET /api/health` | – | `{"status": "ok", "version", "engine", "export"}` |
| `GET /api/config` | – | `{"max_upload_mb", "max_pixels", "retention_hours"}` |
| `GET /api/printers` | – | `{"printers": [PrinterInfo]}`, the last entry is `custom` |
| `POST /api/uploads?max_colours&mode&background` | multipart field `file` | 201 `{"id", "name", "analysis"}` |
| `POST /api/uploads/{id}/analysis` | `{"max_colours", "mode", "background"}` | `{"analysis"}` |
| `POST /api/uploads/{id}/preview` | `{"request", "variant"}` | PNG |
| `DELETE /api/uploads/{id}` | – | 204 |
| `POST /api/jobs` | `{"upload_id", "request"}` | 202 job |
| `GET /api/jobs/{id}` | – | job |
| `POST /api/jobs/{id}/cancel` | – | job, its processes have ended |
| `DELETE /api/jobs/{id}` | – | 204, files removed |
| `GET /api/jobs/{id}/files/{index}` | – | attachment, `index` in `files` |
| `GET /api/jobs/{id}/archive` | – | ZIP of all files |
| `GET /api/jobs/{id}/model/{variant}` | – | simplified mesh for the 3D view |

`request` has the fields of `ReliefRequest` in
`src/relief_anything/contracts.py`; `palette` is required (bottom to top, as
delivered by the analysis). Unknown fields are refused.

A job looks like this:

```json
{"job_id": "…", "slug": "logo", "state": "queued|running|done|failed|cancelled",
 "progress": 0.0, "step": "swap:classify", "error": "", "queue_position": 0,
 "files": [{"name": "…", "kind": "bambu_3mf", "variant": "two", "size": 1234}],
 "warnings": ["low_resolution"], "models": ["two"]}
```

## Errors

`{"error": {"code": "queue_full", "field": "request.margin_mm"}}` – `field` only
for invalid input. Codes are translated by the page; details and paths stay in
the server log.

| Status | Codes |
|---|---|
| 403 | `forbidden_origin` |
| 404 | `not_found` |
| 409 | `job_not_finished` |
| 413 | `file_too_large`, `too_many_pixels` |
| 415 | `unsupported_type` |
| 422 | `invalid_request`, `invalid_image`, `svg_external_reference`, `time_limit`, `memory_limit` and the codes of engine and export |
| 429 | `rate_limited` (with `Retry-After`) |
| 500 | `internal_error`, `worker_crashed` |
| 503 | `busy`, `queue_full` (with `Retry-After`), `engine_unavailable` |
| 507 | `storage_full` |

## 3D model format

`"RLF1"`, little-endian `uint32` header length, JSON header
`{"size_mm", "colours", "bands": [{"from", "colour"}], "parts": [{"colour",
"vertices", "triangles"}]}` padded with blanks to 4 bytes, then per part
`float32` x y z of every vertex and `uint32` indices of every triangle. `bands`
is empty when a part has one colour; else the colour follows the height.
