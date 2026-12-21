"""MCP tools that show a GLB as Godot imports it."""

from functools import partial
from typing import Annotated, Literal

import anyio
from cavi_mcp_core import files, media
from cavi_mcp_core import workspace as core_workspace
from cavi_mcp_core.contracts import failure
from cavi_mcp_core.server import READ_ONLY, WRITES, Server
from mcp.types import CallToolResult
from pydantic import Field

from . import config, inspection, outputs, review
from .contracts import Inspection, Review, Status, reply
from .inspection import Budget
from .motion import Motion
from .pose import Pose
from .review import Framing, Lighting, View

# The long side of the pictures in a reply; the saved images keep their full size.
PREVIEW = 960
SMALL_PREVIEW = 512

Source = Annotated[
    str, Field(description="GLB file, relative to the workspace, up to 64 MiB.")
]


class GodotServer(Server):
    def failure(self, name, error):
        return failure(name, error, unknown_next_action="godot_status")


mcp = GodotServer("godot-asset-review", package="cavi-godot-mcp")


def workspace():
    return core_workspace.existing_root("CAVI_GAME_ART_WORKSPACE")


async def call(function, *args, **kwargs):
    return await anyio.to_thread.run_sync(partial(function, *args, **kwargs))


def output_status(root, directory):
    owner = outputs.inside(root, directory) / "owner.json"
    kind = files.load_json(owner).get("kind") if owner.is_file() else None
    module = {inspection.KIND: inspection, review.KIND: review}.get(kind)
    if module is None:
        raise ValueError(f"{directory} holds no Godot inspection or review")
    return {"kind": kind, "directory": directory, **module.status(root, directory)}


def inspected(root, source, directory, detail, **request):
    receipt, reports = inspection.inspect(root, source, directory, **request)
    return reply(Inspection, inspection.result(receipt, reports, directory, detail))


def reviewed(root, source, directory, **request):
    value = review.result(review.review(root, source, directory, **request), directory)
    edge = PREVIEW if len(value["images"]) <= 3 else SMALL_PREVIEW
    pictures = [
        media.png_content(outputs.inside(root, image["image"]), edge)
        for image in value["images"]
    ]
    return reply(Review, value, pictures)


@mcp.tool(annotations=READ_ONLY)
async def godot_status(
    directory: Annotated[
        str | None,
        Field(
            description="Output directory of godot_inspect or godot_review to check. Omit to check the installed tools."
        ),
    ] = None,
) -> Status:
    """Check the installed tools, or verify an earlier output against its hashes.

    Use it after an interrupted or unknown outcome: it says whether the output is
    complete, can be resumed, failed, or may still be running.
    """
    if directory is None:
        return Status(tools=await call(config.status))
    return Status(output=await call(output_status, workspace(), directory))


@mcp.tool(annotations=WRITES)
async def godot_inspect(
    source: Source,
    directory: Annotated[
        str, Field(description="New output directory, relative to the workspace.")
    ],
    budget: Annotated[
        Budget | None, Field(description="Limits to check the asset against.")
    ] = None,
    motion: Annotated[
        Motion | None,
        Field(
            description="Also sample this clip and check it for speed, loop and drift."
        ),
    ] = None,
    baseline: Annotated[
        str | None,
        Field(description="Earlier godot_inspect directory to compare with."),
    ] = None,
    detail: Annotated[
        Literal["summary", "full"],
        Field(description="full returns the complete reports; they are always saved."),
    ] = "summary",
) -> Annotated[CallToolResult, Inspection]:
    """Measure a GLB as Godot imports it: meshes, materials, rigs, clips and lost features."""
    return await call(
        inspected,
        workspace(),
        source,
        directory,
        detail,
        budget=budget,
        motion_request=None if motion is None else motion.model_dump(),
        baseline=baseline,
    )


@mcp.tool(annotations=WRITES)
async def godot_review(
    source: Source,
    directory: Annotated[
        str,
        Field(
            description="New output directory, or the one of an interrupted identical request to resume it."
        ),
    ],
    views: Annotated[
        list[View],
        Field(
            min_length=1,
            max_length=3,
            description="Camera angles, one image each; three-quarter by default.",
        ),
    ] = ["three-quarter"],  # noqa: B006 - never mutated
    pose: Annotated[
        Pose | None,
        Field(description="Clip and times to render. Omit for the imported rest pose."),
    ] = None,
    framing: Annotated[
        Framing | None,
        Field(description="Another review's scene.camera_frame, for matched pictures."),
    ] = None,
    lighting: Annotated[
        Lighting,
        Field(
            description="studio by default; clay shows face normals; sun casts a ground shadow."
        ),
    ] = "studio",
) -> Annotated[CallToolResult, Review]:
    """Render a GLB in Godot and return the pictures, up to 9 per call."""
    return await call(
        reviewed,
        workspace(),
        source,
        directory,
        views=views,
        pose=None if pose is None else pose.model_dump(),
        framing=None if framing is None else framing.model_dump(),
        lighting=lighting,
    )


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
