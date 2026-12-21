import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from cavi_mcp_core import owned_exec
from cavi_mcp_core.contracts import OperationUnknown
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_support import missing_tools, textured_cubes

from godot_mcp import config, review
from godot_mcp.server import mcp

TOOLS = {"godot_status", "godot_inspect", "godot_review"}


class UnknownOutcomeTests(unittest.TestCase):
    def test_unknown_outcomes_point_at_godot_status(self):
        for name in TOOLS:
            error = mcp.failure(name, OperationUnknown("uncertain")).structured_content
            self.assertEqual(error["error"]["outcome"], "unknown", name)
            self.assertEqual(error["error"]["next_action"], "godot_status", name)


class Session:
    """One stdio session with the server, run as an MCP client would."""

    def __init__(self, workspace, cwd=None, **env):
        env = dict(os.environ, CAVI_GAME_ART_WORKSPACE=str(workspace), **env)
        command = owned_exec.command(
            [sys.executable, "-m", "godot_mcp.server"], env=env
        )
        self.params = StdioServerParameters(
            command=command[0], args=command[1:], env=env, cwd=cwd
        )

    async def __aenter__(self):
        self.client = stdio_client(self.params)
        reader, writer = await self.client.__aenter__()
        self.session = ClientSession(reader, writer)
        await self.session.__aenter__()
        await self.session.initialize()
        return self.session

    async def __aexit__(self, *exc):
        await self.session.__aexit__(*exc)
        await self.client.__aexit__(*exc)


def properties(schema, found=None):
    """Every described property in a JSON schema, by name."""
    found = {} if found is None else found
    if isinstance(schema, dict):
        for name, value in schema.get("properties", {}).items():
            found.setdefault(name, []).append(value)
        for value in schema.values():
            properties(value, found)
    elif isinstance(schema, list):
        for value in schema:
            properties(value, found)
    return found


class McpContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_workspace_root_and_output_parent_are_refused_plainly(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "workspace"
            root.mkdir()
            (root / "asset.glb").write_bytes(textured_cubes())
            args = {"source": "asset.glb", "directory": "review"}
            async with Session("workspace", d) as session:
                relative = await session.call_tool("godot_review", args)
            self.assertTrue(relative.is_error)
            self.assertIn("absolute", relative.content[0].text)
            self.assertFalse((root / "review").exists())
            async with Session(root, d, **missing_tools()) as session:
                orphan = await session.call_tool(
                    "godot_inspect", {**args, "directory": "missing/inspection"}
                )
            self.assertTrue(orphan.is_error)
            self.assertEqual(orphan.structured_content["error"]["outcome"], "rejected")
            self.assertNotIn(d, orphan.content[0].text)

    async def test_three_tools_with_described_strict_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            async with Session(d) as session:
                tools = {t.name: t for t in (await session.list_tools()).tools}
        self.assertEqual(set(tools), TOOLS)
        for name, tool in tools.items():
            self.assertFalse(tool.input_schema.get("additionalProperties", True), name)
            for prop, schemas in properties(tool.input_schema).items():
                for schema in schemas:
                    text = schema.get("description", "")
                    self.assertTrue(text, f"{name}.{prop}")
                    self.assertLessEqual(len(text), 120, f"{name}.{prop}")
            hints = tool.annotations
            self.assertEqual(hints.read_only_hint, name == "godot_status")
            self.assertEqual(bool(hints.idempotent_hint), name == "godot_status")
            self.assertFalse(hints.destructive_hint)
            self.assertFalse(hints.open_world_hint)
        for name, fields in (
            ("godot_status", {"tools", "output"}),
            ("godot_inspect", {"scene", "motion", "budget", "changes", "reports"}),
            ("godot_review", {"images", "scene", "bundle", "receipt"}),
        ):
            schema = tools[name].output_schema or {}
            self.assertLessEqual(fields, set(schema.get("properties", {})), name)

    async def test_invalid_requests_are_rejected_without_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "asset.glb").write_bytes(textured_cubes())
            base = {"source": "asset.glb", "directory": "bad"}
            async with Session(root, **missing_tools()) as session:
                for name, args in (
                    ("godot_status", {"surprise": True}),
                    ("godot_inspect", {**base, "surprise": True}),
                    ("godot_inspect", {}),
                    ("godot_inspect", {**base, "budget": {"triangles": -1}}),
                    ("godot_inspect", {**base, "budget": {"profile": "console"}}),
                    ("godot_inspect", {**base, "detail": "everything"}),
                    (
                        "godot_inspect",
                        {
                            **base,
                            "motion": {"animation": "a", "normalized_times": [0, 0]},
                        },
                    ),
                    ("godot_inspect", {**base, "source": "../outside.glb"}),
                    ("godot_inspect", base),
                    ("godot_review", {}),
                    ("godot_review", {**base, "views": ["top"]}),
                    ("godot_review", {**base, "views": ["front", "front"]}),
                    (
                        "godot_review",
                        {**base, "pose": {"animation": "a", "times": [True]}},
                    ),
                    ("godot_review", {**base, "lighting": "night"}),
                    ("godot_review", base),
                ):
                    result = await session.call_tool(name, args)
                    self.assertTrue(result.is_error, (name, args))
                    self.assertFalse(result.structured_content["error"]["retry_safe"])
                status = await session.call_tool("godot_status", {})
            self.assertFalse(status.is_error)
            tools = status.structured_content["tools"]
            self.assertEqual(set(tools), set(config.REVIEW_TOOLS))
            self.assertFalse(tools[config.GODOT]["found"])
            self.assertTrue(tools[config.GODOT]["fix"])
            self.assertFalse((root / "bad").exists())

    async def test_status_reports_a_blocked_review_as_pending(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "asset.glb").write_bytes(textured_cubes())
            tool = root / "tool"
            tool.write_text("tool")
            review.seal(root, "asset.glb", "review")
            (root / "review" / review.MARKER).write_text(
                json.dumps({"kind": "capture_pending"})
            )
            tools = dict.fromkeys(config.REVIEW_TOOLS, str(tool))
            async with Session(root, **tools) as session:
                status = await session.call_tool(
                    "godot_status", {"directory": "review"}
                )
                blocked = await session.call_tool(
                    "godot_review", {"source": "asset.glb", "directory": "review"}
                )
        self.assertEqual(status.structured_content["output"]["state"], "pending")
        self.assertEqual(status.structured_content["output"]["kind"], "godot-review")
        error = blocked.structured_content["error"]
        self.assertEqual(
            (error["code"], error["outcome"], error["next_action"]),
            ("CLEANUP_UNVERIFIED", "unknown", "godot_status"),
        )


@unittest.skipUnless(
    all(config.status()[name]["found"] for name in config.REVIEW_TOOLS),
    "Godot, its Web template, Chrome and Node are not all installed",
)
class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupted_review_resumes_and_returns_three_pictures(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "asset.glb").write_bytes(textured_cubes(2))
            request = {
                "source": "asset.glb",
                "directory": "review",
                "views": ["front", "three-quarter", "side"],
            }
            review.seal(root, **request)
            (root / "review" / "review.json").unlink()
            async with Session(root) as session:
                interrupted = await session.call_tool(
                    "godot_status", {"directory": "review"}
                )
                self.assertEqual(
                    interrupted.structured_content["output"]["state"], "incomplete"
                )
                result = await session.call_tool("godot_review", request)
                status = await session.call_tool(
                    "godot_status", {"directory": "review"}
                )
            self.assertFalse(result.is_error, result.content[0].text)
            text, *pictures = result.content
            self.assertEqual(json.loads(text.text), result.structured_content)
            self.assertEqual([p.mime_type for p in pictures], ["image/png"] * 3)
            self.assertEqual(len({p.data for p in pictures}), 3)
            images = result.structured_content["images"]
            self.assertEqual(
                [i["view"] for i in images], ["front", "three-quarter", "side"]
            )
            for image in images:
                self.assertEqual((root / image["image"]).read_bytes()[:4], b"\x89PNG")
            self.assertEqual(result.structured_content["scene"]["textured_surfaces"], 2)
            self.assertEqual(status.structured_content["output"]["state"], "complete")
