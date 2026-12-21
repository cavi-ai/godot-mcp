"""Workspace paths and the identity of the code that writes an output."""

from importlib.metadata import version
from pathlib import Path

from cavi_mcp_core import files, workspace
from cavi_mcp_core.contracts import OperationRejected


def relative(value):
    path = Path(value)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ValueError("Path must be relative to the workspace")
    return value


def inside(root, value):
    return files.inside(root, relative(value))


def source_glb(root, source):
    return workspace.input_file(root, relative(source), {".glb"})


def new(root, directory):
    """A new output directory inside the workspace, validated but not yet created."""
    try:
        return workspace.output_path(root, relative(directory))
    except FileExistsError as exc:
        raise OperationRejected(str(exc), code="OUTPUT_EXISTS") from exc


def provider_identity():
    package = Path(__file__).parent
    return {
        "version": version("cavi-godot-mcp"),
        "source": {p.name: files.digest(p) for p in package.glob("*.py")},
        "runtime": {
            p.name: files.digest(p)
            for p in (package / "runtime").iterdir()
            if p.is_file()
        },
    }
