"""Build the printable model of one variant.

Usage: ``build_variant(path, request, variant, progress, workers)``. The
result does not depend on the number of workers.
"""
from collections.abc import Callable  # progress callback type

import numpy as np  # present classes

from relief_anything.contracts import ReliefRequest, VariantModel
from relief_anything.engine.levels import Scheme, height_plan
from relief_anything.engine.model import GeometryTask, build_plate

# pool and thread caps
from relief_anything.engine.parallel import limit_threads, worker_map
from relief_anything.engine.plate import PlateTask, classify_plate
from relief_anything.engine.preview import prepare_job


def present_classes(plates: list) -> tuple:
    """Classes that occur on any plate, the base always included.

    Args:
        plates: PlateMaps list.

    Returns:
        Ascending tuple of class ids.
    """
    found = {0}  # the base plate always exists
    for maps in plates:  # union over all sizes
        found.update(int(v) for v in np.unique(maps.classes[maps.outline]))
    return tuple(sorted(found))


def collect_notes(job_notes: tuple, plates: list, dropped: bool) -> tuple:
    """Unique warning codes in a stable order.

    Args:
        job_notes: Codes of the colour scheme.
        plates: PlateMaps list.
        dropped: True when a palette colour is not printed at all.

    Returns:
        Tuple of codes.
    """
    codes = list(job_notes)  # scheme first
    for maps in plates:  # then the plates
        codes.extend(maps.warnings)
    if dropped:  # a colour vanished at this size
        codes.append("colour_dropped")
    return tuple(dict.fromkeys(codes))


def shared_plan(scheme: Scheme, plates: list, request: ReliefRequest,
                variant: str) -> tuple:
    """Height plan of all plates, used by the build and the 3D preview.

    Args:
        scheme: Colour scheme.
        plates: PlateMaps list.
        request: Build request.
        variant: ``two``, ``swap`` or ``parts``.

    Returns:
        (present class ids, HeightPlan).
    """
    used = present_classes(plates)  # colours that are really printed
    engraved = any(maps.engraved.any() for maps in plates)  # recess
    layer = layer_height(request, variant)  # layer grid of the variant
    return used, height_plan(scheme, used, engraved, request, layer)


def layer_height(request: ReliefRequest, variant: str) -> float:
    """Layer height the variant is printed with.

    Args:
        request: Build request.
        variant: Variant id.

    Returns:
        Height in mm.
    """
    return request.parts_layer_mm if variant == "parts" else request.layer_mm


def colour_dropped(scheme: Scheme, used: tuple, palette: tuple) -> bool:
    """Whether a wanted colour is not printed at all.

    Args:
        scheme: Colour scheme.
        used: Present class ids.
        palette: PaletteColour tuple of the request.

    Returns:
        True when fewer classes are present than asked for.
    """
    wanted = set(scheme.class_of_colour[:len(palette)].tolist())  # classes
    return len(used) < len(wanted)


def build_variant(path, request: ReliefRequest, variant: str,
                  progress: Callable[[float, str], None],
                  workers: int = 1) -> VariantModel:
    """Model all sizes of one variant.

    Args:
        path: Upload location.
        request: Build request.
        variant: ``two``, ``swap`` or ``parts``.
        progress: Receives a fraction and a step key.
        workers: CPU cores this call may use.

    Returns:
        VariantModel with one plate per requested size.
    """
    workers = max(1, int(workers))  # at least one core
    limit_threads(workers)  # cap the image library
    progress(0.02, "load_image")  # decoding and palette study
    job = prepare_job(path, request, variant)  # validates the request
    progress(0.1, "classify")
    sizes = request.long_sides_mm  # one plate per size
    share = max(1, workers // len(sizes))  # cores inside one plate
    with worker_map(len(sizes), workers) as run:  # one process per plate
        plates = run(classify_plate, [
            PlateTask(job.study, job.shades, request, job.scheme, size,
                      workers=share) for size in sizes])
        used, plan = shared_plan(job.scheme, plates, request, variant)
        progress(0.45, "model")  # geometry is the long part
        models = run(build_plate, [
            GeometryTask(maps, plan, variant, request.texture_mm, share)
            for maps in plates])
    progress(1.0, "done")
    dropped = colour_dropped(job.scheme, used, request.palette)
    return VariantModel(
        variant, plan.filaments, tuple(models), request.first_layer_mm,
        layer_height(request, variant),
        () if variant == "parts" else plan.colour_changes,
        collect_notes(job.scheme.notes, plates, dropped))
