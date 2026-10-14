"""Helpers for portable Markdown links and table content."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote


def relative_markdown_link(
    label: str, target: str | Path, document: str | Path
) -> str:
    """Render a Markdown link whose destination is relative to its document.

    :param label: Human-readable text displayed for the link.
    :param target: File or directory the link should open.
    :param document: Markdown document that will contain the link.
    :return: A portable Markdown link with a URL-encoded relative destination.
    """
    target_path = Path(target)
    document_path = Path(document)
    relative_target = Path(
        os.path.relpath(target_path, start=document_path.parent)
    )
    destination = quote(
        relative_target.as_posix(),
        safe="/:@-._~!$&'()*+,;=%",
    )
    if target_path.is_dir() and not destination.endswith("/"):
        destination += "/"
    escaped_label = (
        label.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("|", "\\|")
    )
    return f"[{escaped_label}]({destination})"
