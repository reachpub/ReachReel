"""MkDocs hooks for ReachReel's bilingual documentation tree."""
from __future__ import annotations

import re

_BANNER_RE = re.compile(
    r"^(?:\*\*English\*\*\s*\|\s*\[简体中文\]\([^)]+\)|\[English\]\([^)]+\)\s*\|\s*\*\*简体中文\*\*)\s*\n+"
)
_REPOSITORY_LINK_RE = re.compile(r"\[([^\]\n]+)\]\(\.\./\.\./((?:output|scripts|src)/[^)\n]+)\)")


def on_page_markdown(markdown: str, **_kwargs: object) -> str:
    """Adapt repository-relative documentation for the published site."""
    def repository_link(match: re.Match[str]) -> str:
        label, path = match.groups()
        if path.startswith("output/"):
            return f"`{path}`" if label.strip("`") == path else f"{label} (`{path}`)"
        return f"[{label}](https://github.com/reachpub/ReachReel/blob/main/{path})"

    markdown = _BANNER_RE.sub("", markdown, count=1)
    return _REPOSITORY_LINK_RE.sub(repository_link, markdown)
