# 3d-relief-anything

Turn logos, coats of arms, signs, icons and photos into multi-colour 3D print
reliefs. A self-hosted web app in one container: no AI, no cloud, no calls to
other servers. ([Deutsch](#deutsch))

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

`make` uses podman if it is installed, otherwise docker. To choose yourself:
`make up ENGINE=docker` or `make up ENGINE="sudo docker"`. For podman it starts
the user's podman socket if needed, because compose requires it.

Then: **1.** choose an image, **2.** check colours and size, **3.** download.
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
  background and strong contrast help.

The [`examples/`](examples/) folder has drawings to try.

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
```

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
| `RELIEF_PHOTO_AI_MODEL` | empty (photo AI image: set) | model file for "Cut out subject"; empty switches the feature off |
| `RELIEF_PHOTO_AI_MEMORY_MB` | `7500` | free memory needed to start a cut-out, and its limit |
| `RELIEF_PHOTO_AI_TIMEOUT_S` | `300` | longest cut-out |
| `RELIEF_RETENTION_HOURS` | `24` | uploads and results are deleted after this |
| `RELIEF_DATA_MAX_MB` | `2048` | size of the data folder; the oldest go first |
| `RELIEF_CLEANUP_INTERVAL_S` | `300` | how often old data is removed |
| `RELIEF_RATE_PER_MINUTE` | `90` | changing requests per client; live previews eight times, reading ten times as many |
| `RELIEF_TRUSTED_PROXIES` | empty | addresses or networks whose `X-Forwarded-*` headers count |
| `RELIEF_ALLOWED_ORIGINS` | empty | extra origins that may send changing requests |

Compose only: `RELIEF_PUBLISH_PORT` (`8000`), `RELIEF_MEMORY_LIMIT` (`4g`),
`RELIEF_UID` and `RELIEF_GID` (`10001`), `RELIEF_IMAGE`.

The variants of one image are built in parallel processes that split the cores,
as far as memory allows; if memory runs out, the build is repeated one core at a
time. The result is the same for every number of cores.

## Behind Authelia or another login

The app has no login. See [docs/reverse-proxy.md](docs/reverse-proxy.md); ready
files for Caddy with Authelia are in
[docs/examples/authelia/](docs/examples/authelia/).

## How it works without AI

Classic image processing and geometry: the background and the main colours are
found, every pixel is assigned to a colour, lines thinner than the printable
width are widened, the colour areas are traced as outlines and turned into
closed solids, and these are written as 3MF and STL. The same input gives the
same output.

## Limits

* 2 to 8 colours, one image per job.
* No login, no user accounts: whoever knows the random id of a job can fetch it
  until it is deleted.
* SVG files that reference other files (`href`, `url()`, entities) are refused;
  the container has the DejaVu fonts only, so convert text to paths.
* The live 3D view works with a reduced resolution, so fine lines and engravings
  can differ slightly; the downloads have the full detail.
* Large sizes, several sizes or many colours need more time and memory. Plan
  4 GB for the container.

## Troubleshooting

| Message or symptom | What to do |
|---|---|
| The model is one colour in the slicer | Height changes show only in the layer preview after slicing. |
| A variant is missing, or "too large for this printer" | Plate and prime tower do not fit: choose a smaller size or a bigger printer. |
| `memory_limit` or `time_limit` | Smaller size, one size only, fewer colours; or raise the limits and the container memory. |
| `forbidden_origin` behind a proxy | Pass the `Host` header on, or set `RELIEF_ALLOWED_ORIGINS`. |
| `data folder is not writable` | The volume belongs to another user: set `RELIEF_UID` and `RELIEF_GID` to its owner, or remove the volume. |
| `engine_unavailable` | The installation is incomplete: rebuild the image. |
| Colours change at the wrong height (not Bambu Lab) | Your printer profile replaced the layer height, see *Printers and files*. |
| `make up` cannot reach docker | Your user may not use docker: `make up ENGINE="sudo docker"`. |

## Development

```sh
make setup                              # locked environment (uv)
make qa test                            # ruff, coding rules, tests
make run                                # http://127.0.0.1:8000
make ui-check CHROMIUM=/usr/bin/chromium   # browser check
make image smoke scan                   # container
```

[docs/api.md](docs/api.md) describes the HTTP routes.

## Licence and origin

AGPL-3.0-or-later, see [LICENSE](LICENSE). The Bambu printer settings are derived
from the profiles of [Bambu Studio](https://github.com/bambulab/BambuStudio)
(AGPL-3.0); version and origin are recorded in
`src/relief_anything/export/resources/bambu/NOTICE`. The 3D view uses
[three.js](https://threejs.org) (MIT), included with its licence.

## Deutsch

Aus Logos, Wappen, Schildern, Symbolen und Fotos werden farbige Reliefs für den
3D-Drucker. Alles läuft auf dem eigenen Rechner, ohne KI und ohne fremde Server.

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
deutlich besser. Ohne Anmeldung gehört die App nicht ins offene Internet:
[docs/reverse-proxy.md](docs/reverse-proxy.md).
