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
from typing import get_args  # the choices behind the contract's types

PROGRAM = "relief-anything"  # name in help texts


def _sizes(text: str) -> list[float]:
    """Parse "160" or "120,200" into millimetres.

    Args:
        text: Value of --size.

    Returns:
        Long sides in mm.

    Raises:
        argparse.ArgumentTypeError: Not a number in the printable range.
    """
    from relief_anything.contracts import LIMITS  # one source for every bound

    lowest, highest = LIMITS["long_sides_mm"]
    # Anything that is no list of numbers counts as out of range.
    try:
        sizes = [float(part) for part in text.split(",") if part.strip()]
    except ValueError:
        sizes = []
    # An empty list is as useless as a size outside the range.
    if not sizes or not all(lowest <= size <= highest for size in sizes):
        message = f"sizes are {lowest:g} to {highest:g} (mm)"
        raise argparse.ArgumentTypeError(message)
    return sizes


def _bed(text: str) -> tuple[float, float]:
    """Parse "220x220".

    Args:
        text: Value of --bed.

    Returns:
        Width and depth in mm.

    Raises:
        argparse.ArgumentTypeError: Wrong format.
    """
    width, _, depth = text.lower().partition("x")
    try:
        return float(width), float(depth)
    except ValueError:
        # The original float error would not help the user.
        raise argparse.ArgumentTypeError("write the bed as 220x220") from None


def _bounded(low: float, high: float):
    """Make an argument type for a number within limits.

    Args:
        low: Smallest value.
        high: Largest value.

    Returns:
        Function that parses the text of an option.
    """

    def parse(text: str) -> float:
        """Parse and check one value.

        Args:
            text: Value of the option.

        Returns:
            The number.

        Raises:
            argparse.ArgumentTypeError: No number or outside the limits.
        """
        try:
            number = float(text)
        except ValueError:
            number = None
        # NaN fails both comparisons and is refused as well.
        if number is None or not low <= number <= high:
            raise argparse.ArgumentTypeError(f"a number from {low:g} to {high:g}")
        return number

    return parse


def _add_build_options(parser: argparse.ArgumentParser) -> None:
    """Define the options of the build command.

    Args:
        parser: Parser of "build".

    Returns:
        Nothing.
    """
    # Choices and defaults are the ones of the contract, shared with the web side.
    from relief_anything.contracts import (
        LIMITS,
        MAX_COLOURS,
        MIN_COLOURS,
        VARIANTS,
        BackgroundMode,
        ImageMode,
        OutlineShape,
        ReliefRequest,
    )

    parser.add_argument("image", type=Path, help="PNG, JPG, WebP or SVG file")
    parser.add_argument("--out", type=Path, required=True, help="output folder")
    parser.add_argument(
        "--printer", default=ReliefRequest.printer_id, help="see 'printers'"
    )
    # Printer and its bed.
    parser.add_argument("--bed", type=_bed, help="bed of --printer custom, 220x220")
    default_size = ReliefRequest.long_sides_mm[0]
    parser.add_argument(
        "--size",
        type=_sizes,
        action="extend",
        help=f"long side in mm, repeatable (default {default_size:g})",
    )
    # Without --variant all three are built.
    parser.add_argument(
        "--variant",
        choices=VARIANTS,
        action="append",
        help="repeatable (default all three)",
    )
    colour_counts = range(MIN_COLOURS, MAX_COLOURS + 1)
    parser.add_argument(
        "--colours", type=int, choices=colour_counts, help="default automatic"
    )
    # How the image is read.
    parser.add_argument(
        "--mode", choices=get_args(ImageMode), default=ReliefRequest.mode
    )
    parser.add_argument(
        "--background",
        choices=get_args(BackgroundMode),
        default=ReliefRequest.background,
        help="subject: cut out the main subject (needs RELIEF_PHOTO_AI_MODEL)",
    )
    # Border and rim around the motif.
    parser.add_argument(
        "--outline", choices=get_args(OutlineShape), default=ReliefRequest.outline
    )
    parser.add_argument(
        "--margin", type=float, default=ReliefRequest.margin_mm, help="border in mm"
    )
    # Shape of the plate.
    parser.add_argument(
        "--frame", type=float, default=ReliefRequest.frame_mm, help="raised rim in mm"
    )
    # The two shaping values the engine bounds; argparse refuses them early.
    lowest, highest = LIMITS["texture_mm"]
    parser.add_argument(
        "--texture",
        type=_bounded(lowest, highest),
        default=ReliefRequest.texture_mm,
        help=f"surface structure in mm, {lowest:g} to {highest:g} (0 = flat)",
    )
    lowest, highest = LIMITS["relief_scale"]
    parser.add_argument(
        "--relief",
        type=_bounded(lowest, highest),
        default=ReliefRequest.relief_scale,
        help=f"relief height factor, {lowest:g} to {highest:g}",
    )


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
    _add_build_options(commands.add_parser("build", help="convert one image"))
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
        texture_mm=arguments.texture,
        relief_scale=arguments.relief,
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
