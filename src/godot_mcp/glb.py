"""Self-contained GLB files: what is accepted and what a document declares."""

import re
import struct

from cavi_mcp_core import files

from .shapes import number

LIMIT = 64 * 1024 * 1024
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/ktx2")
TEXTURE_SOURCES = ("EXT_texture_webp", "KHR_texture_basisu")
PLAIN_CLIP = re.compile(r"[A-Za-z0-9 _-]+")
CLIP_TOLERANCE = 1e-4
REPRESENTED_MATERIAL_EXTENSIONS = frozenset(
    {
        "KHR_materials_unlit",
        "KHR_materials_emissive_strength",
        "KHR_materials_pbrSpecularGlossiness",
    }
)


def read(path):
    """The JSON document of a self-contained GLB, refused when it is malformed."""
    raw = files.read_bytes(path, LIMIT)
    if len(raw) < 20:
        raise ValueError("Invalid GLB size")
    magic, version, length = struct.unpack_from("<4sII", raw)
    if magic != b"glTF" or version != 2 or length != len(raw):
        raise ValueError("Invalid GLB header")
    n, kind = struct.unpack_from("<I4s", raw, 12)
    if kind != b"JSON" or n % 4 or n + 20 > len(raw):
        raise ValueError("Invalid GLB JSON chunk")
    document = files.parse_json(raw[20 : 20 + n])
    if not isinstance(document, dict):
        raise ValueError("Invalid GLB JSON chunk")  # noqa: TRY004 - malformed input
    if not document.get("meshes") or not document.get("nodes"):
        raise ValueError("GLB needs mesh nodes")
    buffers = entries(document, "buffers")
    if len(buffers) != 1 or "uri" in buffers[0]:
        raise ValueError("Buffers must be embedded")
    position = 20 + n
    if position + 8 > len(raw):
        raise ValueError("Missing embedded binary buffer")
    binary_length, binary_kind = struct.unpack_from("<I4s", raw, position)
    if binary_kind != b"BIN\0" or position + 8 + binary_length != len(raw):
        raise ValueError("Invalid embedded binary buffer")
    if (
        type(buffers[0].get("byteLength")) is not int
        or buffers[0]["byteLength"] > binary_length
    ):
        raise ValueError("Invalid binary buffer length")
    views = entries(document, "bufferViews")
    for view in views:
        start, size = view.get("byteOffset", 0), view.get("byteLength")
        if (
            view.get("buffer") != 0
            or type(start) is not int
            or type(size) is not int
            or start < 0
            or size < 1
            or start + size > buffers[0]["byteLength"]
        ):
            raise ValueError("Invalid embedded buffer view")
    images = entries(document, "images")
    if any(
        "uri" in image
        or type(image.get("bufferView")) is not int
        or not 0 <= image["bufferView"] < len(views)
        or image.get("mimeType") not in IMAGE_TYPES
        for image in images
    ):
        raise ValueError("Images must be embedded PNG, JPEG, WebP or KTX2")
    textures = entries(document, "textures")
    for texture in textures:
        sources = texture_sources(texture)
        if not sources or any(
            type(source) is not int or not 0 <= source < len(images)
            for source in sources
        ):
            raise ValueError("Texture must reference an embedded image")
    texture_count = len(textures)
    for material in entries(document, "materials"):
        pbr = material.get("pbrMetallicRoughness", {})
        if not isinstance(pbr, dict):
            raise ValueError("Invalid material")  # noqa: TRY004 - malformed input
        slots = [
            pbr.get("baseColorTexture"),
            pbr.get("metallicRoughnessTexture"),
            material.get("normalTexture"),
            material.get("occlusionTexture"),
            material.get("emissiveTexture"),
        ]
        for slot in slots:
            if slot is not None and (
                not isinstance(slot, dict)
                or type(slot.get("index")) is not int
                or not 0 <= slot["index"] < texture_count
            ):
                raise ValueError("Invalid material texture reference")
    return document


def texture_sources(texture):
    """The image indices a texture names directly and through WebP or KTX2 extensions."""
    found = [texture["source"]] if "source" in texture else []
    extensions = texture.get("extensions")
    if isinstance(extensions, dict):
        for name in TEXTURE_SOURCES:
            if name in extensions:
                extension = extensions[name]
                found.append(
                    extension.get("source") if isinstance(extension, dict) else None
                )
    return found


def entries(document, key):
    value = document.get(key, [])
    if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
        raise ValueError(f"GLB {key} must be a list of objects")
    return value


def member(values, index):
    if (
        isinstance(values, list)
        and type(index) is int
        and 0 <= index < len(values)
        and isinstance(values[index], dict)
    ):
        return values[index]
    return None


def clip_lengths(document):
    """Each animation's name and length (its latest sampler input), or None."""
    clips = []
    for animation in entries(document, "animations"):
        channels, times = animation.get("channels"), []
        for channel in channels if isinstance(channels, list) else []:
            sampler = member(
                animation.get("samplers"),
                channel.get("sampler") if isinstance(channel, dict) else None,
            )
            accessor = member(
                document.get("accessors"), sampler.get("input") if sampler else None
            )
            bound = accessor.get("max") if accessor else None
            if not isinstance(bound, list) or len(bound) != 1 or not number(bound[0]):
                times = []
                break
            times.append(bound[0])
        name = animation.get("name")
        clips.append(
            (name if isinstance(name, str) else None, max(times, default=None))
        )
    return clips


def select_clip(document, animation, seconds=None):
    """Refuse a clip, time or length Godot is certain to refuse.

    Godot renames clips with punctuation, loop or cycle suffixes or duplicate names,
    so names and per-clip lengths are checked only when every clip keeps its name.
    """
    clips = clip_lengths(document)
    if not clips:
        raise ValueError("The GLB has no animations")
    names = [name for name, _ in clips]
    kept = len(set(names)) == len(names) and all(
        name is not None
        and PLAIN_CLIP.fullmatch(name)
        and "loop" not in name.lower()
        and "cycle" not in name.lower()
        for name in names
    )
    if kept and animation not in names:
        raise ValueError("Animation not found in the GLB: " + animation)
    lengths = [length for name, length in clips if not kept or name == animation]
    length = None if None in lengths else max(lengths)
    if length is None:
        return
    if seconds is not None and seconds > length + CLIP_TOLERANCE:
        raise ValueError("Pose time is after the end of the animation")
    if kept and length <= 0:
        raise ValueError("Animation duration must be positive")


def _dropped_material_name(name):
    return (
        isinstance(name, str)
        and name.startswith("KHR_materials_")
        and name not in REPRESENTED_MATERIAL_EXTENSIONS
    )


def dropped_material_extensions(document):
    """Sorted ``KHR_materials_*`` names Godot 4.7 and 4.8 do not map onto the material."""
    found = set()
    used = document.get("extensionsUsed")
    if isinstance(used, list):
        found.update(name for name in used if _dropped_material_name(name))
    materials = document.get("materials")
    if isinstance(materials, list):
        for item in materials:
            extensions = item.get("extensions") if isinstance(item, dict) else None
            if isinstance(extensions, dict):
                found.update(
                    name for name in extensions if _dropped_material_name(name)
                )
    return sorted(found)
