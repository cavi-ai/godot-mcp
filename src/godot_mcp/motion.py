"""Engine evaluation of one imported clip: sampled transforms and whole-clip checks."""

import itertools
import math
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import engine
from .pose import Name
from .shapes import count, number, transform, vector

REPORT = "motion.json"
REPORT_LIMIT = 4 * 1024 * 1024
FRAME_RATE = 30
MAX_FRAMES = 1801
LISTED = 256
TOTALS = ("nodes", "bones", "blend_shapes")
QA_KEYS = {
    "frame_rate",
    "frames",
    "seconds_per_frame",
    "loop_seam",
    "max_linear_speed",
    "max_angular_speed",
    "root_motion",
    "max_extent_change",
    "extent_frames",
    "blend_shape_seam",
}


class Motion(BaseModel):
    """One clip to sample."""

    model_config = ConfigDict(extra="forbid", strict=True)
    animation: Annotated[Name, Field(description="Clip name as Godot imported it.")]
    normalized_times: Annotated[
        list[Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0, le=1)]],
        Field(
            min_length=2,
            max_length=9,
            description="Increasing sample points, 0 for the clip's start and 1 for its end.",
        ),
    ]
    player: Annotated[
        Name | None,
        Field(
            description="AnimationPlayer path, needed only when the scene has several."
        ),
    ] = None
    bones: Annotated[
        list[Name] | None,
        Field(
            min_length=1,
            max_length=LISTED,
            description="List only these bones in the samples; the checks cover every bone.",
        ),
    ] = None

    @field_validator("normalized_times")
    @classmethod
    def increasing(cls, times):
        if any(a >= b for a, b in itertools.pairwise(times)):
            raise ValueError("Choose strictly increasing times")
        return times


def blend_shape(value):
    return (
        isinstance(value, dict)
        and set(value) == {"name", "weight"}
        and isinstance(value["name"], str)
        and value["name"] != ""
        and number(value["weight"])
    )


def skinned_bounds(value):
    return value is None or (
        isinstance(value, dict)
        and set(value) == {"position", "size"}
        and vector(value["position"])
        and vector(value["size"])
    )


def mesh_record(value, paths):
    if not (
        isinstance(value, dict)
        and set(value) == {"node", "blend_shapes", "skinned_bounds"}
        and isinstance(value["node"], str)
        and value["node"] in paths
        and isinstance(value["blend_shapes"], list)
        and all(blend_shape(shape) for shape in value["blend_shapes"])
        and skinned_bounds(value["skinned_bounds"])
    ):
        return False
    names = [shape["name"] for shape in value["blend_shapes"]]
    return len(set(names)) == len(names)


def validate_meshes(samples, paths):
    listed = []
    for sample in samples:
        meshes = sample.get("meshes") if isinstance(sample, dict) else None
        if not isinstance(meshes, list) or any(
            not mesh_record(mesh, paths) for mesh in meshes
        ):
            raise ValueError("Motion sample meshes are invalid")
        listed.append(
            [(mesh["node"], mesh["skinned_bounds"] is not None) for mesh in meshes]
        )
    if any(meshes != listed[0] for meshes in listed):
        raise ValueError("Motion sample meshes are invalid")
    if sum(len(mesh["blend_shapes"]) for mesh in samples[0]["meshes"]) > LISTED:
        raise ValueError("Motion sample meshes are invalid")


def validate_inventory(report, bones):
    """Refuse listed nodes and bones that differ from the totals or repeat."""
    totals, truncated = report.get("totals"), report.get("truncated")
    if (
        not isinstance(totals, dict)
        or set(totals) != set(TOTALS)
        or not all(map(count, totals.values()))
        or not isinstance(truncated, dict)
        or set(truncated) != set(TOTALS)
        or any(type(value) is not bool for value in truncated.values())
        or not isinstance(report.get("nodes"), list)
        or len(report["nodes"]) != min(totals["nodes"], LISTED)
        or truncated["nodes"] is not (totals["nodes"] > LISTED)
        or not isinstance(report.get("bones"), list)
        or len(report["bones"]) > min(totals["bones"], LISTED)
        or (
            bones is None
            and (
                len(report["bones"]) != min(totals["bones"], LISTED)
                or truncated["bones"] is not (totals["bones"] > LISTED)
            )
        )
        or truncated["blend_shapes"] is not (totals["blend_shapes"] > LISTED)
    ):
        raise ValueError("Motion report totals or limits differ")
    if (
        any(
            not isinstance(n, dict)
            or not isinstance(n.get("path"), str)
            or not n["path"]
            or not isinstance(n.get("type"), str)
            for n in report["nodes"]
        )
        or len({n["path"] for n in report["nodes"]}) != len(report["nodes"])
        or any(
            not isinstance(b, dict)
            or not isinstance(b.get("skeleton"), str)
            or not isinstance(b.get("name"), str)
            or not b["name"]
            or not count(b.get("index"))
            or type(b.get("parent")) is not int
            or not -1 <= b["parent"] < totals["bones"]
            or b["parent"] == b["index"]
            or (bones is not None and b["name"] not in bones)
            for b in report["bones"]
        )
        or len({(b["skeleton"], b["index"]) for b in report["bones"]})
        != len(report["bones"])
    ):
        raise ValueError("Motion inventory is invalid")


def validate_report(report, request):
    """The motion.gd report, refused when its request, shape or ranges differ."""
    if not isinstance(report, dict) or report.get("status") != "ok":
        raise ValueError("Invalid Godot motion report")
    duration, times = report.get("duration"), request["normalized_times"]
    if (
        not isinstance(report.get("player"), str)
        or request["player"] not in (None, report["player"])
        or report.get("animation") != request["animation"]
        or not number(duration)
        or duration <= 0
        or not isinstance(report.get("samples"), list)
        or len(report["samples"]) != len(times)
        or not isinstance(report.get("godot_version"), dict)
        or report.get("units") != "metres"
        or report.get("bone_space") != "skeleton relative and Godot world"
        or type(report.get("loop_mode")) is not int
    ):
        raise ValueError("Motion report does not match the request")
    validate_inventory(report, request["bones"])
    nodes, bones = report["nodes"], report["bones"]
    for sample, t in zip(report["samples"], times, strict=True):
        if (
            not isinstance(sample, dict)
            or not number(sample.get("normalized_time"))
            or sample["normalized_time"] != t
            or not number(sample.get("seconds"))
            or not math.isclose(
                sample["seconds"], t * duration, rel_tol=1e-6, abs_tol=1e-6
            )
            or not isinstance(sample.get("nodes"), list)
            or len(sample["nodes"]) != len(nodes)
            or not isinstance(sample.get("bones"), list)
            or len(sample["bones"]) != len(bones)
            or any(
                not isinstance(n, dict)
                or not transform(n.get("local_transform"))
                or not transform(n.get("world_transform"))
                for n in sample["nodes"]
            )
            or any(
                not isinstance(b, dict)
                or not transform(b.get("skeleton_transform"))
                or not transform(b.get("world_transform"))
                for b in sample["bones"]
            )
        ):
            raise ValueError("Motion sample is incomplete or has the wrong time")
    validate_meshes(report["samples"], {node["path"] for node in nodes})
    validate_qa(report.get("qa"), duration, report)
    return report


def validate_qa(qa, duration, report):
    """Refuse whole-clip metrics with a value out of range or an unknown target."""
    paths = {node["path"] for node in report["nodes"]}
    names = {(bone["skeleton"], bone["name"]) for bone in report["bones"]}
    all_nodes = not report["truncated"]["nodes"]
    all_bones = len(report["bones"]) == report["totals"]["bones"]

    def target(value, allow_none=False):
        path, bone = value.get("path"), value.get("bone")
        if path is None and bone is None:
            return allow_none
        if not isinstance(path, str) or not isinstance(bone, (str, type(None))):
            return False
        if bone is None:
            return path in paths or not all_nodes
        return (path, bone) in names or not all_bones

    def speed(value):
        return (
            isinstance(value, dict)
            and set(value) == {"value", "path", "bone"}
            and number(value["value"])
            and value["value"] >= 0
            and target(value, value["value"] == 0)
            and (value["value"] == 0) is (value["path"] is None)
        )

    if (
        not isinstance(qa, dict)
        or set(qa) != QA_KEYS
        or qa["frame_rate"] != FRAME_RATE
        or type(qa["frames"]) is not int
        or not 2 <= qa["frames"] <= MAX_FRAMES
        or not number(qa["seconds_per_frame"])
        or not math.isclose(
            qa["seconds_per_frame"], duration / (qa["frames"] - 1), rel_tol=1e-6
        )
        or not isinstance(qa["loop_seam"], dict)
        or set(qa["loop_seam"]) != {"position", "rotation"}
        or any(not number(v) or v < 0 for v in qa["loop_seam"].values())
        or not speed(qa["max_linear_speed"])
        or not speed(qa["max_angular_speed"])
        or not isinstance(qa["root_motion"], list)
        or any(
            not isinstance(m, dict)
            or set(m) != {"path", "bone", "displacement"}
            or not target(m)
            or not vector(m["displacement"])
            for m in qa["root_motion"]
        )
        or not number(qa["max_extent_change"])
        or qa["max_extent_change"] < 0
        or not count(qa["extent_frames"])
        or qa["extent_frames"] > qa["frames"]
        or (qa["extent_frames"] == 0 and qa["max_extent_change"] != 0)
        or not number(qa["blend_shape_seam"])
        or qa["blend_shape_seam"] < 0
        or (report["totals"]["blend_shapes"] == 0 and qa["blend_shape_seam"] != 0)
    ):
        raise ValueError("Motion QA metrics are invalid")


def step(request):
    """The engine step that samples the requested clip."""
    return engine.Step(
        ("motion.gd", "pose.gd"),
        REPORT,
        REPORT_LIMIT,
        lambda report: validate_report(report, request),
        settings=request,
    )


def summarize(report):
    """The clip and its whole-clip checks, without the sampled transforms."""
    return {
        **{
            key: report[key]
            for key in (
                "animation",
                "player",
                "duration",
                "loop_mode",
                "totals",
                "truncated",
                "qa",
            )
        },
        "sampled_seconds": [sample["seconds"] for sample in report["samples"]],
    }
