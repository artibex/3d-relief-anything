"""Units of measure that several packages count in.

Usage: ``from relief_anything.units import MEGABYTE``. It imports nothing, so
also a worker may load it before its thread limits are set.
"""

MEGABYTE = 1024 * 1024  # bytes per megabyte
