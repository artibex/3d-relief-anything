"""Build the printable model of one variant.

Usage: ``build_variant(path, request, variant, progress, workers)``. The
result does not depend on the number of workers.
"""
from collections.abc import Callable  # progress callback type

import numpy as np  # present classes

from relief_anything.contracts import ReliefRequest, VariantModel
from relief_anything.engine.levels import height_plan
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
    layer = request.parts_layer_mm if variant == "parts" else request.layer_mm
    with worker_map(len(sizes), workers) as run:  # one process per plate
        plates = run(classify_plate, [
            PlateTask(job.study, job.shades, request, job.scheme, size,
                      workers=share) for size in sizes])
        used = present_classes(plates)  # colours that are really printed
        engraved = any(maps.engraved.any() for maps in plates)  # recess
        plan = height_plan(job.scheme, used, engraved, request, layer)
        progress(0.45, "model")  # geometry is the long part
        models = run(build_plate, [
            GeometryTask(maps, plan, variant, request.texture_mm, share)
            for maps in plates])
    progress(1.0, "done")
    dropped = len(used) < len(set(job.scheme.class_of_colour[
        :len(request.palette)].tolist()))  # fewer colours than asked
    return VariantModel(
        variant, plan.filaments, tuple(models), request.first_layer_mm,
        layer, () if variant == "parts" else plan.colour_changes,
        collect_notes(job.scheme.notes, plates, dropped))
