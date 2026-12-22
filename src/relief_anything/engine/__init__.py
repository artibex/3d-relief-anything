"""Image-to-mesh engine: analysis, preview and printable relief meshes.

Usage: ``analyze_image``, ``render_preview`` and ``build_variant``.
"""
from relief_anything.engine.analysis import analyze_image  # palette
from relief_anything.engine.loading import load_image  # RGBA loader
from relief_anything.engine.preview import render_preview  # top view PNG
from relief_anything.engine.variant import build_variant  # meshes

__all__ = [  # public functions of the engine
    "analyze_image", "build_variant", "load_image", "render_preview"]
