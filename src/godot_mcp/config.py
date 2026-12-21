"""Review tool locations: an environment variable, else the installed application."""

import os
import re
import subprocess
import sys
from pathlib import Path

from cavi_mcp_core import apps

GODOT = "CAVI_GODOT_BIN"
TEMPLATE = "CAVI_GODOT_WEB_TEMPLATE"
CHROMIUM = "CAVI_CHROMIUM_BIN"
NODE = "CAVI_NODE_BIN"
REVIEW_TOOLS = (GODOT, TEMPLATE, CHROMIUM, NODE)
# Each executable's default install and its command names on PATH, in order.
EXECUTABLES = {
    GODOT: (Path("/Applications/Godot.app"), ("godot", "godot4")),
    CHROMIUM: (
        Path("/Applications/Google Chrome.app"),
        ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"),
    ),
    NODE: (Path("/opt/homebrew/bin/node"), ("node", "nodejs")),
}
WEB_TEMPLATE = "web_nothreads_release.zip"
VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?(?:\.([a-z]+\d*))?")


def export_templates():
    """The directory Godot installs export templates into for this user."""
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Godot/export_templates"
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data) / "godot/export_templates"


def editor_version(godot):
    """The editor's version as its template directory spells it, and its status if known."""
    match = VERSION.match(apps.version(godot) or "") if godot else None
    if match is None:
        return None, None
    major, minor, patch, status = match.groups()
    return f"{major}.{minor}" + (f".{patch}" if patch and patch != "0" else ""), status


def web_template(godot):
    """The installed single-threaded Web template for the editor's version, if exactly one."""
    number, status = editor_version(godot)
    if number is None:
        return None
    name = re.compile(re.escape(number) + r"\.([a-z]+\d*)")
    found = [
        path / WEB_TEMPLATE
        for path in export_templates().glob(number + ".*")
        if (installed := name.fullmatch(path.name))
        and status in (None, installed.group(1))
        and (path / WEB_TEMPLATE).is_file()
    ]
    return found[0] if len(found) == 1 else None


def locate(name):
    """The tool's resolved file, or None. A set variable is never replaced by a default."""
    if name == TEMPLATE:
        value = os.environ.get(TEMPLATE)
        path = Path(value).expanduser() if value else web_template(locate(GODOT))
    else:
        default, commands = EXECUTABLES[name]
        found = (
            apps.find_executable(default, command, name, None).path
            for command in commands
        )
        path = next((path for path in found if path is not None), None)
    if path is None or not path.is_file():
        return None
    return path.resolve()


def version(name, path):
    if name == TEMPLATE:
        folder = path.parent.name
        return folder if VERSION.fullmatch(folder) else None
    if name != NODE:
        return apps.version(path)
    try:
        reply = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=10, check=True
        )
    except OSError, subprocess.SubprocessError:
        return None
    return reply.stdout.strip().removeprefix("v") or None


def fix(name):
    """How to make a missing tool available."""
    if name == TEMPLATE:
        number, status = editor_version(locate(GODOT))
        if number is None:
            return "Install Godot, then its export templates, or set " + TEMPLATE
        return (
            f"Install the {number}.{status or 'stable'} export templates from Godot's"
            f" Editor menu, or set {TEMPLATE} to its {WEB_TEMPLATE}"
        )
    product = {
        GODOT: "Godot 4",
        CHROMIUM: "Chrome or Chromium",
        NODE: "Node.js 22 or newer",
    }[name]
    return f"Install {product}, or set {name}"


def status():
    """Each tool's file and version, or how to get it."""
    result = {}
    for name in REVIEW_TOOLS:
        path = locate(name)
        result[name] = (
            {"found": False, "fix": fix(name)}
            if path is None
            else {"found": True, "path": str(path), "version": version(name, path)}
        )
    return result


def tools(names=REVIEW_TOOLS):
    """Each named tool's resolved file; refuses when any is not found."""
    found = {name: locate(name) for name in names}
    missing = [name for name, path in found.items() if path is None]
    if missing:
        raise ValueError("Tools not found. " + ". ".join(map(fix, missing)))
    return found
