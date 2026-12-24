"""Command line: ``relief-anything serve | build | printers``.

Usage: ``relief-anything build logo.png --printer bambu_p2s --size 160 --out out/``.
Heavy imports happen inside the commands, because worker processes load this
module again before their thread limits are set.
"""
from __future__ import annotations

import argparse  # command line options
import logging  # server messages
import sys  # exit status and error output
import tempfile  # cut-out of one build
from dataclasses import replace  # apply options to the settings
from pathlib import Path  # files

# The options of "build" live next door.
from relief_anything.cli_options import LIMITED_OPTIONS, add_build_options

PROGRAM = "relief-anything"  # name in help texts


def build_parser() -> argparse.ArgumentParser:
    """Define all commands.

    Returns:
        The parser.
    """
    parser = argparse.ArgumentParser(prog=PROGRAM, description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start the web interface")
    # Server options override the environment.
    serve.add_argument("--host", help="default RELIEF_HOST or 127.0.0.1")
    serve.add_argument("--port", type=int, help="default RELIEF_PORT or 8000")
    serve.add_argument("--data-dir", type=Path, help="default RELIEF_DATA_DIR")
    add_build_options(commands.add_parser("build", help="convert one image"))
    # Printer ids are needed for --printer.
    commands.add_parser("printers", help="list printer ids")
    return parser


def serve(arguments: argparse.Namespace, backends) -> int:
    """Run the web server until it is stopped.

    Args:
        arguments: Parsed options.
        backends: Engine and export modules, or None for the real ones.

    Returns:
        Exit status 0.
    """
    import uvicorn  # web server

    from relief_anything.runtime.settings import Settings
    from relief_anything.web.app import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    # Command line options win over RELIEF_* variables.
    settings = Settings.from_env()
    chosen = {
        "host": arguments.host,
        "port": arguments.port,
        "data_dir": arguments.data_dir,
    }
    settings = replace(settings, **{k: v for k, v in chosen.items() if v is not None})
    uvicorn.run(
        create_app(settings, backends),
        host=settings.host,
        port=settings.port,
        # Forwarded headers are read by the app, only from trusted proxies.
        proxy_headers=False,
        server_header=False,
        timeout_graceful_shutdown=5,
    )
    return 0


def show_progress():
    """Make a progress callback that prints each new line once.

    Returns:
        Function of (fraction, step) that writes to stderr.
    """
    last_line = ""

    def show(fraction: float, step: str) -> None:
        """Print a progress line when it changes.

        Args:
            fraction: Share done.
            step: Step key.

        Returns:
            Nothing.
        """
        nonlocal last_line
        line = f"{fraction:4.0%} {step}"
        if line != last_line:
            # Progress goes to stderr, so stdout holds only file paths.
            print(line, file=sys.stderr)
            last_line = line

    return show


def cut_out_subject(image: Path, folder: Path, backends) -> Path:
    """Cut out the subject of a photo for one build.

    Args:
        image: Photo of the user.
        folder: Temporary folder for the cut-out.
        backends: Engine, export and photo model modules.

    Returns:
        The cut-out, or the photo itself when there is nothing to cut out.

    Raises:
        ReliefError: ai_unavailable, not_enough_memory or a failed run.
    """
    from relief_anything.contracts import ReliefError
    from relief_anything.photo_ai.isolated import run_cut_out, subject_available
    from relief_anything.runtime.settings import Settings

    # The same test of availability as the web interface.
    settings = Settings.from_env()
    if not subject_available(settings, backends):
        raise ReliefError(
            "ai_unavailable", "set RELIEF_PHOTO_AI_MODEL and install the photo-ai extra"
        )
    target = folder / "subject.png"
    # In its own process, so a crash or an out-of-memory kill becomes a code.
    warnings = run_cut_out(
        image, target, settings=settings, backends=backends, on_progress=show_progress()
    )
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return target if target.is_file() else image


def build(arguments: argparse.Namespace, backends) -> int:
    """Convert one image into printable files.

    Args:
        arguments: Parsed options.
        backends: Engine and export modules, or None for the real ones.

    Returns:
        Exit status 0.

    Raises:
        ReliefError: Expected failure.
    """
    from relief_anything.build import Backends

    # Tests pass their fakes here.
    backends = backends or Backends()
    if arguments.background != "subject":
        return build_files(arguments, backends, arguments.image)
    with tempfile.TemporaryDirectory(prefix="relief-subject-") as folder:
        source = cut_out_subject(arguments.image, Path(folder), backends)
        # The engine reads the cut-out by its transparency.
        arguments.background = "auto"
        return build_files(arguments, backends, source)


def build_files(arguments: argparse.Namespace, backends, image: Path) -> int:
    """Analyse and build the image the engine shall read.

    Args:
        arguments: Parsed options.
        backends: Engine and export modules.
        image: File to convert.

    Returns:
        Exit status 0.

    Raises:
        ReliefError: Expected failure.
    """
    from relief_anything.build import load_backend, run_build
    from relief_anything.contracts import VARIANTS, AnalyzeOptions, ReliefRequest
    from relief_anything.runtime.names import slug_of

    # An empty palette means: run_build suggests one itself.
    palette = ()
    # A wished colour count needs its own analysis; otherwise run_build does it.
    if arguments.colours:
        options = AnalyzeOptions(
            arguments.colours, arguments.mode, arguments.background
        )
        engine = load_backend(backends.engine)
        palette = engine.analyze_image(image, options).palette
    # An empty palette tells run_build to suggest one.
    request = ReliefRequest(
        palette=palette,
        printer_id=arguments.printer,
        bed_mm=arguments.bed,
        variants=tuple(dict.fromkeys(arguments.variant or VARIANTS)),
        long_sides_mm=tuple(
            dict.fromkeys(arguments.size or ReliefRequest.long_sides_mm)
        ),
        mode=arguments.mode,
        background=arguments.background,
        outline=arguments.outline,
        margin_mm=arguments.margin,
        frame_mm=arguments.frame,
        # Parsed under the names of the request fields.
        **{field: getattr(arguments, field) for _, field, _ in LIMITED_OPTIONS},
    )
    result = run_build(
        image,
        request,
        # The files are named after the photo, not after its cut-out.
        slug_of(arguments.image.name),
        arguments.out,
        show_progress(),
        backends=backends,
    )
    for warning in result.warnings:
        # Warnings do not change the exit status.
        print(f"warning: {warning}", file=sys.stderr)
    for output in result.files:
        print(output.path)
    return 0


def printers(_arguments: argparse.Namespace, backends) -> int:
    """List the printer ids.

    Args:
        _arguments: Unused.
        backends: Engine and export modules, or None for the real ones.

    Returns:
        Exit status 0.
    """
    from relief_anything.build import Backends, load_backend

    export = load_backend((backends or Backends()).export)
    for printer in export.list_printers():
        # One line per printer.
        width, depth = printer.bed_mm
        print(f"{printer.printer_id:20} {printer.vendor} {printer.name}", end="")
        print(f" ({width:g} x {depth:g} mm)")
    return 0


def main(argv: list[str] | None = None, backends=None) -> int:
    """Entry point of the ``relief-anything`` command.

    Args:
        argv: Arguments, default from the command line.
        backends: Engine and export modules, for tests.

    Returns:
        Exit status: 0 success, 1 failed, 130 interrupted.
    """
    arguments = build_parser().parse_args(argv)
    command = {"serve": serve, "build": build, "printers": printers}
    from relief_anything.contracts import ReliefError  # numpy: after parsing

    try:
        return command[arguments.command](arguments, backends)
    except ReliefError as error:
        print(f"error: {error}", file=sys.stderr)
    except (OSError, ValueError) as error:
        # Unreadable files and wrong settings end with a message, not a traceback.
        print(f"error: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    # Exit status of the chosen command.
    sys.exit(main())
