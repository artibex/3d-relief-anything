> 📘 **Technical documentation (GitHub Pages):** [artibex.github.io/3d-relief-anything](https://artibex.github.io/3d-relief-anything/)

# 3d-relief-anything

Turn logos, coats of arms, signs, icons and photos into multi-colour 3D print
reliefs. A self-hosted web app in one container. The standard image works without
AI; an [optional second image](#photo-ai-optional) can cut out the subject of
photos. No cloud, no calls to other servers. ([Deutsch](#deutsch))

> ### ⚠️ Updating an installation that people open under a name?
> If the address is something like `relief.example.org` (reverse proxy, own DNS
> name), put `RELIEF_ALLOWED_HOSTS=relief.example.org` into `.env` **before** you
> update. Without it the new version shows only "This address is not allowed yet".
> IP addresses, `localhost`, names without a dot and `*.local` need nothing.
>
> **Vor dem Update:** Öffnen Sie die App unter einem Namen wie
> `relief.example.org`, dann tragen Sie zuerst `RELIEF_ALLOWED_HOSTS` in `.env`
> ein. Sonst erscheint danach nur „Diese Adresse ist noch nicht freigeschaltet“.

![The workspace: live 3D model, colours and download](docs/images/workspace.png)

## Quick start

```sh
git clone https://github.com/artibex/3d-relief-anything
cd 3d-relief-anything
make up                     # or without make: docker compose up -d
# open http://127.0.0.1:8000
```

| Command | What it does |
|---|---|
| `make up` | start with the published image |
| `make down` | stop; uploads and results are kept |
| `make update` | fetch the newest image and restart |
| `make logs`, `make status` | look at the log, check the state |
| `make up-local` | build the image from this checkout and start it |

Add `PHOTO_AI=1` to any of these for the image with [photo AI](#photo-ai-optional).

`make` uses podman if it is installed, otherwise docker. To choose yourself:
`make up ENGINE=docker` or `make up ENGINE="sudo docker"`. For podman it starts
the user's podman socket if needed, because compose requires it.

Then choose an image or an example: the 3D model appears at once. Adjust size,
number of colours, height, border and frame with the sliders and press *Make
print files*; all three variants are built.
The page is in German and English, can be used by keyboard with large type and
high contrast, and follows the dark or light setting of your system.

## The three variants

| Variant | What you get | Filament changes | Needs |
|---|---|---|---|
| **2 colours** | A base plate and one relief colour | one, by height | any printer |
| **X colours – few changes** (`swap`) | Every colour is one height step | one per colour, by height | any printer (pause or AMS/MMU) |
| **X colours – normal** (`parts`) | Colours side by side, clean walls | many | AMS, MMU or tool changer |

With height steps, lower colours show as thin stripes on the walls of higher
ones. `parts` avoids that and costs more filament and time.

## Which images work

* **Good:** logos, coats of arms, signs, icons, drawings: few clear colours,
  visible shapes. SVG or a large PNG.
* **Difficult:** hairlines and small text (widened or lost at small sizes), soft
  gradients and shadows (they become hard colour borders), busy backgrounds.
* **Photos:** they are reduced to 2 to 8 flat colours. Faces, gradients and fine
  detail are largely lost; expect a poster look, not a photograph. A plain
  background and strong contrast help, or let the [photo AI](#photo-ai-optional)
  cut out the subject.

The [`examples/`](examples/) folder has drawings to try.

## Photo AI (optional)

A second image, tagged `…-photo-ai`, can **cut out the subject** of a photo, so a
busy background does not end up in the relief. It uses the ready-made model
[BiRefNet-lite](https://github.com/ZhengPeng7/BiRefNet), which is part of the
image: nothing is downloaded while it runs. The page then offers **Cut out
subject** for photos, with a way back to the original background. The model only
runs when you ask for it, one photo at a time.

```sh
make up PHOTO_AI=1          # published image latest-photo-ai, 12 GB memory limit
make update PHOTO_AI=1      # also: down, logs, status, up-local, image, smoke, scan
```

Without make, put this line into `.env` next to `docker-compose.yml`; then the
usual `docker compose up -d`, `pull` and `down` use the photo AI image:

```sh
COMPOSE_FILE=docker-compose.yml:docker-compose.photo-ai.yml
```

Both images use the same data volume, so you can switch back and forth; `make up`
without `PHOTO_AI=1` (and without that line) returns to the standard image. To
stay on one version, add
`RELIEF_IMAGE=ghcr.io/artibex/3d-relief-anything:<version>-photo-ai`. From a
checkout without a container: `uv sync --locked --extra photo-ai` and
`RELIEF_PHOTO_AI_MODEL=/path/to/model.onnx` (origin and checksum:
[LICENSES/birefnet/NOTICE](LICENSES/birefnet/NOTICE)).

**What it needs**

* About **8 GB of free memory** while a photo is cut out: the model run peaks at
  about 6 GB, and the app refuses to start it with less than 7.5 GB free
  (`RELIEF_PHOTO_AI_MEMORY_MB`). Too heavy for small home servers and most
  single-board computers.
* About **15 to 60 seconds** per photo, depending on the processor.
* About **200 MB more download** and 300 MB more disk space than the standard
  image.

**What it does not do**

* It does not make a better height relief: it only removes the background.
  Faces and fine detail are reduced to flat colours as before.
* It is of no use for landscapes and other pictures without a clear subject. If
  nearly nothing would remain, the original picture is used (`no_subject_found`).
* Images that are transparent already, and drawings (SVG), are left as they are.
* It can be wrong: check the preview before printing.

## Printers and files

| Printer | Open this file |
|---|---|
| Bambu Lab P2S (default), P1S, P1P, X1C, X1E, A1, A1 mini, H2D | `…_bambu_….3mf` in Bambu Studio or OrcaSlicer: a project with filaments and height changes |
| Prusa, Creality, Anycubic, Elegoo, Sovol and your own bed size | `…_prusa.3mf` in PrusaSlicer |
| Any other slicer | `…_colour.3mf` (colours per part), or `…_stl.zip` (one STL per filament plus print notes) |

Always look at the layer preview of your slicer before printing: colours that
change by height do not show in the prepare view.

**Printers other than Bambu Lab:** the file has no start and end G-code, so
choose your own printer profile in the slicer. That profile may bring its own
layer height. Set it back to the values of the print notes in `…_stl.zip`
(default: 0.2 mm first layer, 0.12 mm layers for the variants that change colour
by height), otherwise the colour changes no longer match the relief.

## Command line

```sh
relief-anything printers
relief-anything build logo.png --printer bambu_p2s --size 160,200 --out out/
relief-anything build logo.svg --printer custom --bed 220x220 --variant two --out out/
relief-anything build logo.png --base 3 --first-layer 0.2 --layer 0.16 --out out/
```

`build` takes the choices of the web page as options; what is left out has the
same default as there.

| Option | Meaning (default) |
|---|---|
| `--out` | output folder (required) |
| `--printer` | printer id of `relief-anything printers` (`bambu_p2s`) |
| `--bed` | own bed as `220x220`, with `--printer custom` |
| `--size` | long side in mm, repeatable or `120,200` (160) |
| `--variant` | `two`, `swap` or `parts`, repeatable (all three) |
| `--colours` | 2 to 8 (automatic) |
| `--mode` | `auto`, `flat` or `photo` (`auto`) |
| `--background` | `auto`, `keep`, `remove` or `subject` (`auto`) |
| `--outline` | `motif`, `rectangle`, `rounded` or `circle` (`motif`) |
| `--margin` | border around the motif in mm (4) |
| `--frame` | raised rim in mm (0 = none) |
| `--texture` | surface structure in mm (0.6, 0 = flat) |
| `--relief` | factor on the relief height (1) |
| `--base` | base plate in mm (2) |
| `--min-line` | finest printed line in mm (0.45) |
| `--first-layer` | first layer in mm (0.2) |
| `--layer` | layer height of the variants `two` and `swap` in mm (0.12) |
| `--parts-layer` | layer height of the variant `parts` in mm (0.2) |

Slice with the layer heights given here, otherwise the colour changes miss the
relief. `relief-anything build --help` also shows the accepted ranges.

From a checkout: `uv run relief-anything …`. In the container, writing into the
current folder:

```sh
RELIEF_UID=$(id -u) RELIEF_GID=$(id -g) docker compose run --rm \
  -v "$PWD:/work" relief-anything build /work/logo.png --out /work/out
```

## Settings

Environment variables; with compose put them into a `.env` file next to
`docker-compose.yml`.

| Variable | Default | Meaning |
|---|---|---|
| `RELIEF_DATA_DIR` | `data` (container `/data`) | uploads and results |
| `RELIEF_HOST` | `127.0.0.1` (container `0.0.0.0`) | listening address; keep it in compose |
| `RELIEF_PORT` | `8000` | listening port; keep it in compose |
| `RELIEF_ROOT_PATH` | empty | sub path, if the proxy does not strip it |
| `RELIEF_MAX_UPLOAD_MB` | `20` | largest upload |
| `RELIEF_MAX_PIXELS` | `40000000` | largest width × height of a picture |
| `RELIEF_WORKERS` | `0` | CPU cores of a build; `0` = all the container may use (cgroup limit respected) |
| `RELIEF_PARALLEL_BUILDS` | `1` | builds at the same time; they share the cores |
| `RELIEF_QUEUE_LENGTH` | `8` | builds waiting behind them |
| `RELIEF_BUILD_TIMEOUT_S` | `900` | longest build |
| `RELIEF_BUILD_MEMORY_MB` | `3072` | memory of one build, all its processes together |
| `RELIEF_VARIANT_MEMORY_MB` | `1024` | estimate per variant process; limits how many run in parallel |
| `RELIEF_PARALLEL_PREVIEWS` | `2` | previews and analyses at the same time |
| `RELIEF_PREVIEW_QUEUE` | `8` | previews waiting |
| `RELIEF_PREVIEW_TIMEOUT_S` | `60` | longest preview |
| `RELIEF_PREVIEW_MEMORY_MB` | `1536` | memory of one preview |
| `RELIEF_RETENTION_HOURS` | `24` | uploads and results are deleted after this |
| `RELIEF_DATA_MAX_MB` | `2048` | size of the data folder, see below the table |
| `RELIEF_CLEANUP_INTERVAL_S` | `300` | how often old data is removed |
| `RELIEF_RATE_PER_MINUTE` | `90` | changing requests per client (IPv6: per /64 network); live previews eight times, reading ten times as many |
| `RELIEF_TRUSTED_PROXIES` | empty | addresses or networks whose `X-Forwarded-*` headers count |
| `RELIEF_ALLOWED_ORIGINS` | empty | extra origins that may send changing requests |
| `RELIEF_ALLOWED_HOSTS` | empty | public host names of the server, comma separated (`relief.example.org`, `*.example.org`); IP addresses, `localhost`, `*.localhost`, `*.local`, names without a dot and the hosts of `RELIEF_ALLOWED_ORIGINS` always work, every other name gets `unknown_host` |
| `RELIEF_PHOTO_AI_MODEL` | empty (photo AI image: `/opt/relief/models/birefnet-lite.onnx`) | model file of the photo AI; empty = off |
| `RELIEF_PHOTO_AI_MEMORY_MB` | `7500` | free memory a cut-out needs; refused below that |
| `RELIEF_PHOTO_AI_TIMEOUT_S` | `300` | longest cut-out |

**When the data folder fills up.** While there is room below
`RELIEF_DATA_MAX_MB`, nothing is deleted before its retention time. When it is
full, a client address that holds more than half gives up its own oldest uploads
and results first (its newest one stays), then the oldest of anybody go once they
are 15 minutes old (before that uploads get 507). The age of a result counts from
the end of its build, not from the last use; running builds are never deleted.
Behind a container network all users may share one address and therefore one
half: set `RELIEF_TRUSTED_PROXIES` to tell them apart. Who owns what is kept in
memory only, so after a restart only the 15-minute rule applies to older data.

Compose only: `RELIEF_PUBLISH_PORT` (`8000`), `RELIEF_MEMORY_LIMIT` (`4g`; with
photo AI `12g`, room for the model, one build and the previews at once),
`RELIEF_TMP_SIZE` (`256m`; at least eight times `RELIEF_MAX_UPLOAD_MB`, because
eight uploads may arrive at once), `RELIEF_UID` and `RELIEF_GID` (`10001`),
`RELIEF_IMAGE`.

Compose publishes the app on this computer only. If you start the image yourself,
write `docker run -p 127.0.0.1:8000:8000 …`: with a plain `-p 8000:8000` everybody
in your network can use the app, because it has no login.

The variants of one image are built in parallel processes that split the cores,
as far as memory allows; if memory runs out, the build is repeated one core at a
time. The result is the same for every number of cores.

## Behind Authelia or another login

The app has no login. See [docs/reverse-proxy.md](docs/reverse-proxy.md); ready
files for Caddy or nginx with Authelia are in
[docs/examples/](docs/examples/). If people reach the app under
a name such as `relief.example.org`, you have to add that name to
`RELIEF_ALLOWED_HOSTS`, see `unknown_host` under
[Troubleshooting](#troubleshooting). To report a security problem, read
[SECURITY.md](SECURITY.md).

## How it works without AI

Classic image processing and geometry: the background and the main colours are
found, every pixel is assigned to a colour, lines thinner than the printable
width are widened, the colour areas are traced as outlines and turned into
closed solids, and these are written as 3MF and STL. The same input gives the
same output. The optional photo AI only adds one step before all this: a model
marks the subject of a photo.

## Limits

* 2 to 8 colours, one image per job.
* Long side of a print 20 to 600 mm; your own print bed 50 to 1000 mm per side.
* No login, no user accounts: whoever knows the random id of a job can fetch it
  until it is deleted.
* SVG files that reference other files (`href`, `url()`, entities) are refused;
  the container has the DejaVu fonts only, so convert text to paths.
* SVG effects that are too expensive to calculate (more than 25 CPU seconds or
  1 GiB, for example wide outlines or many stacked shadows) are left out, and
  the page says so.
* The live 3D view works with a reduced resolution, so fine lines and engravings
  can differ slightly; the downloads have the full detail.
* Large sizes, several sizes or many colours need more time and memory. Plan
  4 GB for the container, 12 GB with the photo AI.

## Troubleshooting

| Message or symptom | What to do |
|---|---|
| The model is one colour in the slicer | Height changes show only in the layer preview after slicing. |
| A variant is missing, or "too large for this printer" | Plate and prime tower do not fit: choose a smaller size or a bigger printer. |
| `memory_limit` or `time_limit` | Smaller size, one size only, fewer colours; or raise the limits and the container memory. |
| `forbidden_origin` behind a proxy | Pass the `Host` header on, or set `RELIEF_ALLOWED_ORIGINS`. |
| `data folder is not writable` | The volume belongs to another user: set `RELIEF_UID` and `RELIEF_GID` to its owner, or remove the volume. |
| `engine_unavailable` | The installation is incomplete: rebuild the image. |
| `not_enough_memory` when cutting out a subject | The model needs about 8 GB free: close other programs, do not set `RELIEF_MEMORY_LIMIT` too low, with Docker Desktop give the virtual machine more memory. Everything else works without it. |
| `ai_unavailable`, or no option to cut out the subject | The running image has no photo AI: `make up PHOTO_AI=1`. A `RELIEF_IMAGE` in `.env` must end in `-photo-ai`. |
| Colours change at the wrong height (not Bambu Lab) | Your printer profile replaced the layer height, see *Printers and files*. |
| `make up` cannot reach docker | Your user may not use docker: `make up ENGINE="sudo docker"`. |

Messages of the server. The page shows them as a sentence, the log and the API
use the code:

| Code | Cause | What to do |
|---|---|---|
| `worker_crashed` | The program that computes ended unexpectedly, mostly for lack of memory. In the first published version detailed photos often aborted like this although memory was free; that is fixed. | `make update`. If it stays: choose a smaller size or fewer colours, set `RELIEF_WORKERS=1`, look at `make logs` and report the image as an issue. |
| `busy` | More previews were asked for at once than the server computes. | Wait a few seconds; the page often asks again by itself. On a strong machine raise `RELIEF_PARALLEL_PREVIEWS` or `RELIEF_PREVIEW_QUEUE`. |
| `queue_full` | Too many builds (or subject cut-outs) are waiting already. | Try again in a few minutes, or raise `RELIEF_QUEUE_LENGTH` for builds. |
| `storage_full` | The data folder has reached `RELIEF_DATA_MAX_MB` and nothing in it may be deleted yet. | Wait up to 15 minutes or for running builds, or raise `RELIEF_DATA_MAX_MB`. |
| `server_restarted` | The server was restarted while your job ran: an update, a reboot, or the machine stopped the container. | Start the job again. If it happens often, look at `make logs` and give the container more memory (`RELIEF_MEMORY_LIMIT`). |
| `rate_limited` | One client sent too many requests in a minute. Behind a proxy all users may count as one. | Wait a minute. Behind a proxy set `RELIEF_TRUSTED_PROXIES`, or raise `RELIEF_RATE_PER_MINUTE`. |
| `unknown_host` | You opened the app under a name it does not allow yet. This protects it from foreign web pages. | Put the name into `.env`, for example `RELIEF_ALLOWED_HOSTS=relief.example.org`, then `make up`. IP addresses, `localhost`, names without a dot and `*.local` work without it. |

## Development

```sh
make setup                              # locked environment (uv)
make qa test                            # ruff, coding rules, tests
make run                                # http://127.0.0.1:8000
make ui-check CHROMIUM=/usr/bin/chromium   # browser check
make image smoke scan                   # container
make image smoke scan PHOTO_AI=1        # with photo AI, needs 8 GB free memory
```

[docs/api.md](docs/api.md) describes the HTTP routes.

## Licence and origin

AGPL-3.0-or-later, see [LICENSE](LICENSE). The Bambu printer settings are derived
from the profiles of [Bambu Studio](https://github.com/bambulab/BambuStudio)
(AGPL-3.0); version and origin are recorded in
`src/relief_anything/export/resources/bambu/NOTICE`. The 3D view uses
[three.js](https://threejs.org) (MIT), included with its licence.

The photo AI image additionally contains the weights of BiRefNet-lite from the
[BiRefNet project](https://github.com/ZhengPeng7/BiRefNet) (Peng Zheng and
contributors), published under the MIT licence; licence text, origin and checksum
are in [LICENSES/birefnet/](LICENSES/birefnet/) and in the image next to the
model. According to the project the weights were trained, among others, on DIS5K,
a data set whose
[terms of use](https://github.com/xuebinqin/DIS/blob/main/DIS5K-Dataset-Terms-of-Use.pdf)
allow non-commercial use only. No training data is included. This is information,
not legal advice. The standard image contains no model.

## Deutsch

Aus Logos, Wappen, Schildern, Symbolen und Fotos werden farbige Reliefs für den
3D-Drucker. Alles läuft auf dem eigenen Rechner, ohne fremde Server. Das
Standard-Image arbeitet ohne KI; ein zweites, optionales Image kann bei Fotos das
Motiv freistellen.

Start: die Befehle oben unter *Quick start* ausführen (`make up` startet,
`make down` beendet) und `http://127.0.0.1:8000` öffnen. Bild oder Beispiel
wählen: Das 3D-Modell erscheint sofort und lässt sich mit Reglern anpassen
(Größe, Anzahl Farben, Höhe, Rand, Rahmen). *Druckdateien erzeugen* baut alle
drei Versionen. Die Oberfläche gibt es auf Deutsch, mit großer Schrift, hohem
Kontrast und Bedienung per Tastatur.

* **2 Farben:** Grundplatte und eine Relieffarbe, nur ein Filamentwechsel.
* **X Farben – wenige Wechsel:** jede Farbe hat ihre Höhe, ein Wechsel je Farbe.
* **X Farben – normal:** Farben nebeneinander mit sauberen Kanten, viele Wechsel
  (braucht AMS/MMU).

Fotos werden auf wenige Farbflächen reduziert; Logos und Wappen gelingen
deutlich besser.

**Foto-KI (optional):** `make up PHOTO_AI=1` startet das Image mit dem Zusatz
`-photo-ai` (ohne make: die `.env`-Zeile oben unter *Photo AI*). Mit *Motiv
freistellen* entfernt es den Hintergrund eines Fotos, braucht etwa 8 GB freien Arbeitsspeicher, 15 bis 60 s je
Bild und rund 200 MB mehr Download. Die Höhen des Reliefs werden dadurch nicht
besser, und bei Landschaften hilft es nicht. Die Gewichte stehen unter der
MIT-Lizenz; trainiert wurden sie u. a. mit DIS5K, dessen Nutzungsbedingungen nur
nicht-kommerzielle Verwendung erlauben (siehe *Licence and origin*, keine
Rechtsberatung).

Ohne Anmeldung gehört die App nicht ins offene Internet:
[docs/reverse-proxy.md](docs/reverse-proxy.md).
