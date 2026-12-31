"""Generate a static documentation site from pdoc and existing project guides."""

import argparse
import html
from pathlib import Path

import pdoc
from pdoc.render_helpers import to_html

ROOT = Path(__file__).resolve().parents[1]
NAVIGATION = (
    '<nav aria-label="Documentation"><a href="index.html">Home</a> | '
    '<a href="usage.html">Usage</a> | <a href="tutorial.html">Tutorial</a> | '
    '<a href="reference/index.html">API reference</a> | '
    '<a href="changelog.html">Changelog</a></nav>'
)


def build(output):
    """Render modules and guides without invoking application entry points."""
    output.mkdir(parents=True, exist_ok=True)
    pdoc.render.configure(template_directory=ROOT / "docs/templates")
    pdoc.pdoc("system_resource_monitor", output_directory=output / "reference")
    pages = {
        "index": ("Documentation", ROOT / "docs/index.md"),
        "usage": ("Usage", ROOT / "README.md"),
        "tutorial": ("Tutorial", ROOT / "docs/tutorial.md"),
        "changelog": ("Changelog", ROOT / "CHANGELOG.md"),
    }
    links = {
        "../README.md": "usage.html",
        "docs/tutorial.md": "tutorial.html",
        "docs/reference/index.html": "reference/index.html",
        "CHANGELOG.md": "changelog.html",
        "LICENSE": "license.html",
    }
    for name, (title, source) in pages.items():
        content = to_html(source.read_text(encoding="utf-8"))
        for original, replacement in links.items():
            content = content.replace(f'href="{original}"', f'href="{replacement}"')
            content = content.replace(f'href="{original}#', f'href="{replacement}#')
        write_page(output / f"{name}.html", title, content)
    write_page(
        output / "license.html",
        "License",
        f"<pre>{html.escape((ROOT / 'LICENSE').read_text())}</pre>",
    )


def write_page(path, title, content):
    """Wrap a rendered guide with shared navigation and readable formatting."""
    path.write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)} — System Resource Monitor</title>"
        "<style>body{font-family:system-ui;max-width:70rem;margin:2rem auto;"
        "padding:0 1rem;line-height:1.6}pre{overflow:auto;background:#f4f4f4;"
        "padding:1rem}table{border-collapse:collapse}td,th{padding:.5rem;"
        "border:1px solid #ccc}nav{margin-bottom:2rem}</style></head>"
        f"<body>{NAVIGATION}<main>{content}</main></body></html>",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "build/docs")
    build(parser.parse_args().output)
