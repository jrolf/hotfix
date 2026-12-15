"""Offline SEO checks for the hotfixcoder.com static site.

The deploy script runs this before upload. It checks the four public pages, the
crawl files, the 404 page, and the brand assets against the canonical origin.
"""

import json
import re
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path


CANONICAL_ORIGIN = "https://hotfixcoder.com"
SITEMAP_LINE = "Sitemap: " + CANONICAL_ORIGIN + "/sitemap.xml"
PAGES = [
    (
        "index.html",
        CANONICAL_ORIGIN + "/",
        "Hotfix Coder, frontier harness for local and sovereign engineering",
        "Hotfix Coder is a pure-Python coding agent for local and small models. Install the terminal, the browser IDE, or the embeddable harness.",
    ),
    (
        "benchmarks.html",
        CANONICAL_ORIGIN + "/benchmarks.html",
        "Benchmarks and CSV, Hotfix Coder",
        "Compare Hotfix with other coding harnesses on the SAGE-50-V1 matrix. Filter by model, sort by speed or cost, and download the CSV.",
    ),
    (
        "architecture.html",
        CANONICAL_ORIGIN + "/architecture.html",
        "Architecture and footprint, Hotfix Coder",
        "Hotfix Harness is a pure-Python kernel with a small install, a fast import, and a container footprint meant for real repos.",
    ),
    (
        "docs.html",
        CANONICAL_ORIGIN + "/docs.html",
        "CLI and models, Hotfix Coder",
        "Commands for the Hotfix terminal, Hotfix Studio, local or cloud model setup, health checks, and uninstall.",
    ),
]
ASSETS = (
    "favicon.svg",
    "favicon.ico",
    "apple-touch-icon.png",
    "site.webmanifest",
    "og-image.png",
)


def site_dir():
    """Return the `site/` directory next to this script's parent."""
    return Path(__file__).resolve().parent.parent / "site"


def read_text(path):
    """Read one site file as UTF-8."""
    return path.read_text(encoding="utf-8")


def require(text, pattern, label, name, errors):
    """Record `label` when `pattern` is missing from `text`."""
    if not re.search(pattern, text):
        errors.append("%s: missing %s" % (name, label))


def check_pages(root, errors):
    """Each public page must carry the standard head and stay on the apex."""
    for name, url, title, description in PAGES:
        path = root / name
        if not path.is_file():
            errors.append("missing page: %s" % name)
            continue
        text = read_text(path)
        require(text, r'<meta\s+name="description"\s+content="%s"' % re.escape(description), "description", name, errors)
        require(text, r'<link\s+rel="canonical"\s+href="%s"' % re.escape(url), "canonical", name, errors)
        require(text, r'<meta\s+property="og:title"\s+content="%s"' % re.escape(title), "og:title", name, errors)
        require(text, r'<meta\s+property="og:description"\s+content="%s"' % re.escape(description), "og:description", name, errors)
        require(text, r'<meta\s+property="og:url"\s+content="%s"' % re.escape(url), "og:url", name, errors)
        require(text, r'<meta\s+property="og:image"\s+content="%s"' % re.escape(CANONICAL_ORIGIN + "/og-image.png"), "og:image", name, errors)
        require(text, r'<meta\s+name="twitter:card"\s+content="summary_large_image"', "twitter:card", name, errors)
        if "www.hotfixcoder.com" in text:
            errors.append("%s: alternate hostname in metadata" % name)
        blocks = re.findall(r'<script\s+type="application/ld\+json">\s*(.*?)\s*</script>', text, re.S)
        for index, block in enumerate(blocks):
            try:
                json.loads(block)
            except ValueError as error:
                errors.append("%s: invalid JSON-LD block %s (%s)" % (name, index, error))
        if name == "index.html" and '"SoftwareApplication"' not in text:
            errors.append("index.html: missing SoftwareApplication JSON-LD")
        if name == "benchmarks.html" and '"Dataset"' not in text:
            errors.append("benchmarks.html: missing Dataset JSON-LD")


def check_sitemap(root, errors):
    """Sitemap locations must be exactly the four public pages."""
    path = root / "sitemap.xml"
    tree = ElementTree.parse(path)
    namespace = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [node.text.strip() for node in tree.findall("sm:url/sm:loc", namespace)]
    expected = [url for _name, url, _title, _description in PAGES]
    if locs != expected:
        errors.append("sitemap locations are %s" % locs)
    for url in locs:
        if not url.startswith(CANONICAL_ORIGIN):
            errors.append("sitemap loc outside canonical host: %s" % url)


def check_robots(root, errors):
    """robots.txt must point at the apex sitemap."""
    text = read_text(root / "robots.txt")
    if SITEMAP_LINE not in text:
        errors.append("robots.txt missing canonical sitemap line")


def check_not_found(root, errors):
    """The 404 page must stay out of the index and out of the sitemap."""
    text = read_text(root / "404.html")
    if 'name="robots" content="noindex"' not in text:
        errors.append("404.html: missing noindex")
    sitemap = read_text(root / "sitemap.xml")
    if "404.html" in sitemap:
        errors.append("sitemap includes 404.html")


def check_assets(root, errors):
    """Brand files referenced by the head must exist, and the card must be 1200 by 630."""
    for name in ASSETS:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            errors.append("missing asset: %s" % name)
    image = root / "og-image.png"
    if image.is_file():
        header = image.read_bytes()[:24]
        if header[:8] != b"\x89PNG\r\n\x1a\n":
            errors.append("og-image.png is not a PNG")
        else:
            width = int.from_bytes(header[16:20], "big")
            height = int.from_bytes(header[20:24], "big")
            if (width, height) != (1200, 630):
                errors.append("og-image.png is %sx%s" % (width, height))


def validate(root=None):
    """Run every check and return a list of human-readable errors."""
    root = Path(root) if root else site_dir()
    errors = []
    check_pages(root, errors)
    check_sitemap(root, errors)
    check_robots(root, errors)
    check_not_found(root, errors)
    check_assets(root, errors)
    return errors


def main(argv=None):
    """Print every failure and return 1 when the site is not ready to deploy."""
    errors = validate()
    if errors:
        print("SEO validation failed:")
        for item in errors:
            print(" -", item)
        return 1
    print("SEO validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
