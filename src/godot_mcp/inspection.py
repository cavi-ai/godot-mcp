"""Source-bound inspection of self-contained GLB files by Godot's importer."""

import json
import math
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import engine, glb, motion, outputs, process
from .shapes import count, number, transform, vector

Limit = Annotated[int, Field(strict=True, ge=0)]

KIND = "godot-inspection"
REPORT = "report.json"
REPORT_LIMIT = 1024 * 1024
# The most characters a summarized result holds; the reports on disk stay complete.
SUMMARY_LIMIT = 16_000
LIMITS = {"nodes": 256, "surfaces": 256, "bones": 256, "clips": 128}
TRIANGLES = 3
QA_COUNTS = (
    "triangles",
    "vertices",
    "degenerate_triangles",
    "uv0_outside_unit_surfaces",
    "materials",
    "textures",
    "texture_rgba8_bytes",
    "max_texture_size",
    "npot_textures",
    "max_bone_influences",
    "zero_weight_vertices",
    "unnormalized_weight_vertices",
    "max_blend_shapes",
    "mirrored_meshes",
    "non_uniform_scale_meshes",
    "animation_keys",
)
TRACK_TYPES = (
    "value",
    "position",
    "rotation",
    "scale",
    "blend_shape",
    "method",
    "bezier",
    "audio",
    "animation",
)
MATERIAL_TYPES = frozenset({"StandardMaterial3D", "ORMMaterial3D"})


def bounds(value):
    return (
        isinstance(value, dict)
        and set(value) == {"position", "size"}
        and vector(value["position"])
        and vector(value["size"])
    )


def rgba(value):
    return (
        isinstance(value, list)
        and len(value) == 4
        and all(number(item) for item in value)
    )


def material(value):
    if value is None:
        return True
    textures = value.get("textures") if isinstance(value, dict) else None
    if not (
        isinstance(value, dict)
        and isinstance(value.get("name"), str)
        and isinstance(value.get("type"), str)
        and isinstance(textures, dict)
        and all(
            isinstance(texture, dict)
            and isinstance(texture.get("name"), str)
            and count(texture.get("width"))
            and count(texture.get("height"))
            for texture in textures.values()
        )
    ):
        return False
    if value["type"] not in MATERIAL_TYPES:
        return True
    return (
        rgba(value.get("albedo"))
        and rgba(value.get("emission"))
        and all(
            number(value.get(key))
            for key in ("metallic", "roughness", "emission_energy", "normal_scale")
        )
        and type(value.get("transparency")) is int
        and 0 <= value["transparency"] <= 4
        and type(value.get("cull")) is int
        and 0 <= value["cull"] <= 2
        and type(value.get("shading")) is int
        and 0 <= value["shading"] <= 2
    )


def clip_tracks(types, tracks):
    return (
        isinstance(types, dict)
        and set(types) == set(TRACK_TYPES)
        and all(count(types[key]) for key in TRACK_TYPES)
        and sum(types.values()) == tracks
    )


def validate_report(report):
    """The inspect.gd report, refused when its shape, counts or references differ."""
    if not isinstance(report, dict) or report.get("status") != "ok":
        raise ValueError("Invalid Godot inspection report")
    totals, truncated = report.get("totals"), report.get("truncated")
    if (
        not isinstance(report.get("godot_version"), dict)
        or report.get("units") != "metres"
        or report.get("bounds_semantics") != "imported rest pose"
        or not isinstance(totals, dict)
        or set(totals) != {*LIMITS, "unsupported_primitives"}
        or not all(count(v) for v in totals.values())
        or totals["unsupported_primitives"] > totals["surfaces"]
        or not isinstance(truncated, dict)
        or set(truncated) != set(LIMITS)
        or any(
            not isinstance(report.get(key), list)
            or len(report[key]) != min(totals[key], limit)
            or truncated[key] is not (totals[key] > limit)
            for key, limit in LIMITS.items()
        )
    ):
        raise ValueError("Inspection report totals or limits differ")
    qa = report.get("qa")
    if (
        not isinstance(qa, dict)
        or set(qa) != {*QA_COUNTS, "bounds"}
        or not all(count(qa[key]) for key in QA_COUNTS)
        or qa["max_bone_influences"] not in (0, 4, 8)
        or qa["degenerate_triangles"] > qa["triangles"]
        or qa["uv0_outside_unit_surfaces"] > totals["surfaces"]
        or qa["npot_textures"] > qa["textures"]
        or (qa["max_texture_size"] == 0) is not (qa["textures"] == 0)
        or not (qa["bounds"] is None or bounds(qa["bounds"]))
    ):
        raise ValueError("Inspection QA metrics are invalid")
    nodes = report["nodes"]
    if any(
        not isinstance(n, dict)
        or not isinstance(n.get("path"), str)
        or not n["path"].startswith("/")
        or not isinstance(n.get("parent"), str)
        or not isinstance(n.get("type"), str)
        or not n["type"]
        or any(
            key in n and not transform(n[key])
            for key in ("local_transform", "world_transform")
        )
        or any(
            key in n and not bounds(n[key])
            for key in ("mesh_rest_local_bounds", "mesh_rest_world_bounds")
        )
        for n in nodes
    ) or len({n["path"] for n in nodes}) != len(nodes):
        raise ValueError("Inspection node inventory is invalid")
    paths = None if truncated["nodes"] else {n["path"] for n in nodes}

    def known(path):
        return isinstance(path, str) and (paths is None or path in paths)

    surfaces = report["surfaces"]
    if any(
        not isinstance(s, dict)
        or not known(s.get("node"))
        or not count(s.get("surface"))
        or not count(s.get("primitive"))
        or not count(s.get("vertices"))
        or "triangles" not in s
        or "degenerate_triangles" not in s
        or not (
            count(s["triangles"])
            and count(s["degenerate_triangles"])
            and s["degenerate_triangles"] <= s["triangles"]
            if s["primitive"] == TRIANGLES
            else s["triangles"] is None and s["degenerate_triangles"] is None
        )
        or type(s.get("uv0")) is not bool
        or type(s.get("uv1")) is not bool
        or s.get("uv0_outside_unit") not in (False, s["uv0"])
        or type(s["uv0_outside_unit"]) is not bool
        or not material(s.get("material"))
        for s in surfaces
    ) or len({(s["node"], s["surface"]) for s in surfaces}) != len(surfaces):
        raise ValueError("Inspection surface inventory is invalid")
    if not truncated["surfaces"] and [
        qa["triangles"],
        qa["vertices"],
        qa["degenerate_triangles"],
        qa["uv0_outside_unit_surfaces"],
    ] != [
        sum(s["triangles"] or 0 for s in surfaces),
        sum(s["vertices"] for s in surfaces),
        sum(s["degenerate_triangles"] or 0 for s in surfaces),
        sum(s["uv0_outside_unit"] for s in surfaces),
    ]:
        raise ValueError("Inspection QA totals differ from its surfaces")
    bones = report["bones"]
    if any(
        not isinstance(b, dict)
        or not known(b.get("skeleton"))
        or not count(b.get("index"))
        or not isinstance(b.get("name"), str)
        or not b["name"]
        or type(b.get("parent")) is not int
        or b["parent"] < -1
        or b["parent"] == b["index"]
        or not transform(b.get("rest_transform"))
        for b in bones
    ) or len({(b["skeleton"], b["index"]) for b in bones}) != len(bones):
        raise ValueError("Inspection bone inventory is invalid")
    clips = report["clips"]
    if any(
        not isinstance(c, dict)
        or not known(c.get("player"))
        or not isinstance(c.get("name"), str)
        or not c["name"]
        or not number(c.get("duration"))
        or c["duration"] < 0
        or not count(c.get("tracks"))
        or not count(c.get("keys"))
        or type(c.get("loop_mode")) is not int
        or not 0 <= c["loop_mode"] <= 2
        or not clip_tracks(c.get("track_types"), c.get("tracks"))
        for c in clips
    ) or len({(c["player"], c["name"]) for c in clips}) != len(clips):
        raise ValueError("Inspection clip inventory is invalid")
    if not truncated["clips"] and qa["animation_keys"] != sum(c["keys"] for c in clips):
        raise ValueError("Inspection QA totals differ from its clips")
    return report


# Khronos 3D Commerce Publishing Guidelines 1.0 targets: the most triangles, draw calls
# and texture side for a mobile or desktop item, one item among several, and a banner ad.
PROFILES = {
    name: {"triangles": triangles, "draw_calls": draws, "max_texture_size": side}
    for name, triangles, draws, side in (
        ("mobile", 150_000, 500, 2048),
        ("desktop", 250_000, 800, 2048),
        ("scene-item", 40_000, 50, 1024),
        ("banner", 30_000, 100, 512),
    )
}


class Budget(BaseModel):
    """Upper limits on inspection metrics; a limit left out is not checked."""

    model_config = ConfigDict(extra="forbid", strict=True)
    profile: Literal["mobile", "desktop", "scene-item", "banner"] | None = Field(
        None,
        description="Khronos limits for triangles, draw calls and texture side; limits given here replace them.",
    )
    triangles: Limit | None = Field(
        None, description="Triangles over all drawn meshes."
    )
    vertices: Limit | None = Field(None, description="Vertices over all drawn meshes.")
    draw_calls: Limit | None = Field(None, description="Mesh surfaces drawn.")
    materials: Limit | None = Field(None, description="Unique materials.")
    textures: Limit | None = Field(None, description="Unique textures.")
    texture_rgba8_bytes: Limit | None = Field(
        None, description="Texture memory as uncompressed RGBA8 with mipmaps."
    )
    max_texture_size: Limit | None = Field(
        None, description="Longest texture side in pixels."
    )
    npot_textures: Limit | None = Field(
        None, description="Textures with a side that is not a power of two."
    )
    degenerate_triangles: Limit | None = Field(
        None, description="Triangles without area."
    )
    uv0_outside_unit_surfaces: Limit | None = Field(
        None, description="Surfaces with UV0 outside 0 to 1."
    )
    bones: Limit | None = Field(None, description="Skeleton bones.")
    max_bone_influences: Limit | None = Field(
        None, description="Bone weights per vertex, 4 or 8."
    )
    zero_weight_vertices: Limit | None = Field(
        None, description="Skinned vertices without any weight."
    )
    unnormalized_weight_vertices: Limit | None = Field(
        None, description="Skinned vertices whose weights do not sum to 1."
    )
    max_blend_shapes: Limit | None = Field(
        None, description="Blend shapes on one mesh."
    )
    mirrored_meshes: Limit | None = Field(
        None, description="Meshes with a negative scale."
    )
    non_uniform_scale_meshes: Limit | None = Field(
        None, description="Meshes scaled differently per axis."
    )
    animation_keys: Limit | None = Field(
        None, description="Keys over all clips after import."
    )
    base_offset: (
        Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] | None
    ) = Field(
        None,
        description="Metres from the origin to the bottom centre of the bounds.",
    )

    def limits(self):
        chosen = self.model_dump(exclude_none=True, exclude={"profile"})
        return {**PROFILES.get(self.profile, {}), **chosen}


def base_offset(report):
    box = report["qa"]["bounds"]
    if box is None:
        return None
    (x, y, z), (width, _, depth) = box["position"], box["size"]
    return math.hypot(x + width / 2, y, z + depth / 2)


def evaluate(limits, report):
    """Each limit in ``limits`` with the report's value and whether it is within it.

    A scene without meshes has no base offset, so that limit is not met.
    """
    values = {**metrics(report), "base_offset": base_offset(report)}
    checks = [
        {
            "rule": rule,
            "limit": limit,
            "value": values[rule],
            "within": values[rule] is not None and values[rule] <= limit,
        }
        for rule, limit in limits.items()
    ]
    return {
        "limits": limits,
        "checks": checks,
        "within": all(check["within"] for check in checks),
    }


def metrics(report):
    return {
        **{key: report["qa"][key] for key in QA_COUNTS},
        "draw_calls": report["totals"]["surfaces"],
        "bones": report["totals"]["bones"],
    }


def meshes(report):
    """The listed surfaces grouped by their node."""
    found = {}
    for surface in report["surfaces"]:
        mesh = found.setdefault(
            surface["node"],
            {"node": surface["node"], "surfaces": 0, "triangles": 0, "materials": []},
        )
        mesh["surfaces"] += 1
        mesh["triangles"] += surface["triangles"] or 0
        name = surface["material"]["name"] if surface["material"] else ""
        if name and name not in mesh["materials"]:
            mesh["materials"].append(name)
    return list(found.values())


def materials(report):
    """The materials of the listed surfaces by name."""
    found = {}
    for surface in report["surfaces"]:
        if surface["material"] is not None:
            found.setdefault(
                surface["material"]["name"] or "(unnamed)", surface["material"]
            )
    return found


def differences(before, after):
    """The names only in one of two mappings, and the fields that differ in the rest."""
    changed = [
        {
            "name": name,
            "fields": {
                key: [before[name].get(key), after[name].get(key)]
                for key in sorted({*before[name], *after[name]})
                if before[name].get(key) != after[name].get(key)
            },
        }
        for name in sorted(before.keys() & after.keys())
        if before[name] != after[name]
    ]
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": changed,
    }


def compare(before, after):
    """What changed between two scene reports."""
    old, new = metrics(before), metrics(after)

    bounds = [report["qa"]["bounds"] for report in (before, after)]
    bounds_changes = {}
    for field in ("size", "position"):
        previous, current = [box[field] if box is not None else None for box in bounds]
        bounds_changes[f"bounds_{field}"] = (
            None if previous == current else [previous, current]
        )

    def clips(report):
        return {
            clip["name"]: {
                key: clip[key] for key in ("duration", "tracks", "keys", "loop_mode")
            }
            for clip in report["clips"]
        }

    def by_node(report):
        return {mesh["node"]: mesh for mesh in meshes(report)}

    changes = {
        "metrics": {key: [old[key], new[key]] for key in old if old[key] != new[key]},
        **bounds_changes,
        "meshes": differences(by_node(before), by_node(after)),
        "materials": differences(materials(before), materials(after)),
        "clips": differences(clips(before), clips(after)),
        "partial": any(before["truncated"].values())
        or any(after["truncated"].values()),
    }
    changes["identical"] = (
        not changes["metrics"]
        and not any(bounds_changes.values())
        and not any(
            names
            for key in ("meshes", "materials", "clips")
            for names in changes[key].values()
        )
    )
    return changes


def inspect(root, source, directory, budget=None, motion_request=None, baseline=None):
    """Inspect ``source`` and optionally sample a clip; returns the receipt and reports."""
    src = outputs.source_glb(root, source)
    dest = outputs.new(root, directory)
    document = glb.read(src)
    if budget is not None:
        budget = Budget.model_validate(budget)
    earlier = None
    if baseline is not None:
        earlier = engine.verify(root, baseline, kind=KIND, source_unchanged=False)

    def validate(report):
        checked = validate_report(report)
        checked["dropped_material_extensions"] = glb.dropped_material_extensions(
            document
        )
        return checked

    steps = [engine.Step(("inspect.gd",), REPORT, REPORT_LIMIT, validate)]
    request = {}
    if motion_request is not None:
        chosen = motion.Motion.model_validate(motion_request).model_dump()
        glb.select_clip(document, chosen["animation"])
        request["motion"] = chosen
        steps.append(motion.step(chosen))

    def assess(reports):
        found = {}
        if budget is not None:
            found["budget"] = {
                **({"profile": budget.profile} if budget.profile else {}),
                **evaluate(budget.limits(), reports[REPORT]),
            }
        if earlier is not None:
            receipt, before = earlier
            found["changes"] = {
                "baseline": baseline,
                "baseline_source_sha256": receipt["inputs"]["source_sha256"],
                **compare(before[REPORT], reports[REPORT]),
            }
        return found

    return engine.run(
        src, dest, source, kind=KIND, request=request, steps=steps, assess=assess
    )


def summarize(report):
    """The parts of a scene report a caller usually acts on."""
    version = report["godot_version"]
    return {
        "godot_version": version.get("string"),
        "totals": report["totals"],
        "truncated": report["truncated"],
        "qa": report["qa"],
        "meshes": meshes(report),
        "materials": sorted(materials(report)),
        "clips": [
            {key: clip[key] for key in ("name", "player", "duration")}
            for clip in report["clips"]
        ],
        "dropped_material_extensions": report["dropped_material_extensions"],
    }


def shorten(result):
    """Drop the end of the longest list until the result fits, counting what was dropped."""
    changes = result.get("changes") or {}
    scene, sampled = result["scene"], result.get("motion")
    lists = {
        f"scene.{key}": (scene, key)
        for key in ("meshes", "materials", "clips", "dropped_material_extensions")
    }
    if sampled:
        lists["motion.root_motion"] = (sampled["qa"], "root_motion")
    for group in ("meshes", "materials", "clips"):
        for key in changes.get(group, {}):
            lists[f"changes.{group}.{key}"] = (changes[group], key)
    omitted = {}

    def size(value):
        return len(json.dumps(value))

    while size(result) > SUMMARY_LIMIT:
        name = max(lists, key=lambda name: size(lists[name][0][lists[name][1]]))
        holder, key = lists[name]
        dropped = len(holder[key]) - len(holder[key]) // 2
        if not dropped:
            break
        holder[key] = holder[key][:-dropped]
        omitted[name] = omitted.get(name, 0) + dropped
    if omitted:
        result["omitted"] = omitted
    return result


def result(receipt, reports, directory, detail="summary"):
    """What a caller receives; the receipt and complete reports stay in ``directory``."""
    base = Path(directory)
    value = {
        "kind": KIND,
        "source": receipt["source"],
        "source_sha256": receipt["inputs"]["source_sha256"],
        "directory": directory,
        "detail": detail,
        "scene": reports[REPORT],
        "reports": {
            (base / name).as_posix(): sha for name, sha in receipt["reports"].items()
        },
        "receipt": (base / "receipt.json").as_posix(),
    }
    if motion.REPORT in reports:
        value["motion"] = reports[motion.REPORT]
    for key in ("budget", "changes"):
        if key in receipt:
            value[key] = receipt[key]
    if detail == "full":
        return value
    value["scene"] = summarize(value["scene"])
    if "motion" in value:
        value["motion"] = motion.summarize(value["motion"])
    return shorten(json.loads(json.dumps(value)))


def status(root, directory):
    """Whether an inspection finished, and its summary or Godot's error."""
    dest = outputs.inside(root, directory)
    if (dest / engine.PENDING).exists():
        return {"state": "pending"}
    if not (dest / "receipt.json").is_file():
        return {
            "state": "failed",
            "error": process.failure(dest, ("inspect", "motion")),
        }
    receipt, reports = engine.verify(root, directory, kind=KIND)
    return {"state": "complete", "result": result(receipt, reports, directory)}
