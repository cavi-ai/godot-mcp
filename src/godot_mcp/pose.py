"""A clip selected for review and the engine's evidence for each rendered pose."""

import math
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .shapes import basis, count, number, vector

BONES_LISTED = 256
Name = Annotated[str, Field(min_length=1, max_length=512)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class Pose(BaseModel):
    """A clip and the times to render it at."""

    model_config = ConfigDict(extra="forbid", strict=True)
    animation: Annotated[Name, Field(description="Clip name from godot_inspect.")]
    times: Annotated[
        list[Seconds],
        Field(
            min_length=1,
            max_length=9,
            description="Seconds into the clip; each time is rendered from every view.",
        ),
    ]
    player: Annotated[
        Name | None,
        Field(
            description="AnimationPlayer path, needed only when the scene has several."
        ),
    ] = None

    @field_validator("times")
    @classmethod
    def distinct(cls, times):
        if len(set(times)) != len(times):
            raise ValueError("Choose each pose time once")
        return times


def validate_pose(selection, seconds, observed):
    """Refuse a rendered pose that is not the selected clip at ``seconds``."""
    if not isinstance(observed, dict):
        raise ValueError("Missing rendered pose metadata")  # noqa: TRY004
    time, duration, bones = (
        observed.get("time_seconds"),
        observed.get("duration"),
        observed.get("bones"),
    )
    if (
        not isinstance(observed.get("player"), str)
        or selection["player"] not in (None, observed["player"])
        or observed.get("animation") != selection["animation"]
        or not number(time)
        or time < 0
        or not math.isclose(time, seconds, abs_tol=1e-5, rel_tol=0)
        or not number(duration)
        or duration <= 0
        or time > duration + 1e-5
        or not isinstance(bones, list)
        or not count(observed.get("bone_count"))
        or len(bones) != min(observed["bone_count"], BONES_LISTED)
    ):
        raise ValueError("Rendered pose does not match the selection")
    for bone in bones:
        if (
            not isinstance(bone, dict)
            or not isinstance(bone.get("name"), str)
            or not bone["name"]
            or not isinstance(bone.get("skeleton"), str)
            or not bone["skeleton"]
            or not count(bone.get("index"))
            or not vector(bone.get("origin"))
            or not basis(bone.get("basis"))
        ):
            raise ValueError("Invalid rendered skeleton pose")
    if len({(bone["skeleton"], bone["index"]) for bone in bones}) != len(bones):
        raise ValueError("Duplicate rendered skeleton bone")
