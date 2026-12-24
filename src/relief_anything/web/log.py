"""The one logger of the web server.

Usage: ``LOG.warning("...")``. ``relief-anything serve`` configures its output.
"""
from __future__ import annotations

import logging  # server messages

LOG = logging.getLogger("relief_anything")  # server log
