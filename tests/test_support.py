import json
import os
import struct
import zlib
from pathlib import Path
from unittest.mock import patch

from godot_mcp.config import GODOT, REVIEW_TOOLS

IDENTITY = {"origin": [0, 0, 0], "basis": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}
STILL = {"value": 0, "path": None, "bone": None}


def missing_tools():
    """Tool variables naming no file, so installed tools are not found instead."""
    return dict.fromkeys(REVIEW_TOOLS, "/nonexistent/tool")


def engine(root):
    """An environment naming a stand-in Godot file inside ``root``."""
    path = Path(root) / "engine"
    path.write_bytes(b"engine")
    return patch.dict(os.environ, {GODOT: str(path)})


def fake_godot(reports, change=None):
    """Replace Godot runs with writing ``reports[label]`` as the script's report.

    ``change(project)`` runs after the report is written, as a concurrent edit would.
    """

    def run(command, timeout, evidence, label):
        project = Path(command[3])
        for stream in ("stdout", "stderr"):
            (Path(evidence) / f"{label}.{stream}").write_bytes(b"")
        (project / "report.json").write_text(json.dumps(reports[label]))
        if change is not None:
            change(project)
        return ""

    return patch("godot_mcp.process.run_godot", side_effect=run)


def scene_report():
    """A valid inspect.gd report: one textured triangle and one clip."""
    bounds = {"position": [0, 0, 0], "size": [1, 1, 0]}
    material = {
        "name": "",
        "type": "StandardMaterial3D",
        "textures": {"base_color": {"name": "", "width": 1, "height": 1}},
        "albedo": [1, 1, 1, 1],
        "metallic": 0,
        "roughness": 1,
        "emission": [0, 0, 0, 1],
        "emission_energy": 1,
        "normal_scale": 1,
        "transparency": 0,
        "cull": 0,
        "shading": 0,
    }
    tracks = dict.fromkeys(
        (
            "value",
            "position",
            "rotation",
            "scale",
            "blend_shape",
            "method",
            "bezier",
            "audio",
            "animation",
        ),
        0,
    )
    return {
        "status": "ok",
        "godot_version": {"major": 4, "minor": 7, "string": "4.7.2-stable"},
        "units": "metres",
        "bounds_semantics": "imported rest pose",
        "totals": {
            "nodes": 3,
            "surfaces": 1,
            "bones": 0,
            "clips": 1,
            "unsupported_primitives": 0,
        },
        "qa": {
            "triangles": 1,
            "vertices": 3,
            "degenerate_triangles": 0,
            "uv0_outside_unit_surfaces": 0,
            "materials": 1,
            "textures": 1,
            "texture_rgba8_bytes": 4,
            "max_texture_size": 1,
            "npot_textures": 0,
            "max_bone_influences": 0,
            "zero_weight_vertices": 0,
            "unnormalized_weight_vertices": 0,
            "max_blend_shapes": 0,
            "mirrored_meshes": 0,
            "non_uniform_scale_meshes": 0,
            "animation_keys": 2,
            "bounds": bounds,
        },
        "truncated": dict.fromkeys(("nodes", "surfaces", "bones", "clips"), False),
        "nodes": [
            {
                "path": "/Scene",
                "parent": "",
                "type": "Node3D",
                "local_transform": IDENTITY,
                "world_transform": IDENTITY,
            },
            {
                "path": "/Scene/Mesh",
                "parent": "/Scene",
                "type": "MeshInstance3D",
                "local_transform": IDENTITY,
                "world_transform": IDENTITY,
                "mesh_rest_local_bounds": bounds,
                "mesh_rest_world_bounds": bounds,
            },
            {
                "path": "/Scene/AnimationPlayer",
                "parent": "/Scene",
                "type": "AnimationPlayer",
            },
        ],
        "surfaces": [
            {
                "node": "/Scene/Mesh",
                "surface": 0,
                "primitive": 3,
                "vertices": 3,
                "triangles": 1,
                "degenerate_triangles": 0,
                "uv0": False,
                "uv0_outside_unit": False,
                "uv1": False,
                "material": material,
            }
        ],
        "bones": [],
        "clips": [
            {
                "player": "/Scene/AnimationPlayer",
                "name": "Walk",
                "duration": 1.0,
                "tracks": 1,
                "keys": 2,
                "loop_mode": 0,
                "track_types": {**tracks, "position": 1},
            }
        ],
    }


def motion_report(times=(0, 1), bones=0, listed=None, duration=1.0):
    """A valid motion.gd report of a still node and a skeleton of ``bones`` bones."""
    listed = min(bones, 256) if listed is None else listed
    nodes = [{"path": "/n", "type": "Node3D"}]
    if bones:
        nodes.append({"path": "/s", "type": "Skeleton3D"})
    node = {"local_transform": IDENTITY, "world_transform": IDENTITY}
    bone = {"skeleton_transform": IDENTITY, "world_transform": IDENTITY}
    return {
        "status": "ok",
        "player": "/p",
        "animation": "walk",
        "duration": duration,
        "loop_mode": 0,
        "godot_version": {},
        "units": "metres",
        "bone_space": "skeleton relative and Godot world",
        "totals": {"nodes": len(nodes), "bones": bones, "blend_shapes": 0},
        "truncated": {"nodes": False, "bones": bones > 256, "blend_shapes": False},
        "nodes": nodes,
        "bones": [
            {"skeleton": "/s", "index": i, "name": f"b{i}", "parent": i - 1}
            for i in range(listed)
        ],
        "samples": [
            {
                "normalized_time": t,
                "seconds": t * duration,
                "nodes": [node] * len(nodes),
                "bones": [bone] * listed,
                "meshes": [],
            }
            for t in times
        ],
        "qa": {
            "frame_rate": 30,
            "frames": 31,
            "seconds_per_frame": duration / 30,
            "loop_seam": {"position": 0, "rotation": 0},
            "max_linear_speed": STILL,
            "max_angular_speed": STILL,
            "root_motion": [],
            "max_extent_change": 0,
            "extent_frames": 0,
            "blend_shape_seam": 0,
        },
    }


def glb(extra):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0"))
        + chunk(b"IEND", b"")
    )
    binary = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) + png
    data = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "material": 0}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 1, "mimeType": "image/png"}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": len(png)},
        ],
        **extra,
    }
    raw = json.dumps(data).encode()
    raw += b" " * (-len(raw) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(raw) + len(binary))
        + struct.pack("<I4s", len(raw), b"JSON")
        + raw
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def animated(clips):
    """A triangle with one clip per (name, length); length is the sampler input max."""
    accessors = [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}]
    animations = []
    for name, length in clips:
        accessors.append(
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 1,
                "type": "SCALAR",
                "min": [0],
                "max": [length],
            }
        )
        animation = {
            "channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
            "samplers": [{"input": len(accessors) - 1, "output": 0}],
        }
        if name is not None:
            animation["name"] = name
        animations.append(animation)
    return glb({"accessors": accessors, "animations": animations})


def raw_glb(document):
    """A GLB whose JSON chunk holds ``document`` bytes as given."""
    document += b" " * (-len(document) % 4)
    binary = b"\0" * 36
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(document) + len(binary))
        + struct.pack("<I4s", len(document), b"JSON")
        + document
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def textured_cubes(
    count=1, slide=None, size=1.0, flawed=False, image=None, *, x_offset=0
):
    """A small embedded-texture fixture; multiple nodes share one cube mesh.

    ``slide`` names a one-second clip moving the first cube from x = 0 to x = 1.
    ``size`` is the cube edge length in metres. ``flawed`` collapses one
    triangle, doubles the UVs, and mirrors and stretches the last cube.
    ``image`` is (mime type, bytes, texture extension) replacing the PNG.
    """

    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    rows = b"\0\xff\x20\x20\x20\xff\x20\0\x20\x20\xff\xff\xff\x20"
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    faces = [
        ((-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)),
        ((1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1)),
        ((1, -1, 1), (1, -1, -1), (1, 1, -1), (1, 1, 1)),
        ((-1, -1, -1), (-1, -1, 1), (-1, 1, 1), (-1, 1, -1)),
        ((-1, 1, 1), (1, 1, 1), (1, 1, -1), (-1, 1, -1)),
        ((-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)),
    ]
    if flawed:
        faces[5] = (*faces[5][:3], faces[5][2])
    positions = [c * size / 2 for face in faces for point in face for c in point]
    uvs = [v * (2 if flawed else 1) for _ in faces for v in (0, 1, 1, 1, 1, 0, 0, 0)]
    indices = [
        index
        for i in range(6)
        for index in (4 * i, 4 * i + 1, 4 * i + 2, 4 * i, 4 * i + 2, 4 * i + 3)
    ]
    pos = struct.pack("<72f", *positions)
    uv = struct.pack("<48f", *uvs)
    ind = struct.pack("<36H", *indices)
    mime, extension = "image/png", None
    if image is not None:
        mime, png, extension = image
    png += b"\0" * (-len(png) % 4)
    binary = pos + uv + ind + png
    keys = len(binary) + -len(binary) % 4
    if slide is not None:
        binary += b"\0" * (keys - len(binary)) + struct.pack(
            "<8f", 0, 1, 0, 0, 0, 1, 0, 0
        )
    data = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(range(count))}],
        "nodes": [
            {
                "name": f"Cube{i}",
                "mesh": 0,
                "translation": [i * 1.4 * size + x_offset, 0, 0],
            }
            for i in range(count)
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                        "indices": 2,
                        "material": 0,
                    }
                ]
            }
        ],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0,
                }
            }
        ],
        "textures": [
            {"extensions": {extension: {"source": 0}}} if extension else {"source": 0}
        ],
        "images": [{"bufferView": 3, "mimeType": mime}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos)},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(uv)},
            {"buffer": 0, "byteOffset": len(pos) + len(uv), "byteLength": len(ind)},
            {
                "buffer": 0,
                "byteOffset": len(pos) + len(uv) + len(ind),
                "byteLength": len(png),
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 24,
                "type": "VEC3",
                "min": [-size / 2] * 3,
                "max": [size / 2] * 3,
            },
            {"bufferView": 1, "componentType": 5126, "count": 24, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
    }
    if slide is not None:
        data["bufferViews"] += [
            {"buffer": 0, "byteOffset": keys, "byteLength": 8},
            {"buffer": 0, "byteOffset": keys + 8, "byteLength": 24},
        ]
        data["accessors"] += [
            {
                "bufferView": 4,
                "componentType": 5126,
                "count": 2,
                "type": "SCALAR",
                "min": [0],
                "max": [1],
            },
            {"bufferView": 5, "componentType": 5126, "count": 2, "type": "VEC3"},
        ]
        data["animations"] = [
            {
                "name": slide,
                "channels": [
                    {"sampler": 0, "target": {"node": 0, "path": "translation"}}
                ],
                "samplers": [{"input": 3, "output": 4}],
            }
        ]
    if flawed:
        data["nodes"][-1]["scale"] = [-1, 2, 1]
    if extension:
        data["extensionsUsed"] = data["extensionsRequired"] = [extension]
    raw = json.dumps(data).encode()
    raw += b" " * (-len(raw) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(raw) + len(binary))
        + struct.pack("<I4s", len(raw), b"JSON")
        + raw
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def webp():
    """A 2x2 lossless WebP with four distinct colours."""
    from io import BytesIO

    from PIL import Image

    picture = Image.new("RGB", (2, 2))
    picture.putdata([(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)])
    out = BytesIO()
    picture.save(out, "WEBP", lossless=True)
    return out.getvalue()


def ktx2():
    """A 2x2 uncompressed sRGB RGBA8 KTX2 image with four distinct colours."""
    pixels = bytes([255, 0, 0, 255, 0, 255, 0, 255, 0, 0, 255, 255, 255, 255, 0, 255])
    samples = b"".join(
        struct.pack("<HBB4BII", offset, 7, channel, 0, 0, 0, 0, 0, 255)
        for offset, channel in ((0, 0), (8, 1), (16, 2), (24, 0x1F))
    )
    block = (
        struct.pack(
            "<IHH4B4B8B", 0, 2, 24 + len(samples), 1, 1, 2, 0, *[0] * 4, 4, *[0] * 7
        )
        + samples
    )
    dfd = struct.pack("<I", 4 + len(block)) + block
    data_offset = 104 + len(dfd)
    return (
        b"\xabKTX 20\xbb\r\n\x1a\n"
        + struct.pack("<9I", 43, 1, 2, 2, 0, 0, 1, 1, 0)
        + struct.pack("<4I2Q", 104, len(dfd), 0, 0, 0, 0)
        + struct.pack("<3Q", data_offset, len(pixels), len(pixels))
        + dfd
        + pixels
    )


def skinned_cube(lift, duration=1.0, morph=False, copies=1, bones=1):
    """A 1 m cube skinned to one bone; the clip "Lift" raises the bone by ``lift``.

    ``copies`` stacks that many cubes in one mesh; ``bones`` chains further unused bones.
    """
    corners = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    if morph:
        corners = [(x * 2, y, z) for x, y, z in corners]
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4)]
    quads.append((1, 5, 7, 3))
    vertices = 8 * copies
    corners = [(x, y + copy * 1e-3, z) for copy in range(copies) for x, y, z in corners]
    triangles = [
        8 * copy + i
        for copy in range(copies)
        for a, b, c, d in quads
        for i in (a, b, c, a, c, d)
    ]
    parts = [
        struct.pack(f"<{3 * vertices}f", *(c for corner in corners for c in corner)),
        struct.pack(f"<{len(triangles)}H", *triangles),
        bytes(4 * vertices),
        struct.pack(f"<{4 * vertices}f", *[1, 0, 0, 0] * vertices),
        struct.pack(
            f"<{16 * bones}f", *[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] * bones
        ),
        struct.pack("<2f", 0, duration),
        struct.pack("<6f", 0, 0, 0, 0, lift, 0),
    ]
    if morph:
        parts += [
            struct.pack(
                f"<{3 * vertices}f", *(c for x, y, z in corners for c in (-x / 2, y, 0))
            ),
            struct.pack("<2f", 0, 1),
        ]
    views = []
    for part in parts:
        offset = sum(view["byteLength"] for view in views)
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(part)})
    kinds = [
        (5126, vertices, "VEC3"),
        (5123, len(triangles), "SCALAR"),
        (5121, vertices, "VEC4"),
        (5126, vertices, "VEC4"),
        (5126, bones, "MAT4"),
        (5126, 2, "SCALAR"),
        (5126, 2, "VEC3"),
    ]
    if morph:
        kinds += [(5126, vertices, "VEC3"), (5126, 2, "SCALAR")]
    accessors = [
        {"bufferView": i, "componentType": component, "count": count, "type": kind}
        for i, (component, count, kind) in enumerate(kinds)
    ]
    accessors[0] |= {
        "min": [-1 if morph else -0.5, -0.5, -0.5],
        "max": [1 if morph else 0.5, 0.5 + (copies - 1) * 1e-3, 0.5],
    }
    accessors[5] |= {"min": [0], "max": [duration]}
    binary = b"".join(parts)
    data = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [
            {"name": "Body", "mesh": 0, "skin": 0},
            {"name": "Bone", **({"children": [2]} if bones > 1 else {})},
            *(
                {"name": f"Bone{i}", **({"children": [i + 2]} if i + 1 < bones else {})}
                for i in range(1, bones)
            ),
        ],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": 0,
                            "JOINTS_0": 2,
                            "WEIGHTS_0": 3,
                        },
                        "indices": 1,
                    }
                ]
            }
        ],
        "skins": [{"joints": list(range(1, bones + 1)), "inverseBindMatrices": 4}],
        "animations": [
            {
                "name": "Lift",
                "channels": [
                    {"sampler": 0, "target": {"node": 1, "path": "translation"}}
                ],
                "samplers": [{"input": 5, "output": 6}],
            }
        ],
        "accessors": accessors,
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
    }
    if morph:
        data["meshes"][0]["weights"] = [0]
        data["meshes"][0]["primitives"][0]["targets"] = [{"POSITION": 7}]
        data["animations"][0]["channels"].append(
            {"sampler": 1, "target": {"node": 0, "path": "weights"}}
        )
        data["animations"][0]["samplers"].append({"input": 5, "output": 8})
    raw = json.dumps(data).encode()
    raw += b" " * (-len(raw) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 28 + len(raw) + len(binary))
        + struct.pack("<I4s", len(raw), b"JSON")
        + raw
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )
