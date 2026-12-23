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
| `POST /api/uploads/{id}/surface` | `{"request", "variant"}` | binary height field for the live 3D view |
| `POST /api/uploads/{id}/preview` | `{"request", "variant"}` | PNG, for browsers without WebGL |
| `DELETE /api/uploads/{id}` | – | 204 |
| `POST /api/jobs` | `{"upload_id", "request"}` | 202 job |
| `GET /api/jobs/{id}` | – | job |
| `POST /api/jobs/{id}/cancel` | – | job, its processes have ended |
| `DELETE /api/jobs/{id}` | – | 204, files removed |
| `GET /api/jobs/{id}/files/{index}` | – | attachment, `index` in `files` |
| `GET /api/jobs/{id}/archive` | – | ZIP of all files |

`request` has the fields of `ReliefRequest` in
`src/relief_anything/contracts.py`; `palette` is required (bottom to top, as
delivered by the analysis). Unknown fields are refused. `texture_mm` is 0 to
1.5, `relief_scale` 1 to 3.

The example drawings of the start page are static files
(`static/examples/*.svg`, copies of `examples/`); the page uploads them like any
other file.

A job looks like this:

```json
{"job_id": "…", "slug": "logo", "state": "queued|running|done|failed|cancelled",
 "progress": 0.0, "step": "swap:classify", "error": "", "queue_position": 0,
 "files": [{"name": "…", "kind": "bambu_3mf", "variant": "two", "size": 1234}],
 "warnings": ["low_resolution"]}
```

## Live requests

Analysis, surface and preview run in a few warm worker processes. A worker is
reused, watched for time and resident memory, and replaced after a failure, after
200 calls or when it has grown too large. Of several waiting requests of the same
kind for one upload only the newest is computed; the others are answered with
`superseded`. These three routes have their own rate limit, eight times
`RELIEF_RATE_PER_MINUTE`, so that sliders do not run into it.

## Errors

`{"error": {"code": "queue_full", "field": "request.margin_mm"}}` – `field` only
for invalid input. Codes are translated by the page; details and paths stay in
the server log.

| Status | Codes |
|---|---|
| 403 | `forbidden_origin` |
| 404 | `not_found` |
| 409 | `job_not_finished`, `superseded` |
| 413 | `file_too_large`, `too_many_pixels` |
| 415 | `unsupported_type` |
| 422 | `invalid_request`, `invalid_image`, `svg_external_reference`, `time_limit`, `memory_limit` and the codes of engine and export |
| 429 | `rate_limited` (with `Retry-After`) |
| 500 | `internal_error`, `worker_crashed` |
| 503 | `busy`, `queue_full` (with `Retry-After`), `engine_unavailable` |
| 507 | `storage_full` |

## Surface format

The answer of `…/surface`, gzip-compressed when the request accepts it.
Little-endian:

| Part | Content |
|---|---|
| 4 bytes | `"RLS1"` |
| `uint32` | length of the header |
| header | JSON, padded with blanks to 4 bytes |
| `width * height` × `uint8` | level of every pixel, row by row from the top; 255 = outside the plate |
| `width * height` × `uint8` | shading of every pixel, 0 = flat |

Header: `{"width", "height", "size_mm": [w, h], "tops_mm": [per level,
ascending], "level_filaments": [per level], "filament_hexes": [base first],
"notes": []}`. The height of a pixel is
`tops_mm[level] + shading / 255 * request.texture_mm`.
