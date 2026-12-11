"""Regenerate ``Formula/hotfix.rb`` in a Homebrew tap from the published PyPI sdist.

The formula verifies the ``hotfix-coder`` sdist checksum, then installs that unpacked
source with ``uv`` into the Homebrew prefix so ``hotfix`` and ``hfx`` land on ``PATH``
without touching a user-global environment or tripping PEP 668.
"""

import argparse
import json
import urllib.request
from pathlib import Path


FORMULA_TEMPLATE = """class Hotfix < Formula
  desc "Terminal coding agent, Slate and Warm Paper TUI, and Rich REPL"
  homepage "https://hotfixcoder.com"
  url "{url}"
  sha256 "{sha256}"
  license "MIT"

  depends_on "python@3.12"
  depends_on "uv"

  def install
    python = Formula["python@3.12"].opt_bin/"python3.12"
    ENV["UV_TOOL_DIR"] = libexec.to_s
    ENV["UV_TOOL_BIN_DIR"] = bin.to_s
    ENV["UV_PYTHON_INSTALL_DIR"] = (libexec/"python").to_s
    system "uv", "tool", "install", "--python", python, buildpath
    tool_python = libexec/"hotfix-coder/bin/python"
    system "uv", "pip", "install", "--python", tool_python, "tzdata"
  end

  test do
    assert_match "{version}", shell_output("#{{bin}}/hotfix --version")
  end
end
"""


def pypi_sdist(package_name, version):
    """Return ``(url, sha256, filename)`` for the published sdist of ``package_name==version``."""
    endpoint = "https://pypi.org/pypi/%s/%s/json" % (package_name, version)
    with urllib.request.urlopen(endpoint, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    for artifact in payload.get("urls") or []:
        if artifact.get("packagetype") == "sdist" and artifact.get("filename", "").endswith(".tar.gz"):
            digest = (artifact.get("digests") or {}).get("sha256") or ""
            return artifact["url"], digest, artifact["filename"]
    raise RuntimeError("No sdist published for %s==%s" % (package_name, version))


def render_formula(version):
    """Render ``Formula/hotfix.rb`` contents for ``hotfix-coder==version``."""
    url, digest, _filename = pypi_sdist("hotfix-coder", version)
    if not digest:
        raise RuntimeError("PyPI sdist for hotfix-coder %s has no sha256 digest." % version)
    return FORMULA_TEMPLATE.format(url=url, sha256=digest, version=version)


def write_formula(tap_dir, version):
    """Write ``Formula/hotfix.rb`` under ``tap_dir`` and return the formula path."""
    formula_dir = Path(tap_dir) / "Formula"
    formula_dir.mkdir(parents=True, exist_ok=True)
    path = formula_dir / "hotfix.rb"
    path.write_text(render_formula(version), encoding="utf-8")
    return path


def main(argv=None):
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Write Formula/hotfix.rb for a published hotfix-coder version.")
    parser.add_argument("--version", required=True)
    parser.add_argument("--tap-dir", required=True)
    args = parser.parse_args(argv)
    path = write_formula(args.tap_dir, args.version.strip())
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
