"""The options of ``relief-anything build`` and the types that check their values.

Usage: ``add_build_options(commands.add_parser("build"))``. The contract is only
imported inside the functions, for the reason ``cli`` gives.
"""
from __future__ import annotations

import argparse  # command line options
from pathlib import Path  # files
from typing import get_args  # the choices behind the contract's types

# Option, the request field it sets and its help; "{range}" is filled in.
LIMITED_OPTIONS = (
    ("--texture", "texture_mm", "surface structure in mm, {range} (0 = flat)"),
    ("--relief", "relief_scale", "relief height factor, {range}"),
    ("--base", "base_mm", "base plate in mm, {range}"),
    ("--min-line", "min_feature_mm", "finest printed line in mm, {range}"),
    # Layer heights: the ones the slicer will use.
    ("--first-layer", "first_layer_mm", "first layer in mm, {range}"),
    ("--layer", "layer_mm", "layers of variants two and swap in mm, {range}"),
    ("--parts-layer", "parts_layer_mm", "layers of variant parts in mm, {range}"),
)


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


def add_build_options(parser: argparse.ArgumentParser) -> None:
    """Define the options of the build command.

    Args:
        parser: Parser of "build".

    Returns:
        Nothing.
    """
    _add_output_options(parser)
    _add_image_options(parser)
    # Numbers with a range in the contract come last in the help.
    _add_limited_options(parser)


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    """Define what is read, what is written and for which printer.

    Args:
        parser: Parser of "build".

    Returns:
        Nothing.
    """
    # Choices and defaults are the ones of the contract, shared with the web side.
    from relief_anything.contracts import (
        MAX_COLOURS,
        MIN_COLOURS,
        VARIANTS,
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


def _add_image_options(parser: argparse.ArgumentParser) -> None:
    """Define how the image is read and which outline the plate gets.

    Args:
        parser: Parser of "build".

    Returns:
        Nothing.
    """
    from relief_anything.contracts import (
        BackgroundMode,
        ImageMode,
        OutlineShape,
        ReliefRequest,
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


def _add_limited_options(parser: argparse.ArgumentParser) -> None:
    """Define the numbers that argparse checks against the shared limits.

    Args:
        parser: Parser of "build".

    Returns:
        Nothing.
    """
    from relief_anything.contracts import LIMITS, ReliefRequest

    for option, setting, text in LIMITED_OPTIONS:
        lowest, highest = LIMITS[setting]
        parser.add_argument(
            option,
            # The parsed value carries the name of the request field.
            dest=setting,
            metavar=option.lstrip("-").replace("-", "_").upper(),
            type=_bounded(lowest, highest),
            default=getattr(ReliefRequest, setting),
            help=text.format(range=f"{lowest:g} to {highest:g}"),
        )
