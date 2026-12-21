"""Source-bound review requests and their captures in an isolated browser."""

import hashlib
import http.server
import json
import math
import os
import shutil
import socketserver
import tempfile
import threading
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

from cavi_mcp_core import files, journal
from cavi_mcp_core.contracts import OperationRejected, OperationUnknown
from cavi_mcp_core.lock import FileLock
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import config, glb, outputs, process
from .pose import Pose, validate_pose
from .process import CleanupUnverified
from .shapes import vector

KIND = "godot-review"
RUNTIME = Path(__file__).parent / "runtime"
RUNTIME_FILES = ("project.godot", "main.tscn", "main.gd", "pose.gd")
SELECTION_FILE = "selection.json"
SCENE_FILE = "scene.json"
MANIFEST = "manifest.json"
MARKER = ".capture.pending"
ARTIFACT_LIMIT = 256 * 1024 * 1024
MAX_IMAGES = 9
SCENE_SUMMARY = (
    "mesh_nodes",
    "material_surfaces",
    "textured_surfaces",
    "clay_surfaces",
    "bounds_origin",
    "bounds_size",
    "units",
    "camera_frame",
    "scale_bar",
    "renderer",
)

View = Literal["front", "three-quarter", "side"]
Lighting = Literal["studio", "clay", "sun"]
Finite = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class Framing(BaseModel):
    """A camera target and distance, as an earlier review's ``scene.camera_frame``."""

    model_config = ConfigDict(extra="forbid", strict=True)
    center: Annotated[
        list[Finite],
        Field(min_length=3, max_length=3, description="Camera target in metres."),
    ]
    distance: Annotated[
        float,
        Field(
            strict=True,
            gt=0,
            allow_inf_nan=False,
            description="Metres from the target to the camera.",
        ),
    ]


class Request(BaseModel):
    """The review choices sealed before anything is rendered."""

    model_config = ConfigDict(extra="forbid", strict=True)
    views: Annotated[list[View], Field(min_length=1, max_length=3)]
    pose: Pose | None
    framing: Framing | None
    lighting: Lighting

    @model_validator(mode="after")
    def bounded(self):
        if len(set(self.views)) != len(self.views):
            raise ValueError("Choose each view once")
        if self.pose and len(self.views) * len(self.pose.times) > MAX_IMAGES:
            raise ValueError(f"Choose at most {MAX_IMAGES} images: views times poses")
        return self


REQUEST = tuple(Request.model_fields)
OWNER = ("kind", "source", "source_sha256", *REQUEST)


def frames(receipt):
    """The images a review renders, in order: every view at each pose time."""
    pose = receipt["pose"]
    times = pose["times"] if pose else [None]
    return [
        {
            "name": view if len(times) == 1 else f"{view}-{index}",
            "view": view,
            "time_seconds": seconds,
        }
        for index, seconds in enumerate(times, 1)
        for view in receipt["views"]
    ]


def validate_framing(observed, requested=None):
    frame = Framing.model_validate(observed).model_dump()
    if requested is not None and any(
        not math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-5)
        for a, b in zip(
            [*frame["center"], frame["distance"]],
            [*requested["center"], requested["distance"]],
            strict=True,
        )
    ):
        raise ValueError("Rendered camera frame differs from requested framing")


def seal(
    root,
    source,
    directory,
    views=("three-quarter",),
    pose=None,
    framing=None,
    lighting="studio",
):
    """Record a validated request in a new ``directory``, or accept the one that holds it."""
    request = Request.model_validate(
        {"views": list(views), "pose": pose, "framing": framing, "lighting": lighting}
    ).model_dump()
    src = outputs.source_glb(root, source)
    document = glb.read(src)
    if request["pose"]:
        glb.select_clip(
            document, request["pose"]["animation"], max(request["pose"]["times"])
        )
    owner = {
        "kind": KIND,
        "source": source,
        "source_sha256": files.digest(src, glb.LIMIT),
        **request,
    }
    dest = outputs.inside(root, directory)
    owner_path = dest / "owner.json"
    new = not owner_path.is_file()
    if new:
        dest = outputs.new(root, directory)
        dest.mkdir()
    with capture_lock(dest):
        if not new and files.load_json(owner_path) != owner:
            raise ValueError(
                "The directory holds a review of another source or request; choose a new one"
            )
        if not new and not awaiting_receipt(dest):
            return
        try:
            if new:
                journal.write_json(owner_path, owner)
            journal.write_json(dest / "review.json", {**owner, "state": "prepared"})
        except Exception as exc:
            raise OperationUnknown(
                "The request was not recorded; inspect the output directory"
            ) from exc


def awaiting_receipt(dest):
    """Only the initial ownership record may precede the first receipt."""
    return not any(marked(dest / name) for name in ("review.json", MARKER, "attempts"))


def input_snapshot(root, receipt, tools):
    source_sha256 = files.digest(outputs.inside(root, receipt["source"]), glb.LIMIT)
    if source_sha256 != receipt["source_sha256"]:
        raise ValueError("Source changed")
    return {
        "source_sha256": source_sha256,
        "provider": outputs.provider_identity(),
        "tools": {name: files.digest(path, None) for name, path in tools.items()},
    }


def verify(root, directory, *, allow_unprepared=False):
    """The review's receipt, refused when its request, source, tools or files changed."""
    dest = outputs.inside(root, directory)
    owner = files.load_json(dest / "owner.json")
    if allow_unprepared and awaiting_receipt(dest) and isinstance(owner, dict):
        receipt = {**owner, "state": "prepared"}
    else:
        receipt = files.load_json(dest / "review.json")
    if (
        not isinstance(receipt, dict)
        or receipt.get("kind") != KIND
        or receipt.get("state") not in ("prepared", "captured")
        or not isinstance(receipt.get("artifacts", {}), dict)
    ):
        raise ValueError("Invalid review receipt")
    if any(key not in receipt for key in OWNER) or owner != {
        key: receipt[key] for key in OWNER
    }:
        raise ValueError("Review ownership marker changed")
    Request.model_validate({key: receipt[key] for key in REQUEST})
    if (
        files.digest(outputs.inside(root, receipt["source"]), glb.LIMIT)
        != receipt["source_sha256"]
    ):
        raise ValueError("Source changed")
    for relative, expected in receipt.get("artifacts", {}).items():
        path = outputs.inside(dest, relative)
        if files.digest(path, ARTIFACT_LIMIT) != expected:
            raise ValueError("Review artifact changed")
    if receipt["state"] == "captured":
        if input_snapshot(root, receipt, config.tools()) != receipt.get("inputs"):
            raise ValueError("Review input changed")
        validate_captures(dest, receipt)
    return receipt


def validate_evidence(bundle, receipt):
    """The scene metadata, once it and every image match the sealed request."""
    scene = files.load_json(bundle / SCENE_FILE)
    if (
        not isinstance(scene, dict)
        or any(key not in scene for key in SCENE_SUMMARY)
        or not isinstance(scene.get("godot_version"), dict)
        or type(scene["godot_version"].get("major")) is not int
        or scene.get("lighting") != receipt["lighting"]
    ):
        raise ValueError("Invalid captured scene metadata")
    validate_framing(scene["camera_frame"], receipt["framing"])
    cameras = {}
    for frame in frames(receipt):
        if not (bundle / f"{frame['name']}.png").is_file():
            raise ValueError(f"Missing image: {frame['name']}")
        observed = files.load_json(bundle / f"{frame['name']}.json")
        if (
            not isinstance(observed, dict)
            or observed.get("name") != frame["name"]
            or observed.get("view") != frame["view"]
            or not vector(observed.get("camera_position"))
        ):
            raise ValueError(f"Invalid image metadata: {frame['name']}")
        if receipt["pose"]:
            validate_pose(receipt["pose"], frame["time_seconds"], observed.get("pose"))
        camera = tuple(observed["camera_position"])
        if cameras.setdefault(frame["view"], camera) != camera:
            raise ValueError("The camera moved between poses")
    if len(set(cameras.values())) != len(receipt["views"]):
        raise ValueError("View camera positions must differ")
    return scene


def captures(receipt, bundle):
    return [
        {
            "view": frame["view"],
            "time_seconds": frame["time_seconds"],
            "image": f"{bundle}/{frame['name']}.png",
            "metadata": f"{bundle}/{frame['name']}.json",
        }
        for frame in frames(receipt)
    ]


def validate_captures(dest, receipt):
    bundle = receipt.get("bundle")
    if not isinstance(bundle, str) or receipt.get("images") != captures(
        receipt, bundle
    ):
        raise ValueError("Review images do not match the request")
    listed = {f"{bundle}/{SCENE_FILE}"} | {
        image[key] for image in receipt["images"] for key in ("image", "metadata")
    }
    if not listed <= receipt["artifacts"].keys():
        raise ValueError("Missing captured evidence")
    if validate_evidence(outputs.inside(dest, bundle), receipt) != receipt.get("scene"):
        raise ValueError("Captured scene metadata changed")


def scene_selection(receipt):
    """What the review scene reads from selection.json."""
    return {
        "frames": frames(receipt),
        **{key: receipt[key] for key in ("pose", "framing", "lighting")},
    }


def export_preset(template):
    return (
        '[preset.0]\nname="Web"\nplatform="Web"\nrunnable=true\n'
        'export_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\n'
        "[preset.0.options]\nvariant/thread_support=false\n"
        "custom_template/release=" + json.dumps(str(template)) + "\n"
    )


def runtime_export(root, tools, inputs, evidence, temp):
    """The review runtime's Web export, built once per runtime and toolchain.

    Returns the cached export directory, its key and its manifest of file
    digests. The import and export logs go to ``evidence`` when it is built.
    """
    preset = export_preset(tools["CAVI_GODOT_WEB_TEMPLATE"])
    identity = {
        "runtime": {
            name: inputs["provider"]["runtime"][name] for name in RUNTIME_FILES
        },
        "preset": preset,
        "godot": inputs["tools"]["CAVI_GODOT_BIN"],
        "template": inputs["tools"]["CAVI_GODOT_WEB_TEMPLATE"],
    }
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    cache = outputs.inside(root, ".godot-review-runtime")
    cache.mkdir(exist_ok=True)
    target = cache / key
    if not target.exists():
        project = Path(temp) / "runtime"
        project.mkdir()
        for name in RUNTIME_FILES:
            shutil.copyfile(RUNTIME / name, project / name)
            if files.digest(project / name) != identity["runtime"][name]:
                raise ValueError("Copied runtime changed")
        (project / "export_presets.cfg").write_text(preset)
        staged = Path(tempfile.mkdtemp(prefix=".export-", dir=cache))
        try:
            base = [tools[config.GODOT], "--headless", "--path", project]
            process.run_godot([*base, "--editor", "--import"], 120, evidence, "import")
            process.run_godot(
                [*base, "--export-release", "Web", staged / "index.html"],
                120,
                evidence,
                "export",
            )
            journal.write_json(
                staged / MANIFEST,
                {
                    p.name: files.digest(p, ARTIFACT_LIMIT)
                    for p in staged.iterdir()
                    if p.is_file()
                },
            )
            try:
                os.rename(staged, target)
            except OSError:
                if not target.is_dir():
                    raise
                shutil.rmtree(staged)  # Another capture published the same export.
        except BaseException:
            shutil.rmtree(staged, ignore_errors=True)
            raise
    manifest = files.load_json(target / MANIFEST)
    if (
        not isinstance(manifest, dict)
        or not manifest
        or any(
            not isinstance(name, str)
            or "/" in name
            or name in (MANIFEST, SELECTION_FILE, "subject.glb")
            or not isinstance(value, str)
            for name, value in manifest.items()
        )
    ):
        raise ValueError("Shared runtime cache changed")
    return target, key, manifest


def capture_marker(directory, receipt, phase):
    return {
        "kind": "capture_pending",
        "directory": directory,
        "owner": {key: receipt[key] for key in OWNER},
        "phase": phase,
    }


def check_marker(path, directory, receipt):
    """Refuse to continue unless the marker is this review's safe checkpoint."""
    try:
        if path.is_symlink():
            raise ValueError("Marker is a symlink")
        found, expected = (
            json.dumps(value, sort_keys=True, allow_nan=False)
            for value in (
                files.load_json(path),
                capture_marker(directory, receipt, "safe"),
            )
        )
        if found != expected:
            raise ValueError("Marker does not match this review")
    except (OSError, ValueError, TypeError) as exc:
        raise CleanupUnverified("Previous capture cleanup is unverified") from exc


def marked(path):
    return path.exists() or path.is_symlink()


def native_checkpoint(marker, directory, receipt, name, operation):
    journal.write_json(marker, capture_marker(directory, receipt, name))
    try:
        result = operation()
    except CleanupUnverified:
        raise
    except Exception:
        # Native helpers report uncertain cleanup separately; ordinary errors have
        # verified cleanup and can return to the safe checkpoint.
        journal.write_json(marker, capture_marker(directory, receipt, "safe"))
        raise
    journal.write_json(marker, capture_marker(directory, receipt, "safe"))
    return result


def review(root, source, directory, **request):
    """Render ``source`` as requested; the same call resumes or returns the same review."""
    config.tools()
    seal(root, source, directory, **request)
    return capture(root, directory)


@contextmanager
def capture_lock(dest):
    lock = FileLock(dest / ".capture.lock", follow=False)
    if not lock.acquire(blocking=False):
        raise ValueError("A capture is already active")
    try:
        yield
    finally:
        lock.release()


def capture(root, directory):
    """The captured receipt of a sealed review, rendering it if it has none."""
    dest = outputs.inside(root, directory)
    with capture_lock(dest):
        receipt = verify(root, directory)
        marker = dest / MARKER
        if marked(marker):
            check_marker(marker, directory, receipt)
        if receipt["state"] == "captured":
            marker.unlink(missing_ok=True)
            return receipt
        tools = config.tools()
        journal.write_json(marker, capture_marker(directory, receipt, "safe"))
        verified = False
        try:
            result = render(root, directory, receipt, tools)
            verified = True
            return result
        except CleanupUnverified:
            raise
        except Exception as exc:
            # A failed checkpoint write can leave native state uncertain.
            check_marker(marker, directory, receipt)
            verified = True
            if isinstance(exc, (ValueError, RuntimeError, OSError)):
                raise OperationRejected(str(exc), code="CAPTURE_FAILED") from exc
            raise
        finally:
            if verified:
                marker.unlink()


@contextmanager
def served(directory):
    """The URL of a loopback server for ``directory``."""

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = partial(QuietHandler, directory=str(directory))
    with socketserver.TCPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}/index.html"
        finally:
            server.shutdown()
            thread.join()


def browse(tools, export, profile, evidence, images):
    """Render every frame of the exported review into ``export``."""
    command = [
        str(tools[config.CHROMIUM]),
        "--headless",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
        "--remote-debugging-port=0",
        f"--user-data-dir={profile}",
        "--window-size=1024,768",
        "about:blank",
    ]
    with served(export) as url:
        process.run_with_browser(
            command,
            profile,
            lambda port: process.run(
                [tools[config.NODE], RUNTIME / "capture.mjs", port, url, export],
                75 + 15 * images,
                evidence,
                "browser",
            ),
            evidence,
        )


def render(root, directory, receipt, tools):
    dest = outputs.inside(root, directory)
    inputs = input_snapshot(root, receipt, tools)
    attempts = dest / "attempts"
    attempts.mkdir(exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix="attempt-", dir=attempts))
    checkpoint = partial(native_checkpoint, dest / MARKER, directory, receipt)
    journal.write_json(evidence / "request.json", {key: receipt[key] for key in OWNER})
    with tempfile.TemporaryDirectory(prefix=".godot-review-", dir=dest) as temp:
        export = Path(temp) / "bundle"
        export.mkdir()
        shutil.copyfile(outputs.inside(root, receipt["source"]), export / "subject.glb")
        if files.digest(export / "subject.glb", glb.LIMIT) != inputs["source_sha256"]:
            raise ValueError("Copied source changed")
        chosen = scene_selection(receipt)
        journal.write_json(export / SELECTION_FILE, chosen)
        cached, runtime_key, manifest = checkpoint(
            "runtime_export",
            lambda: runtime_export(root, tools, inputs, evidence, temp),
        )
        for name, expected in manifest.items():
            shutil.copyfile(cached / name, export / name)
            if files.digest(export / name, ARTIFACT_LIMIT) != expected:
                raise ValueError("Shared runtime cache changed")
        checkpoint(
            "browser",
            lambda: browse(
                tools, export, Path(temp) / "browser", evidence, len(chosen["frames"])
            ),
        )
        godot_version = checkpoint(
            "version",
            lambda: process.run(
                [tools[config.GODOT], "--version"], 10, evidence, "version"
            ),
        ).strip()
        if (
            files.digest(export / "subject.glb", glb.LIMIT) != inputs["source_sha256"]
            or files.load_json(export / SELECTION_FILE) != chosen
        ):
            raise ValueError("Copied subject or selection changed during capture")
        if input_snapshot(root, receipt, tools) != inputs:
            raise ValueError("Review input changed during capture")
        scene = validate_evidence(export, receipt)
        for name in RUNTIME_FILES:
            shutil.copyfile(RUNTIME / name, evidence / name)
            if files.digest(evidence / name) != inputs["provider"]["runtime"][name]:
                raise ValueError("Copied runtime changed")
        (evidence / "export_presets.cfg").write_text(
            export_preset(tools[config.TEMPLATE])
        )
        bundle = evidence / "bundle"
        inside_dest = bundle.relative_to(dest).as_posix()
        captured = {
            **receipt,
            "state": "captured",
            "inputs": inputs,
            "runtime_export": runtime_key,
            "godot_version": godot_version,
            "scene": scene,
            "bundle": inside_dest,
            "images": captures(receipt, inside_dest),
            "artifacts": {
                f"{inside_dest}/{path.relative_to(export).as_posix()}": files.digest(
                    path, ARTIFACT_LIMIT
                )
                for path in export.rglob("*")
                if path.is_file()
            }
            | {
                path.relative_to(dest).as_posix(): files.digest(path, ARTIFACT_LIMIT)
                for path in evidence.iterdir()
                if path.is_file()
            },
        }
        os.rename(export, bundle)
        try:
            journal.write_json(dest / "review.json", captured)
        except BaseException:
            shutil.rmtree(bundle)
            raise
        return captured


def result(receipt, directory):
    """What a caller receives; the complete receipt stays in ``directory``."""
    base = Path(directory)
    return {
        **{key: receipt[key] for key in OWNER},
        "directory": directory,
        "images": [
            {
                **image,
                "image": (base / image["image"]).as_posix(),
                "metadata": (base / image["metadata"]).as_posix(),
            }
            for image in receipt["images"]
        ],
        "bundle": (base / receipt["bundle"]).as_posix(),
        "scene": {key: receipt["scene"][key] for key in SCENE_SUMMARY},
        "receipt": (base / "review.json").as_posix(),
    }


def status(root, directory):
    """Whether a review was captured, can be captured, or may still be running."""
    receipt = verify(root, directory, allow_unprepared=True)
    dest = outputs.inside(root, directory)
    marker = dest / MARKER
    found = {"state": "complete" if receipt["state"] == "captured" else "incomplete"}
    if marked(marker):
        try:
            check_marker(marker, directory, receipt)
        except CleanupUnverified:
            found["state"] = "pending"
    attempts = dest / "attempts"
    if attempts.is_dir() and (
        tried := [path for path in attempts.iterdir() if path.is_dir()]
    ):
        latest = max(tried, key=lambda path: path.stat().st_mtime_ns)
        found["latest_attempt"] = (
            Path(directory) / "attempts" / latest.name
        ).as_posix()
        if found["state"] == "incomplete":
            found["error"] = process.failure(latest, ("import", "export", "browser"))
    if found["state"] == "complete":
        found["result"] = result(receipt, directory)
    return found
