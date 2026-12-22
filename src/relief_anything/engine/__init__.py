"""Image-to-mesh engine: analysis, preview and printable relief meshes.

Usage: ``analyze_image``, ``render_preview`` and ``build_variant``.
"""
from relief_anything.engine.loading import load_image  # RGBA loader

__all__ = ["load_image"]  # public functions of the engine
