"""The command line with the fake packages."""
from __future__ import annotations

import argparse  # parser to list the options
import subprocess  # the installed command
import sys  # interpreter of the environment
from pathlib import Path  # images and the README

from relief_anything import build, cli  # units under test
from relief_anything.cli_options import add_build_options
from relief_anything.contracts import BuildResult, ReliefRequest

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


def requested(monkeypatch, image: Path, *options: str) -> ReliefRequest:
    """Run "build" without building. Args: fixture; image; options. Returns: request."""
    seen = []

    def run_build(_image, request, *_rest, **_named):
        """Keep the request. Returns: a build without files."""
        seen.append(request)
        return BuildResult()

    # The command looks the function up when it runs.
    monkeypatch.setattr(build, "run_build", run_build)
    arguments = ["build", str(image), "--out", "unused", *options]
    assert cli.main(arguments, backends=FAKES) == 0
    return seen[0]


def test_every_print_setting_reaches_the_build(logo_path, monkeypatch):
    """Base plate, finest line and layer heights are the ones the user typed."""
    typed = {
        "--base": ("base_mm", 3.5),
        "--min-line": ("min_feature_mm", 0.8),
        "--first-layer": ("first_layer_mm", 0.24),
        "--layer": ("layer_mm", 0.16),
        "--parts-layer": ("parts_layer_mm", 0.28),
        # The two options that existed before take the same way.
        "--texture": ("texture_mm", 0.3),
        "--relief": ("relief_scale", 2.0),
    }
    options = [part for option, (_, value) in typed.items()
               for part in (option, str(value))]  # fmt: skip
    request = requested(monkeypatch, logo_path, *options)
    assert {name: getattr(request, name) for name, _ in typed.values()} == dict(
        typed.values()
    )


def test_without_options_the_build_takes_the_contract_defaults(logo_path, monkeypatch):
    """The command line adds no defaults of its own."""
    assert requested(monkeypatch, logo_path) == ReliefRequest(palette=())


def test_the_readme_names_every_build_option():
    """A new option has to be described where users look first."""
    readme = (Path(__file__).parents[2] / "README.md").read_text(encoding="utf-8")
    # The section ends at the next heading.
    section = readme.split("## Command line")[1].split("\n## ")[0]
    parser = argparse.ArgumentParser()
    add_build_options(parser)
    # All long options of "build", without argparse's own help.
    options = [name for action in parser._actions for name in action.option_strings]
    missing = [
        name
        for name in options
        if name.startswith("--") and name != "--help" and f"`{name}`" not in section
    ]
    assert len(options) > 15 and missing == []


def test_wrong_options_are_refused():
    """Argparse stops with status 2 and a hint."""
    command = [sys.executable, "-m", "relief_anything.cli", "build", "a.png"]
    done = subprocess.run(
        [*command, "--out", "x", "--size", "5"], capture_output=True, text=True
    )
    assert done.returncode == 2 and "20 to 600" in done.stderr
