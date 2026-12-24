"""The page's own scripts and stylesheets, joined in the order index.html loads them: the classic
scripts share one scope, so a test asks "does the page do X", not which file does it."""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "dashboard" / "web"


def scripts() -> list[str]:
    """The classic scripts of index.html, in load order (editor.js and viewer3d.js are modules)."""
    return re.findall(r'<script src="([\w-]+\.js)" defer>', (WEB / "index.html").read_text())


def styles() -> list[str]:
    return re.findall(
        r'<link rel="stylesheet" href="([\w/-]+\.css)">', (WEB / "index.html").read_text()
    )


def page_js() -> str:
    """Every classic script but media.js, whose names live in a scope of their own."""
    return "\n".join((WEB / n).read_text() for n in scripts() if n != "media.js")


def page_css() -> str:
    return "\n".join((WEB / n).read_text() for n in styles())
