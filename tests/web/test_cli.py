"""The command line with the fake packages."""
from __future__ import annotations

import subprocess  # the installed command
import sys  # interpreter of the environment

from relief_anything import cli  # unit under test

from .conftest import FAKES


def test_build_writes_files_and_lists_them(logo_path, tmp_path, capsys):
    """All chosen options end up in the written files."""
    out = tmp_path / "out"
    code = cli.main(
        [
            "build",
            str(logo_path),
            "--out",
            str(out),
            "--printer",
            "custom",
            "--bed",
            "300x310",
            "--size",
            "120,200",
            "--colours",
            "2",
            "--variant",
            "swap",
        ],
        backends=FAKES,
    )
    captured = capsys.readouterr()
    # stderr explains a failure.
    assert code == 0, captured.err
    project = out / "logo_swap_custom.3mf"
    assert str(project) in captured.out
    lines = project.read_text().splitlines()
    # Printer and own bed reached the export.
    assert lines[0] == "swap custom (300.0, 310.0)"
    assert sum(line.startswith("#") for line in lines) == 2
    assert "100% done" in captured.err


def test_failures_end_with_a_code(logo_path, tmp_path, capsys):
    """Expected errors print the code and exit 1."""
    arguments = ["build", str(logo_path), "--out", str(tmp_path / "o")]
    assert cli.main([*arguments, "--printer", "nope"], backends=FAKES) == 1
    assert "unknown_printer" in capsys.readouterr().err
    # A missing file is an error, not a traceback.
    missing = ["build", "none.png", "--out", str(tmp_path / "o")]
    assert cli.main(missing, backends=FAKES) == 1
    assert cli.main(["printers"], backends=FAKES) == 0
    assert "prusa_mk4s" in capsys.readouterr().out


def test_wrong_options_are_refused():
    """Argparse stops with status 2 and a hint."""
    command = [sys.executable, "-m", "relief_anything.cli", "build", "a.png"]
    done = subprocess.run(
        [*command, "--out", "x", "--size", "5"], capture_output=True, text=True
    )
    assert done.returncode == 2 and "20 to 1000" in done.stderr
