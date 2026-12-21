"""Godot runtime scripts run on a copy of a source GLB, bound to their inputs."""

import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cavi_mcp_core import files, journal
from cavi_mcp_core.contracts import OperationRejected, OperationUnknown

from . import config, glb, outputs, process

RUNTIME = Path(__file__).parent / "runtime"
PENDING = ".godot.pending"
TIMEOUT = 120
REPORT_LIMIT = 8 * 1024 * 1024


@dataclass(frozen=True)
class Step:
    """A headless runtime script, the files it loads and the report it must write."""

    runtime: tuple[str, ...]
    report: str
    limit: int
    validate: Callable
    settings: dict | None = None

    @property
    def label(self):
        return Path(self.runtime[0]).stem


def snapshot(src, godot):
    return {
        "source_sha256": files.digest(src, glb.LIMIT),
        "engine_sha256": files.digest(godot, None),
        "provider": outputs.provider_identity(),
    }


def run_step(godot, project, step, evidence):
    written = project / "report.json"
    written.unlink(missing_ok=True)
    if step.settings is not None:
        journal.write_json(project / "config.json", step.settings)
    process.run_godot(
        [
            godot,
            "--headless",
            "--path",
            project,
            "--script",
            "res://" + step.runtime[0],
        ],
        TIMEOUT,
        evidence,
        step.label,
    )
    if (
        step.settings is not None
        and files.load_json(project / "config.json") != step.settings
    ):
        raise ValueError("Engine inputs changed")
    return step.validate(files.parse_json(files.read_bytes(written, step.limit)))


def run(src, dest, source, *, kind, request, steps, assess):
    """Run each step on a copy of ``src`` and record the reports in the new ``dest``.

    Returns the receipt and the reports by file name. ``assess`` maps the reports to
    extra receipt fields. The pending marker and the project stay only when process
    cleanup is unverified.
    """
    godot = config.tools((config.GODOT,))[config.GODOT]
    inputs = snapshot(src, godot)
    dest.mkdir()
    pending = dest / PENDING
    project = None
    try:
        journal.write_json(
            dest / "owner.json", {"kind": kind, "source": source, **request}
        )
        journal.write_json(pending, {"kind": kind})
        journal.write_json(dest / "inputs.json", inputs)
        project = Path(tempfile.mkdtemp(prefix=".project-", dir=dest))
        (project / "project.godot").write_text(f'[application]\nconfig/name="{kind}"\n')
        shutil.copyfile(src, project / "subject.glb")
        copies = {"subject.glb": inputs["source_sha256"]}
        for name in {name for step in steps for name in step.runtime}:
            shutil.copyfile(RUNTIME / name, project / name)
            copies[name] = inputs["provider"]["runtime"][name]

        def copies_unchanged():
            return all(
                files.digest(project / name) == sha for name, sha in copies.items()
            )

        if not copies_unchanged():
            raise ValueError("Engine inputs changed while copying")
        reports = {step.report: run_step(godot, project, step, dest) for step in steps}
        if snapshot(src, godot) != inputs or not copies_unchanged():
            raise ValueError("Engine inputs changed")
        for name, report in reports.items():
            journal.write_json(dest / name, report)
        receipt = {
            "kind": kind,
            "source": source,
            **request,
            "inputs": inputs,
            "reports": {name: files.digest(dest / name, None) for name in reports},
            **assess(reports),
        }
        journal.write_json(dest / "receipt.json", receipt)
        shutil.rmtree(project)
        project = None
        pending.unlink(missing_ok=True)
        return receipt, reports
    except process.CleanupUnverified:
        # The process may still use the project. Preserve both project and marker.
        raise
    except Exception as exc:
        try:
            if project is not None:
                shutil.rmtree(project)
            pending.unlink(missing_ok=True)
        except OSError as error:
            raise OperationUnknown(f"{exc}; output cleanup failed: {error}") from exc
        if isinstance(exc, (ValueError, RuntimeError, OSError)):
            raise OperationRejected(str(exc), code="ENGINE_FAILED") from exc
        raise


def verify(root, directory, *, kind, source_unchanged=True):
    """The receipt and reports of a finished output, refused when any of them changed."""
    dest = outputs.inside(root, directory)
    owner, receipt = (
        files.load_json(dest / name) if (dest / name).is_file() else None
        for name in ("owner.json", "receipt.json")
    )
    if (
        not isinstance(owner, dict)
        or owner.get("kind") != kind
        or not isinstance(receipt, dict)
        or any(key not in receipt or receipt[key] != owner[key] for key in owner)
        or not isinstance(receipt.get("reports"), dict)
        or not isinstance(receipt.get("inputs"), dict)
    ):
        raise ValueError(f"{directory} is not a finished {kind} output")
    reports = {}
    for name, sha in receipt["reports"].items():
        path = outputs.inside(dest, name)
        if files.digest(path, None) != sha:
            raise ValueError(f"Report changed: {name}")
        reports[name] = files.parse_json(files.read_bytes(path, REPORT_LIMIT))
    if (
        source_unchanged
        and files.digest(outputs.inside(root, receipt["source"]), glb.LIMIT)
        != receipt["inputs"]["source_sha256"]
    ):
        raise ValueError("Source changed")
    return receipt, reports
