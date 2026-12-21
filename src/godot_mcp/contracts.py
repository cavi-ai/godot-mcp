"""Declared results of the Godot tools."""

import json
from typing import Any, Literal

from cavi_mcp_core.contracts import Result
from mcp.types import CallToolResult, TextContent


class ToolStatus(Result):
    """One tool's file and version, or how to get it."""

    found: bool
    path: str | None = None
    version: str | None = None
    fix: str | None = None


class OutputStatus(Result):
    """An output directory: complete, incomplete, failed, or pending while Godot may run."""

    kind: Literal["godot-inspection", "godot-review"]
    directory: str
    state: Literal["complete", "incomplete", "failed", "pending"]
    error: str | None = None
    latest_attempt: str | None = None
    result: dict[str, Any] | None = None


class Status(Result):
    """The tools this server runs, or the state of one output directory."""

    tools: dict[str, ToolStatus] | None = None
    output: OutputStatus | None = None


class Inspection(Result):
    """What Godot imported, with the complete reports saved as files."""

    kind: Literal["godot-inspection"]
    source: str
    source_sha256: str
    directory: str
    detail: Literal["summary", "full"]
    scene: dict[str, Any]
    motion: dict[str, Any] | None = None
    budget: dict[str, Any] | None = None
    changes: dict[str, Any] | None = None
    omitted: dict[str, int] | None = None
    reports: dict[str, str]
    receipt: str


class Image(Result):
    """One rendered view and its camera and pose metadata."""

    view: str
    time_seconds: float | None
    image: str
    metadata: str


class Review(Result):
    """A captured review with its images saved as files."""

    kind: Literal["godot-review"]
    source: str
    source_sha256: str
    directory: str
    views: list[str]
    pose: dict[str, Any] | None
    framing: dict[str, Any] | None
    lighting: str
    images: list[Image]
    scene: dict[str, Any]
    bundle: str
    receipt: str


def reply(model, value, images=()):
    """``value`` as a ``model`` result, with its text on one line and ``images`` after it."""
    structured = model.model_validate(value).model_dump(mode="json")
    text = json.dumps(structured, ensure_ascii=False, separators=(",", ":"))
    return CallToolResult(
        content=[TextContent(type="text", text=text), *images],
        structured_content=structured,
    )
