"""Request bodies of the API with their bounds.

Usage: ``body.request.to_contract()`` turns validated input into the
ReliefRequest of the contracts.
"""
from __future__ import annotations

from typing import Annotated  # bounded field types

from pydantic import BaseModel, ConfigDict, Field, field_validator  # validation

from relief_anything.contracts import (
    MAX_COLOURS,
    MIN_COLOURS,
    AnalyzeOptions,
    BackgroundMode,
    ImageMode,
    OutlineShape,
    PaletteColour,
    ReliefRequest,
    TwoColourGroup,
    VariantId,
)

MAX_MERGED_COLOURS = 16  # image colours folded into one entry
Channel = Annotated[int, Field(ge=0, le=255)]
Rgb = tuple[Channel, Channel, Channel]
Millimetres = Annotated[float, Field(allow_inf_nan=False)]
LongSide = Annotated[float, Field(ge=20, le=1000, allow_inf_nan=False)]
# Custom beds from small to very large printers.
BedSide = Annotated[float, Field(ge=50, le=2000, allow_inf_nan=False)]


class StrictModel(BaseModel):
    """Unknown fields are refused, so typos do not pass silently."""

    model_config = ConfigDict(extra="forbid")


class PaletteColourIn(StrictModel):
    """One colour of the list."""

    source_rgb: Rgb
    filament_hex: Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
    area_share: Annotated[float, Field(ge=0, le=1)]
    # Side in the two-colour version and image colours merged in.
    two_colour_group: TwoColourGroup
    merged_rgbs: Annotated[list[Rgb], Field(max_length=MAX_MERGED_COLOURS)] = []

    def to_contract(self) -> PaletteColour:
        """Convert to the shared type.

        Returns:
            The palette colour.
        """
        return PaletteColour(
            self.source_rgb,
            self.filament_hex.upper(),
            self.area_share,
            self.two_colour_group,
            tuple(self.merged_rgbs),
        )


class ReliefRequestIn(StrictModel):
    """Everything the user chose; the bounds keep builds sensible."""

    palette: Annotated[
        list[PaletteColourIn],
        Field(min_length=MIN_COLOURS, max_length=MAX_COLOURS),
    ]
    printer_id: Annotated[str, Field(pattern=r"^[a-z0-9_]{1,60}$")] = "bambu_p2s"
    bed_mm: tuple[BedSide, BedSide] | None = None
    # What to build and at which sizes.
    variants: Annotated[list[VariantId], Field(min_length=1, max_length=3)] = [
        "two",
        "swap",
        "parts",
    ]
    long_sides_mm: Annotated[list[LongSide], Field(min_length=1, max_length=6)] = [
        160.0
    ]
    mode: ImageMode = "auto"
    background: BackgroundMode = "auto"
    # Shape of the plate and its border.
    outline: OutlineShape = "motif"
    margin_mm: Annotated[Millimetres, Field(ge=0, le=30)] = 4.0
    frame_mm: Annotated[Millimetres, Field(ge=0, le=20)] = 0.0
    base_mm: Annotated[Millimetres, Field(ge=0.6, le=10)] = 2.0
    # Printability and surface.
    min_feature_mm: Annotated[Millimetres, Field(ge=0.2, le=3)] = 0.45
    texture_mm: Annotated[Millimetres, Field(ge=0, le=1.5)] = 0.6
    relief_scale: Annotated[float, Field(ge=1, le=3, allow_inf_nan=False)] = 1.0
    first_layer_mm: Annotated[Millimetres, Field(ge=0.08, le=0.6)] = 0.2
    # Thinner layers give finer height steps.
    layer_mm: Annotated[Millimetres, Field(ge=0.04, le=0.4)] = 0.12
    # Layer heights of the two print methods.
    parts_layer_mm: Annotated[Millimetres, Field(ge=0.04, le=0.4)] = 0.2

    def to_contract(self) -> ReliefRequest:
        """Convert to the shared type, without repeated sizes or variants.

        Returns:
            The request.
        """
        values = self.model_dump(exclude={"palette", "variants", "long_sides_mm"})
        return ReliefRequest(
            palette=tuple(colour.to_contract() for colour in self.palette),
            variants=tuple(dict.fromkeys(self.variants)),
            long_sides_mm=tuple(dict.fromkeys(self.long_sides_mm)),
            **values,
        )


class AnalysisIn(StrictModel):
    """Options of a repeated colour analysis."""

    # A plain int, because query parameters arrive as text; 0 = automatic.
    max_colours: Annotated[int, Field(ge=0, le=MAX_COLOURS)] = 0
    mode: ImageMode = "auto"
    background: BackgroundMode = "auto"

    @field_validator("max_colours")
    @classmethod
    def refuse_one_colour(cls, value: int) -> int:
        """A relief needs at least two colours.

        Args:
            value: Wished colour count.

        Returns:
            The value.
        """
        if 0 < value < MIN_COLOURS:
            raise ValueError("use 0 or at least 2 colours")
        return value

    def to_contract(self) -> AnalyzeOptions:
        """Convert to the shared type.

        Returns:
            The options.
        """
        return AnalyzeOptions(**self.model_dump())


class PreviewIn(StrictModel):
    """One preview picture."""

    request: ReliefRequestIn
    variant: VariantId


class JobIn(StrictModel):
    """A build of an uploaded image."""

    upload_id: str
    request: ReliefRequestIn
