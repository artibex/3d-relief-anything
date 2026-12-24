"""The static page: complete translations, no inline code, local files only."""
from __future__ import annotations

import hashlib  # vendored files
import re  # keys and references
from dataclasses import fields  # names of the settings
from pathlib import Path  # static folder

import pytest  # parametrised languages

from relief_anything.runtime.settings import Settings
from relief_anything.web.app import STATIC_DIR
from relief_anything.web.errors import STATUS_BY_CODE

# The codes are read from the Python sources.
from .source_codes import PACKAGE, error_codes, python_files, warning_codes

KEY = re.compile(r"^  (\w+):", re.M)  # entries of a language file
HTML = (STATIC_DIR / "index.html").read_text()
NEVER_SHOWN = {"cancelled"}  # a state of a job, never sent as its error


def keys(language: str) -> list[str]:
    """List the text keys of one language file."""
    return KEY.findall((STATIC_DIR / "js" / "lang" / f"{language}.js").read_text())


def test_both_languages_have_the_same_keys():
    """No text is missing or doubled."""
    german, english = keys("de"), keys("en")
    assert sorted(german) == sorted(english)
    assert len(german) == len(set(german)) > 100


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_code_of_the_packages_has_a_text(language):
    """No user ever reads a bare code of engine, export, photo AI or server."""
    sources = python_files(PACKAGE)
    errors = error_codes(sources) - NEVER_SHOWN
    warnings = warning_codes(sources)
    # The reader of the sources must not silently find nothing.
    assert {"empty_motif", "invalid_bed_size", "server_restarted"} <= errors
    assert {"parts_bridged", "plate_too_small_two", "no_subject_found"} <= warnings
    # A missing text leaves its key in the difference.
    known = set(keys(language))
    assert {f"error_{code}" for code in errors} - known == set()
    assert {f"warning_{code}" for code in warnings} - known == set()
    # A warning text without a code is dead.
    texts = {key for key in known if key.startswith("warning_")}
    assert texts - {f"warning_{code}" for code in warnings} == {"warning_unknown"}


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_used_key_exists(language):
    """Keys of the page and of every error code of the server are translated."""
    known = set(keys(language))
    used = set(re.findall(r'data-i18n(?:-alt|-label)?="(\w+)"', HTML))
    scripts = "".join(p.read_text() for p in (STATIC_DIR / "js").glob("*.js"))
    # Error texts are looked up by code at run time.
    used |= set(re.findall(r'\bt\("(\w+)"', scripts))
    used |= {f"error_{code}" for code in STATUS_BY_CODE}
    assert used - known == set()


def test_page_has_no_inline_code_and_no_foreign_sources():
    """The strict content security policy stays satisfiable."""
    assert not re.search(r"<script(?![^>]*\ssrc=)", HTML)
    assert not re.search(r"\sstyle=|\son\w+=|<style", HTML)
    loaded = re.findall(r'(?:src|href)="([^"]+)"', HTML)
    # Absolute URLs would break under a sub path.
    foreign = [url for url in loaded if url.startswith(("http", "//", "/"))]
    # Only the link to the source code leaves the site.
    assert set(foreign) == {"https://github.com/artibex/3d-relief-anything"}


def test_scripts_use_relative_urls_only():
    """The page works under any sub path."""
    for script in (STATIC_DIR / "js").rglob("*.js"):
        text = script.read_text()
        assert not re.search(r"""(fetch|request)\(\s*[`'"]/""", text), script.name
        # Nothing is loaded from a CDN.
        assert "https://" not in text, script.name


def test_readme_documents_every_setting():
    """A new limit cannot be added without telling the operator."""
    readme = (STATIC_DIR.parents[3] / "README.md").read_text()
    for item in fields(Settings):
        assert f"`RELIEF_{item.name.upper()}`" in readme, item


def test_vendored_library_matches_its_record():
    """three.js is unchanged and carries its licence."""
    folder = Path(STATIC_DIR) / "vendor" / "three"
    record = (folder / "VERSION.txt").read_text()
    for name in ("three.core.min.js", "three.module.min.js"):
        # The record names the hash of the upstream file.
        digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        assert f"{digest}  {name}" in record
    assert "MIT License" in (folder / "LICENSE").read_text()
