import json
import tempfile
import unittest
from pathlib import Path

from test_support import glb, ktx2, raw_glb, textured_cubes, webp

from godot_mcp import glb as documents


class DocumentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "asset.glb"

    def test_malformed_chunks_are_refused_and_valid_documents_returned(self):
        valid = {
            "asset": {"version": "2.0"},
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "buffers": [{"byteLength": 36}],
        }
        self.path.write_bytes(raw_glb(json.dumps(valid).encode()))
        self.assertEqual(documents.read(self.path), valid)
        for document in (b"[]", b"{", json.dumps({**valid, "buffers": [1]}).encode()):
            self.path.write_bytes(raw_glb(document))
            with self.subTest(document=document), self.assertRaises(ValueError):
                documents.read(self.path)

    def test_rigged_untextured_input_is_accepted(self):
        self.path.write_bytes(
            glb(
                {
                    "skins": [{}],
                    "animations": [{}],
                    "images": [],
                    "textures": [],
                    "materials": [],
                }
            )
        )
        documents.read(self.path)

    def test_external_buffer_or_image_is_rejected(self):
        for extra in (
            {"buffers": [{"byteLength": 1, "uri": "outside.bin"}]},
            {"images": [{"uri": "outside.png"}]},
        ):
            self.path.write_bytes(glb(extra))
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                documents.read(self.path)

    def test_webp_and_ktx2_texture_sources_are_accepted(self):
        for image in (
            ("image/webp", webp(), "EXT_texture_webp"),
            ("image/ktx2", ktx2(), "KHR_texture_basisu"),
        ):
            self.path.write_bytes(textured_cubes(image=image))
            with self.subTest(mime=image[0]):
                documents.read(self.path)

    def test_unknown_image_types_and_sources_are_rejected(self):
        for extra in (
            {"images": [{"bufferView": 1, "mimeType": "image/gif"}]},
            {"textures": [{"extensions": {"EXT_texture_webp": {"source": 3}}}]},
            {"textures": [{"extensions": {"KHR_texture_basisu": {}}}]},
            {"textures": [{}]},
        ):
            self.path.write_bytes(glb(extra))
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                documents.read(self.path)
