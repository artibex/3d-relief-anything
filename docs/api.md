# HTTP API

All URLs are relative to the page, so a sub path works. Requests that change
something are refused when another web page started them (`Sec-Fetch-Site` /
`Origin`). There is no login and no generated documentation page.

| Method and path | Body | Answer |
|---|---|---|
| `GET /api/health` | – | `{"status": "ok", "version", "engine", "export"}` |
| `GET /api/config` | – | `{"max_upload_mb", "max_pixels", "retention_hours", "photo_ai", "limits"}` |
| `GET /api/printers` | – | `{"printers": [PrinterInfo]}`, the last entry is `custom` |
| `POST /api/uploads?max_colours&mode&background` | multipart field `file` | 201 `{"id", "name", "analysis"}` |
| `POST /api/uploads/{id}/analysis` | `{"max_colours", "mode", "background"}` | `{"analysis"}` |
| `POST /api/uploads/{id}/surface` | `{"request", "variant"}` | binary height field for the live 3D view |
| `POST /api/uploads/{id}/preview` | `{"request", "variant"}` | PNG, for browsers without WebGL |
| `POST /api/uploads/{id}/subject` | – | 202 subject status, starts the cut-out |
| `GET /api/uploads/{id}/subject` | – | subject status, for polling |
| `POST /api/uploads/{id}/subject/cancel` | – | subject status, its process has ended |
| `DELETE /api/uploads/{id}` | – | 204 |
| `POST /api/jobs` | `{"upload_id", "request"}` | 202 job |
| `GET /api/jobs/{id}` | – | job |
| `POST /api/jobs/{id}/cancel` | – | job, its processes have ended |
| `DELETE /api/jobs/{id}` | – | 204, files removed |
| `GET /api/jobs/{id}/files/{index}` | – | attachment, `index` in `files` |
| `GET /api/jobs/{id}/archive` | – | ZIP of all files |

`request` has the fields of `ReliefRequest` in
`src/relief_anything/contracts.py`; `palette` is required (bottom to top, as
delivered by the analysis). Unknown fields are refused. Every number has one
range, which `/api/config` sends as `"limits": {"<name>": [lowest, highest]}`
(both included); `colours` is the number of palette entries, `bed_mm` holds for
each side of the own printer bed:

| Name | Range | Name | Range |
|---|---|---|---|
| `long_sides_mm` | 20 to 600 | `texture_mm` | 0 to 1.5 |
| `bed_mm` | 50 to 1000 | `relief_scale` | 1 to 3 |
| `margin_mm` | 0 to 60 | `first_layer_mm` | 0.08 to 0.6 |
| `frame_mm` | 0 to 30 | `layer_mm` | 0.04 to 0.4 |
| `base_mm` | 0.6 to 10 | `parts_layer_mm` | 0.04 to 0.4 |
| `min_feature_mm` | 0.2 to 3 | `colours` | 2 to 8 |

One request holds at most six sizes.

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

## Warnings

`warnings` of an analysis and of a job, and `notes` in the header of a surface,
hold stable codes that the page translates. One of them, `effects_removed`, means
that the filters of a drawing (shadows, blurs, lighting) took more than 25 CPU
seconds or 1 GiB, so the drawing was rendered without them. The command line
prints it as `warning: effects_removed`. The PNG of `…/preview` has no place for
warnings; the page shows those of the analysis.

## Subject cut-out (optional)

`"photo_ai": true` in `/api/config` means that the server can cut out the main
subject of a photo with the ready-made model BiRefNet-lite
(`RELIEF_PHOTO_AI_MODEL` and the `photo-ai` extra).

```json
{"state": "none|queued|running|done|failed|cancelled", "progress": 0.15,
 "step": "subject_model", "error": "", "warnings": [], "queue_position": 0}
```

- Only `POST …/subject` starts the model. A finished cut-out is stored next to
  the upload and never computed again; a failed or cancelled one may be repeated.
- One model runs at a time on the whole server, three more may wait, then
  `queue_full`. A run takes 15 to 60 seconds; poll about once a second. Cancel,
  deleting the upload and stopping the server end its process.
- `error` of a failed run: `not_enough_memory`, `time_limit`, `worker_crashed`,
  `ai_unavailable`, `server_restarted`, an image error or `internal_error`.
- `warnings` of a finished run say why the original image is used:
  `no_subject_found` (less than 3 % of the picture), `already_transparent` (the
  image has transparency or is a drawing).

Afterwards send `"background": "subject"` to `…/analysis`, `…/surface`,
`…/preview` or `POST /api/jobs`. The server hands the stored cut-out to the
engine; the warnings above appear in the analysis and in the job. Before the run
has finished these answer `subject_not_ready`, without the feature
`ai_unavailable`. An upload itself cannot ask for `subject`.

The uploaded file is never changed. The cut-out (`subject.png`, at most 3000 px
long side) counts towards `RELIEF_DATA_MAX_MB` and leaves with the upload; a
build copies it into its job folder.

The model process is started only when `RELIEF_PHOTO_AI_MEMORY_MB` (7500) is
free, both on the host and within the container limit, and is ended when it
takes more, or after `RELIEF_PHOTO_AI_TIMEOUT_S` (300).

## Live requests

Analysis, surface and preview run in a few warm worker processes. A worker is
reused, watched for time and resident memory, and replaced after a failure, after
200 calls or when it has grown too large. Of several waiting requests of the same
kind for one upload only the newest is computed; the others are answered with
`superseded`. These three routes have their own rate limit, eight times
`RELIEF_RATE_PER_MINUTE`, so that sliders do not run into it.

## Host names

Every request is answered only under a known host name, which stops DNS
rebinding. IP addresses, `localhost`, `*.localhost`, `*.local` and names without
a dot always work; other names need `RELIEF_ALLOWED_HOSTS` (or are the host of an
entry in `RELIEF_ALLOWED_ORIGINS`). From a trusted proxy both the `Host` and the
`X-Forwarded-Host` header must be known. Else the answer is 421
`{"error": {"code": "unknown_host", "field": "RELIEF_ALLOWED_HOSTS"}}`. A request
outside `/api/` that accepts `text/html` gets a small page in German and English
instead, with the same status.

## Storage

Uploads and jobs share `RELIEF_DATA_MAX_MB`. While there is free space nothing is
removed before its retention ends. Once the folder is full, one client (IPv4
address or IPv6 /64) that holds more than half of it gives up its own oldest
folders first, however young, down to half and no further than space is needed;
its newest folder stays. Then the oldest folders of anybody go once they are 15
minutes old, else the answer is 507 `storage_full`. The age of an upload counts
from its creation, that of a job from its end; `RELIEF_RETENTION_HOURS` still
counts from the last use. Queued and running jobs are never removed. A removed
upload or job answers 404. Owners are not written to disk, so folders from before
a restart have none.

## Request bodies

The server reads the size of a picture from its header itself. A PNG or JPEG with
more than 1,000 chunks or segments before its pixels is refused as
`invalid_image`; photos have a few dozen.

At most 8 uploads run at once, 4 per client address; one more gets 503 `busy`
with `Retry-After`. A body that pauses for 30 s, or after 30 s averages less than
16 KiB/s, is dropped with 408 `busy` and the connection is closed. The whole body
also has a total time: 30 s plus the largest allowed body at 100 kB/s, which is
4 minutes with the default 20 MB. A slow but steady line is fine: at 1 Mbit/s
20 MB need less than 3 minutes. The total grows with `RELIEF_MAX_UPLOAD_MB`.

## Errors

`{"error": {"code": "queue_full", "field": "request.margin_mm"}}` – `field` only
for invalid input. Codes are translated by the page; details and paths stay in
the server log.

| Status | Codes |
|---|---|
| 403 | `forbidden_origin` |
| 404 | `not_found` |
| 408 | `busy` (stalled or too slow body) |
| 409 | `job_not_finished`, `superseded`, `subject_not_ready` |
| 413 | `file_too_large`, `too_many_pixels` |
| 415 | `unsupported_type` |
| 421 | `unknown_host` |
| 422 | `invalid_request`, `invalid_image`, `svg_external_reference`, `time_limit`, `memory_limit` and the codes of engine and export |
| 429 | `rate_limited` (with `Retry-After`) |
| 500 | `internal_error`, `worker_crashed` |
| 503 | `busy`, `queue_full` (with `Retry-After`), `engine_unavailable`, `ai_unavailable` |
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
