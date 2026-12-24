"""Rules of the deployment files: limits, pinned images and actions."""

from __future__ import annotations

import re  # lines of YAML and container files
from pathlib import Path  # repository files

import pytest

from relief_anything.runtime.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
PARALLEL_UPLOADS = 8  # the server accepts this many unfinished uploads at once
EXAMPLES = sorted(ROOT.glob("docs/examples/*/docker-compose.yml"))
WORKFLOWS = sorted(ROOT.glob(".github/**/*.yml"))
PINNED_IMAGE = re.compile(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}")
PINNED_ACTION = re.compile(r"(\./\S+|\S+@[0-9a-f]{40} # v[\d.]+)")


def test_temporary_files_are_limited():
    """The tmpfs is memory: bounded, but large enough for all parallel uploads."""
    compose = (ROOT / "docker-compose.yml").read_text()
    size = re.search(r"^ +- /tmp:size=\$\{RELIEF_TMP_SIZE:-(\d+)m\}$", compose, re.M)
    assert size, "the tmpfs on /tmp has no size limit"
    # An unfinished upload holds up to the upload limit there.
    assert int(size[1]) >= PARALLEL_UPLOADS * Settings().max_upload_mb


@pytest.mark.parametrize("compose", EXAMPLES, ids=lambda path: path.parent.name)
def test_example_images_are_pinned_and_hardened(compose):
    """The proxy in front of the app is as fixed and as closed as the app."""
    text = compose.read_text()
    images = re.findall(r"^ +image: (.+)$", text, re.M)
    assert images and all(PINNED_IMAGE.fullmatch(image) for image in images), images
    # The same protection as the app itself has.
    for line in ("read_only: true", "- ALL", "- no-new-privileges:true"):
        assert line in text, line


@pytest.mark.parametrize("compose", EXAMPLES, ids=lambda path: path.parent.name)
def test_examples_ask_for_a_login_and_name_their_host(compose):
    """Every proxy file asks Authelia; the app knows the same public name."""
    others = [p for p in compose.parent.iterdir() if p.is_file() and p != compose]
    # Exactly one proxy configuration belongs to each example.
    (proxy,) = others
    config = proxy.read_text()
    assert re.search(r"^\s+(forward_auth|auth_request) ", config, re.M), proxy.name
    # Without this name the app answers 421 behind the proxy.
    host = re.search(r"RELIEF_ALLOWED_HOSTS: (\S+)", compose.read_text())
    assert host and host[1] in config


@pytest.mark.parametrize("name", ["Dockerfile", "tools/prusaslicer.Containerfile"])
def test_base_images_are_pinned(name):
    """A rebuild starts from the same base."""
    text = (ROOT / name).read_text()
    images = re.findall(r"^(?:ARG \w+_IMAGE=|FROM (?!\$))(\S+)", text, re.M)
    # Names with a registry path; other FROM lines name a stage of the file.
    images = [image for image in images if "/" in image]
    assert images and all("@sha256:" in image for image in images), images


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_actions_are_pinned_and_keep_no_token(workflow):
    """Every foreign action by commit; no checkout leaves a token behind."""
    text = workflow.read_text()
    for action in re.findall(r"uses: (.+)$", text, re.M):
        assert PINNED_ACTION.fullmatch(action), action
    # One "false" for every checkout.
    checkouts = text.count("uses: actions/checkout@")
    assert text.count("persist-credentials: false") == checkouts
