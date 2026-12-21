"""Owned Godot, Node.js and browser processes and the evidence they leave."""

import os
import signal
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path

from cavi_mcp_core import files, journal, owned_exec, processes, supervision
from cavi_mcp_core.contracts import OperationUnknown

MAX_RSS_KIB = 32 * 1024 * 1024
ERRORS_SHOWN = 5
GODOT_ERROR = "ERROR:"


class CleanupUnverified(OperationUnknown):
    """A spawned process group may still be active."""

    def __init__(self, message):
        super().__init__(message, code="CLEANUP_UNVERIFIED")


@contextmanager
def watch_godot_errors(stdout, stderr):
    """Request supervisor cancellation when either log starts reporting an error."""
    with tempfile.TemporaryDirectory(prefix=".godot-watch-", dir=stdout.parent) as temp:
        cancel = Path(temp) / "cancel"
        done = threading.Event()
        marker = GODOT_ERROR.encode()

        def watch():
            offsets = dict.fromkeys((stdout, stderr), 0)
            while not done.wait(0.05):
                for path, offset in offsets.items():
                    try:
                        with path.open("rb") as stream:
                            stream.seek(offset)
                            chunk = stream.read(64 * 1024)
                            # Keep enough overlap to catch a split marker.
                            offsets[path] = max(0, stream.tell() - len(marker) + 1)
                    except FileNotFoundError:
                        continue
                    if marker in chunk:
                        cancel.touch()
                        return

        watcher = threading.Thread(target=watch)
        watcher.start()
        try:
            yield cancel
        finally:
            done.set()
            watcher.join()


def run(command, timeout, evidence, label, *, stop_on_godot_error=False):
    """Run ``command`` in its own process group and return its output.

    The output, exit status and cleanup result stay in ``evidence`` as ``label.*``.
    """
    command = [str(part) for part in command]
    evidence = Path(evidence).resolve()
    out, err = evidence / f"{label}.stdout", evidence / f"{label}.stderr"
    started = datetime.now(UTC).isoformat()
    watch = watch_godot_errors(out, err) if stop_on_godot_error else nullcontext()
    with watch as cancel:
        result = supervision.run_group(
            command,
            cwd=str(evidence),
            env=dict(os.environ),
            stdout=out,
            stderr=err,
            max_seconds=timeout,
            max_rss_kib=MAX_RSS_KIB,
            minimum_available_kib=0,
            cancel=cancel,
        )
    try:
        journal.write_json(
            evidence / f"{label}.json",
            {
                "command": command,
                "started": started,
                "finished": datetime.now(UTC).isoformat(),
                **result,
            },
        )
    finally:
        if result["cleanup_error"] is not None:
            raise CleanupUnverified(
                f"Process cleanup failed: {result['cleanup_error']}"
            )
    if result["error"] is not None:
        raise RuntimeError(f"{label} failed: {result['error']}")
    if result["exit_code"]:
        raise RuntimeError(
            f"{label} exited with {result['exit_code']}: "
            + err.read_text(errors="replace")[-4000:].strip()
        )
    return out.read_text(errors="replace")


def godot_errors(evidence, label):
    """The first errors Godot printed while ``label`` ran."""
    found = []
    for name in ("stderr", "stdout"):
        path = Path(evidence) / f"{label}.{name}"
        if path.is_file():
            found += [
                line.strip()[:500]
                for line in path.read_text(errors="replace").splitlines()
                if GODOT_ERROR in line
            ]
    return list(dict.fromkeys(found))[:ERRORS_SHOWN]


def failure(evidence, labels):
    """Why the first of ``labels`` that failed in ``evidence`` did, or None."""
    for label in labels:
        if errors := godot_errors(evidence, label):
            return "; ".join(errors)
        record = Path(evidence) / f"{label}.json"
        found = journal_record(record) if record.is_file() else {}
        if found.get("error") or found.get("exit_code"):
            lines = (
                (Path(evidence) / f"{label}.stderr").read_text(errors="replace").strip()
            )
            return (lines.splitlines() or [str(found.get("error"))])[-1][:1000]
    return None


def journal_record(path):
    found = files.load_json(path)
    return found if isinstance(found, dict) else {}


def run_godot(command, timeout, evidence, label):
    """``run`` for Godot, which can print an error and still exit normally."""
    failure = output = None
    try:
        output = run(command, timeout, evidence, label, stop_on_godot_error=True)
    except CleanupUnverified:
        raise
    except RuntimeError as exc:
        failure = exc
    if errors := godot_errors(evidence, label):
        raise RuntimeError("Godot reported " + "; ".join(errors)) from failure
    if failure is not None:
        raise failure
    return output


def run_with_browser(command, profile, task, evidence):
    """Own a registered browser group while a bounded CDP client uses it."""
    actual = owned_exec.command(command, env=os.environ)
    started = datetime.now(UTC).isoformat()
    known, sampling_errors = {}, []
    identity = None
    execution_error = None
    cleanup_error = None
    stop = threading.Event()
    try:
        with (
            (evidence / "browser-process.stdout").open("wb") as stdout,
            (evidence / "browser-process.stderr").open("wb") as stderr,
        ):
            process = subprocess.Popen(
                actual,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
                env=dict(os.environ),
            )
            sampler = None
            try:
                identity = processes.inspect(process.pid)
                if (
                    identity is None
                    or identity["pid"] != process.pid
                    or identity["pgid"] != process.pid
                ):
                    raise CleanupUnverified("Browser identity could not be established")
                known[process.pid] = identity
                groups = {process.pid: identity["birth"]}

                def sample():
                    while not stop.wait(0.1):
                        try:
                            known.update(processes.members(groups, known))
                        except BaseException as exc:  # noqa: BLE001 - retain uncertain cleanup
                            sampling_errors.append(repr(exc))
                            stop.set()

                sampler = threading.Thread(target=sample, daemon=True)
                sampler.start()
                active = profile / "DevToolsActivePort"
                deadline = time.monotonic() + 15
                while not active.is_file():
                    if (
                        os.waitid(
                            os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT
                        )
                        or sampling_errors
                    ):
                        raise RuntimeError(
                            "Browser exited or ownership sampling failed"
                        )
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Browser startup timed out")
                    time.sleep(0.05)
                port = int(active.read_text().splitlines()[0])
                task(port)
            except BaseException as exc:  # noqa: BLE001 - cleanup must run on interruption
                execution_error = exc
            finally:
                stop.set()
                if sampler is not None:
                    sampler.join()
                try:
                    if identity is None:
                        # The unreaped leader pins this process group even without a census.
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        raise CleanupUnverified(
                            "Browser identity could not be established"
                        )
                    processes.cleanup({process.pid: identity["birth"]}, known=known)
                    if sampling_errors:
                        raise CleanupUnverified(
                            "Browser ownership sampling failed: "
                            + "; ".join(sampling_errors)
                        )
                except BaseException as exc:  # noqa: BLE001 - preserve failed ownership proof
                    cleanup_error = exc
                    try:
                        if (
                            identity is not None
                            and processes.birth(process.pid) == identity["birth"]
                            and os.getpgid(process.pid) == process.pid
                        ):
                            os.killpg(process.pid, signal.SIGKILL)
                    except OSError, ValueError, subprocess.SubprocessError:
                        pass
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired as exc:
                    cleanup_error = cleanup_error or exc
    except BaseException as evidence_error:
        if cleanup_error is not None:
            raise CleanupUnverified(
                f"Browser cleanup failed: {cleanup_error}; evidence failed: {evidence_error}"
            ) from cleanup_error
        raise
    try:
        journal.write_json(
            evidence / "browser-process.json",
            {
                "command": command,
                "actual_command": actual,
                "started": started,
                "finished": datetime.now(UTC).isoformat(),
                "pid": process.pid,
                "identity": identity,
                "known": list(known.values()),
                "sampling_errors": sampling_errors,
                "returncode": process.returncode,
                "execution_error": repr(execution_error) if execution_error else None,
                "cleanup_error": repr(cleanup_error) if cleanup_error else None,
            },
        )
    except BaseException as evidence_error:
        if cleanup_error is not None:
            raise CleanupUnverified(
                f"Browser cleanup failed: {cleanup_error}; evidence failed: {evidence_error}"
            ) from cleanup_error
        raise
    if cleanup_error is not None:
        raise CleanupUnverified(
            "Browser cleanup could not be verified: " + str(cleanup_error)
        ) from cleanup_error
    if execution_error is not None:
        raise execution_error
