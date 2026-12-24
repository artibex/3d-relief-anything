"""Rendering of drawings with filters in an interpreter with its own limits.

Usage: ``png = render_limited(svg_text, cpu_seconds)``. No bound on values covers all
filter costs (transforms, many filtered elements), so time and memory are bounded.
"""
import logging  # note when a limit was hit
import subprocess  # interpreter that may be killed
import sys  # its path

# Both attempts must fit into the preview limit of 60 s (RELIEF_PREVIEW_TIMEOUT_S):
# 25 s + 20 s here, 15 s left for worker start, analysis and surface (measured: 3 s).
RENDER_CPU_SECONDS = 25  # a shadow over a group of 100 shapes takes about 10
PLAIN_CPU_SECONDS = 20  # the drawing without its filters, mostly about 1 s
WALL_PER_CPU_SECOND = 4  # also when the machine is busy
RENDER_MEMORY_BYTES = 1024 * 1024 * 1024  # a plain filter takes about 140 MB
LOGGER = logging.getLogger(__name__)
# Kept free of package imports: the child needs the renderer only.
PROGRAM = """
import resource, sys
import resvg_py

def limit(kind, wanted):
    soft, hard = resource.getrlimit(kind)
    if soft != resource.RLIM_INFINITY:
        wanted = min(wanted, soft)
    resource.setrlimit(kind, (wanted, hard))

limit(resource.RLIMIT_CORE, 0)
limit(resource.RLIMIT_CPU, int(sys.argv[1]))
limit(resource.RLIMIT_DATA, int(sys.argv[2]))
text = sys.stdin.buffer.read().decode("utf-8")
sys.stdout.buffer.write(bytes(resvg_py.svg_to_bytes(svg_string=text)))
"""


def render_limited(svg_text: str, cpu_seconds: int) -> bytes | None:
    """Render within a CPU time limit and the memory limit.

    Args:
        svg_text: Sanitised SVG.
        cpu_seconds: CPU time after which the interpreter is killed.

    Returns:
        PNG bytes, or None when a limit was hit or the renderer failed.
    """
    # -P keeps a resvg_py.py of the current folder out of the import path.
    command = [sys.executable, "-P", "-c", PROGRAM,
               str(cpu_seconds), str(RENDER_MEMORY_BYTES)]
    wall_seconds = cpu_seconds * WALL_PER_CPU_SECOND
    try:
        run = subprocess.run(  # noqa: S603 - fixed program, data on stdin
            command,
            input=svg_text.encode("utf-8"),
            capture_output=True,
            timeout=wall_seconds,
            check=False,
        )
    # The wall clock catches a child that waits instead of computing.
    except subprocess.TimeoutExpired:
        LOGGER.warning("SVG renderer stopped after %s s", wall_seconds)
        return None
    # A negative status is the signal of a limit.
    if run.returncode or not run.stdout:
        LOGGER.warning("SVG renderer stopped, status %s", run.returncode)
        return None
    return run.stdout
