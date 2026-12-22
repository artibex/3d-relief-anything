"""Read sliced G-code of Bambu Studio and PrusaSlicer for the tests.

Usage: ``scan(path)`` returns layers, tools, colour changes and every
extrusion segment; ``outside_moves(path, bed)`` the moves beyond the bed.
"""

from __future__ import annotations

import re  # tool commands
from dataclasses import dataclass, field  # scan result
from pathlib import Path  # G-code file

TOOL_CHANGE = re.compile(r"^T(\d+)(\s+H-?\d+)?\s*(;.*)?$")  # Bambu adds "H-1"
AXIS = re.compile(r"([XYE])(-?(?:\d*\.\d+|\d+|inf|nan))")  # coordinate words
MAX_TOOL = 200  # T255, T1000 and friends are service commands
# Layer markers of the two slicers: height of the layer top.
LAYER_MARKERS = ("; Z_HEIGHT: ", ";Z:")
FEATURE_MARKERS = ("; FEATURE: ", ";TYPE:")


@dataclass(frozen=True)
class Segment:
    """One extruding straight move."""

    z: float  # layer top
    tool: int
    group: str  # "model", "tower", "brim" or "custom"
    start: tuple[float, float]
    end: tuple[float, float]


@dataclass
class Scan:
    """What a G-code file does."""

    layers: list[float] = field(default_factory=list)
    changes: list[tuple[float, int]] = field(default_factory=list)  # z, tool
    pauses: list[float] = field(default_factory=list)  # heights of M600
    segments: list[Segment] = field(default_factory=list)

    def of(self, group: str) -> list[Segment]:
        """Segments of one group. Args: group. Returns: list."""
        return [segment for segment in self.segments if segment.group == group]


def _group(feature: str) -> str:
    """Classify an extrusion role. Args: feature text. Returns: group name."""
    lowered = feature.lower()
    if "tower" in lowered:
        return "tower"
    # Skirt and brim are helpers, not part of the model.
    if "brim" in lowered or "skirt" in lowered:
        return "brim"
    return "custom" if lowered == "custom" else "model"


def _marker(line: str, markers: tuple[str, ...]) -> str | None:
    """Value after one of the slicers' comment markers.

    Args: line; markers prefixes. Returns: value or None.
    """
    # Bambu and Prusa word their markers differently.
    for marker in markers:
        if line.startswith(marker):
            return line[len(marker) :].strip()
    return None


def scan(path: Path) -> Scan:
    """Walk through a G-code file.

    Args: path G-code. Returns: Scan.
    """
    result = Scan()
    tool, group, position = 0, "custom", (0.0, 0.0)
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith(";"):
            height = _marker(line, LAYER_MARKERS)
            feature = _marker(line, FEATURE_MARKERS)
            # A layer or feature comment changes the running state.
            if height is not None:
                result.layers.append(float(height))
            elif feature is not None:
                group = _group(feature)
        elif line.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
            words = dict(AXIS.findall(line.split(";")[0]))
            target = (
                float(words.get("X", position[0])),
                float(words.get("Y", position[1])),
            )
            moved = "X" in words or "Y" in words
            # Only moves that push filament while moving draw something.
            if result.layers and moved and float(words.get("E", 0)) > 0:
                z = result.layers[-1]
                result.segments.append(Segment(z, tool, group, position, target))
            # Remember where the next move starts.
            position = target
        elif line.startswith("M600"):
            result.pauses.append(result.layers[-1])
        # Service tool numbers are not filament changes.
        elif match := TOOL_CHANGE.match(line):
            selected = int(match.group(1))
            # Repeating the active tool is no change.
            if selected < MAX_TOOL and selected != tool:
                tool = selected
                result.changes.append((result.layers[-1] if result.layers else 0, tool))
    return result


def outside_moves(path: Path, bed: tuple[float, float]) -> set[str]:
    """Absolute moves that leave the bed, machine G-code included.

    Args: path G-code; bed (width, depth) of the whole plate.
    Returns: distinct comment-free lines.
    """
    # Relative moves say nothing about the bed.
    outside, relative = set(), False
    for line in path.read_text(errors="replace").splitlines():
        code = " ".join(line.split(";")[0].split())
        if code.startswith(("G91", "G90")):
            relative = code.startswith("G91")
        elif not relative and code.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
            # Only absolute X and Y can leave the plate.
            words = dict(AXIS.findall(code))
            limits = zip("XY", bed, strict=True)
            # One axis outside is enough.
            if any(
                axis in words and not 0 <= float(words[axis]) <= size
                for axis, size in limits
            ):
                outside.add(code)
    return outside
