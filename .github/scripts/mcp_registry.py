"""Keep MCP server packages ready for the official MCP Registry (registry.modelcontextprotocol.io).

    python mcp_registry.py check            # CI: every packages/*/server.json is consistent
    python mcp_registry.py published <dir>  # release: exit 0 if that server version is listed

A package with a server.json is published to the registry by the release workflow right after
its PyPI or npm release, with GitHub OIDC (no secret). The registry only lets this repository
publish names under io.github.<repository owner>/, compared case-sensitively, so names start
with io.github.srikrishnaL/. It also checks that the package page on PyPI or npm carries the
line "mcp-name: <name>" (README for PyPI, package.json "mcpName" for npm).
"""

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    tomllib = None

ROOT = Path(__file__).resolve().parents[2]
NAMESPACE = "io.github.srikrishnaL/"
REGISTRY = "https://registry.modelcontextprotocol.io"


def package_meta(d):
    if (d / "pyproject.toml").is_file():
        data = tomllib.loads((d / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        return "pypi", data["name"], data["version"]
    data = json.loads((d / "package.json").read_text(encoding="utf-8"))
    return "npm", data["name"], data["version"]


def problems(d):
    server = json.loads((d / "server.json").read_text(encoding="utf-8"))
    kind, name, version = package_meta(d)
    rel = d.relative_to(ROOT)
    out = []
    sname = server.get("name", "")
    if not sname.startswith(NAMESPACE):
        out.append(f"{rel}/server.json: name {sname!r} must start with {NAMESPACE!r} "
                   "(the registry compares the GitHub owner case-sensitively)")
    if server.get("version") != version:
        out.append(f"{rel}/server.json: version {server.get('version')!r} != package version {version!r}")
    pkgs = [p for p in server.get("packages", []) if p.get("registryType") == kind]
    if not pkgs:
        out.append(f"{rel}/server.json: no packages entry with registryType {kind!r}")
    for p in pkgs:
        if p.get("identifier") != name:
            out.append(f"{rel}/server.json: identifier {p.get('identifier')!r} != package name {name!r}")
        if p.get("version") != version:
            out.append(f"{rel}/server.json: packages version {p.get('version')!r} != {version!r}")
    if kind == "pypi":
        readme = (d / "README.md").read_text(encoding="utf-8")
        if not re.search(r"mcp-name: " + re.escape(sname) + r"(?=$|[\s<]|-->)", readme, re.M):
            out.append(f"{rel}/README.md: needs the line 'mcp-name: {sname}' (e.g. in an HTML comment)")
    else:
        mcp_name = json.loads((d / "package.json").read_text(encoding="utf-8")).get("mcpName")
        if mcp_name != sname:
            out.append(f"{rel}/package.json: mcpName {mcp_name!r} != {sname!r}")
    return out


def check():
    found = sorted(p.parent for p in (ROOT / "packages").glob("*/server.json"))
    errors = [e for d in found for e in problems(d)]
    for e in errors:
        print(f"::error::{e}")
    if not errors:
        print("server.json OK: " + ", ".join(d.name for d in found))
    return 1 if errors else 0


def published(d):
    d = (ROOT / d).resolve()
    server = json.loads((d / "server.json").read_text(encoding="utf-8"))
    url = (f"{REGISTRY}/v0/servers/{urllib.parse.quote(server['name'], safe='')}"
           f"/versions/{urllib.parse.quote(server['version'], safe='')}")
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            listed = r.status == 200
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        listed = False
    print(f"{server['name']} {server['version']}: {'already listed' if listed else 'not listed yet'}")
    return 0 if listed else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        sys.exit(check())
    if sys.argv[1:2] == ["published"] and len(sys.argv) == 3:
        sys.exit(published(sys.argv[2]))
    sys.exit(__doc__)
