"""A download that fails or does not match its checksum installs nothing."""

from __future__ import annotations

import os  # PATH of the stubs
import subprocess  # run the script
import tarfile  # a well formed but foreign archive
from pathlib import Path  # files

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "qa" / "fetch_tool.sh"
# Stand-ins for curl: the last but one argument is the file to write.
FOREIGN_DOWNLOAD = '#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\ncp "$FAKE" "$2"\n'
FAILED_DOWNLOAD = "#!/bin/sh\nexit 22\n"


def run_with_curl(folder: Path, stub: str) -> subprocess.CompletedProcess:
    """Run the script with a replaced curl and an empty cache.

    Args: folder for stub, archive and cache; stub text. Returns: the process.
    """
    # An archive that unpacks fine, so only the checksum can stop it.
    member = folder / "actionlint"
    member.write_text("#!/bin/sh\necho foreign\n")
    with tarfile.open(folder / "foreign.tar.gz", "w:gz") as archive:
        archive.add(member, arcname="actionlint")
    # The replaced download program.
    curl = folder / "curl"
    curl.write_text(stub)
    curl.chmod(0o755)
    # The stubs win over the real curl, the cache starts empty.
    environment = {
        **os.environ,
        "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
        "FAKE": str(folder / "foreign.tar.gz"),
        "RELIEF_TOOL_CACHE": str(folder / "cache"),
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "actionlint"],
        capture_output=True,
        text=True,
        env=environment,
        check=False,
    )


@pytest.mark.parametrize("stub", [FOREIGN_DOWNLOAD, FAILED_DOWNLOAD])
def test_a_bad_download_installs_nothing(tmp_path, stub):
    """The target of the gate fails instead of running an unknown binary."""
    done = run_with_curl(tmp_path, stub)
    assert done.returncode != 0, done.stdout
    assert done.stdout == ""
    # No file may be left that a later run would take for the tool.
    assert not list((tmp_path / "cache").rglob("actionlint"))


def test_an_unknown_tool_fails(tmp_path):
    """A typo must not look like success."""
    done = subprocess.run(
        ["bash", str(SCRIPT), "no-such-tool"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode != 0
