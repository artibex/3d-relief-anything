"""Bilingual print notes (German and English) shipped with the STL files.

Usage: ``print_notes(model, plate_folders, project_hint)`` returns the
text of the README inside the STL archive.
"""

from __future__ import annotations

from relief_anything.contracts import VariantModel
from relief_anything.export.bands import layer_number

RULE = "=" * 66  # separates the two languages

# Fixed sentences of both languages, keyed alike.
TEXTS = {
    "de": {
        "title": "Druckhinweise – Farbrelief",
        "layers": "Schichthöhen (im Druckprofil so einstellen): erste Schicht "
        "{first} mm, danach {layer} mm",
        "order": "Filamente (Reihenfolge = Slot):",
        "changes": "Filamentwechsel nach Höhe (bei allen Größen gleich):",
        "change": "  ab Schicht {number} (Oberkante {z} mm): {filament}",
        "start": "  Schicht 1: {filament}",
        "manual": "Ohne AMS/MMU an jeder dieser Schichten eine Pause bzw. M600 setzen.",
        "parts": "Farbe je Teil: kein Wechsel nach Höhe. Dafür ist eine "
        "Mehrfarbeinheit (AMS/MMU/Werkzeugwechsler) nötig.",
        "folders": "STL-Dateien (je Größe ein Ordner, je Filament eine Datei):",
        "import": "Alle Dateien eines Ordners zusammen laden, als EIN Objekt mit "
        "mehreren Teilen. Nicht verschieben, nicht einzeln auf die Platte legen.",
        "orca": "OrcaSlicer: die Datei *_colour.3mf oder diese STL-Dateien laden; "
        "für Bambu-Drucker geht auch das Bambu-Projekt.",
    },
    "en": {
        "title": "Print notes – colour relief",
        "layers": "Layer heights (set them in the print profile): first layer "
        "{first} mm, then {layer} mm",
        "order": "Filaments (order = slot):",
        "changes": "Filament changes by height (same for every size):",
        "change": "  from layer {number} (top at {z} mm): {filament}",
        "start": "  layer 1: {filament}",
        "manual": "Without AMS/MMU add a pause or M600 at each of these layers.",
        "parts": "Colour by part: no changes by height. A multi-material unit "
        "(AMS/MMU/tool changer) is required.",
        "folders": "STL files (one folder per size, one file per filament):",
        "import": "Load all files of a folder together, as ONE object with several "
        "parts. Do not move them or drop them onto the bed one by one.",
        "orca": "OrcaSlicer: open the *_colour.3mf file or these STL files; "
        "for Bambu printers the Bambu project works as well.",
    },
}


def _filament_label(model: VariantModel, index: int) -> str:
    """Number, name and colour of a filament.

    Args: model; index 0-based. Returns: text.
    """
    filament = model.filaments[index]
    return f"{index + 1}: {filament.name} {filament.hex.upper()}"


def _change_lines(model: VariantModel, texts: dict) -> list[str]:
    """The height changes with layer numbers.

    Args: model variant; texts of one language. Returns: lines.
    """
    if model.variant == "parts":
        return [texts["parts"]]
    # The first plate part starts the print with its own filament.
    base = model.plates[0].parts[0].filament_index
    lines = [texts["changes"]]
    lines.append(texts["start"].format(filament=_filament_label(model, base)))
    # Slicers show layer numbers, so name both.
    for change in sorted(model.colour_changes, key=lambda item: item.print_z_mm):
        number = layer_number(change.print_z_mm, model.first_layer_mm, model.layer_mm)
        label = _filament_label(model, change.filament_index)
        # Two decimals match the height shown in the preview.
        z_text = f"{change.print_z_mm:.2f}"
        lines.append(texts["change"].format(number=number, z=z_text, filament=label))
    return [*lines, texts["manual"]]


def _language_block(
    model: VariantModel, folders: dict[str, list[str]], language: str
) -> list[str]:
    """All notes in one language.

    Args: model; folders name -> STL file names; language "de" or "en".
    Returns: lines.
    """
    texts = TEXTS[language]
    # Sentence templates are filled per language.
    heights = {
        "first": f"{model.first_layer_mm:g}",
        "layer": f"{model.layer_mm:g}",
    }
    lines = [texts["title"], "", texts["layers"].format(**heights), "", texts["order"]]
    lines += [
        f"  {_filament_label(model, index)}" for index in range(len(model.filaments))
    ]
    # Changes first, then where to find the files.
    lines += ["", *_change_lines(model, texts), "", texts["folders"]]
    lines += [f"  {folder}/: {', '.join(files)}" for folder, files in folders.items()]
    return [*lines, "", texts["import"], texts["orca"]]


def print_notes(model: VariantModel, folders: dict[str, list[str]]) -> str:
    """German and English notes of one variant.

    Args: model variant; folders folder name -> STL file names.
    Returns: text with Windows line endings, readable everywhere.
    """
    german = _language_block(model, folders, "de")
    english = _language_block(model, folders, "en")
    return "\r\n".join([*german, "", RULE, "", *english]) + "\r\n"
