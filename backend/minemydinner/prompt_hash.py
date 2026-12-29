"""The one hash of a prompt file, for run records and the frozen-prompt tests."""

import hashlib
from pathlib import Path


def prompt_sha256(path: Path) -> str:
    """The SHA-256 of the file's bytes with CRLF read as LF, so the hash does not depend on
    how a checkout writes line ends."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def is_prompt_file(path: Path) -> bool:
    """A Markdown file in a `prompts` folder."""
    resolved = path.resolve()
    return resolved.suffix == ".md" and resolved.parent.name == "prompts"
