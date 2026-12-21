# Changelog

## 0.3.0 - 2026-12-21

### Changed

- Three tools replace six. `godot_inspect` replaces `godot_asset_inspect` and `godot_motion_inspect`; `godot_review` replaces `godot_review_prepare`, `godot_review_capture` and `godot_review_inspect`; `godot_status` with a `directory` checks any earlier output.
- `godot_review` renders and returns its pictures in one call, and the same call continues an interrupted review.
- Results hold workspace-relative paths and summaries; an inspection summary stays under 16,000 characters and counts what it leaves out. `detail: "full"` returns the complete reports, which are always saved.
- A Godot error fails the call at once with Godot's message, also when Godot exits normally, and the capture stops as soon as the scene reports one.
- `player` is needed only when the scene has more than one AnimationPlayer.
- Motion `qa` covers every node and bone. Samples list at most 256 nodes and bones with totals and truncation flags, or only the bones named in `bones`.
- Skinned bounds over a clip use an even subset of frames on dense meshes, reported as `extent_frames`.
- Rigged and animated GLBs render in their imported rest pose when no `pose` is given.
- Tools are also found as `godot4`, `chromium-browser`, `google-chrome`, `google-chrome-stable` and `nodejs` on `PATH`.
- Requires `cavi-mcp-core[media]>=0.1.8`.

### Added

- `godot_review` takes 1–3 `views` and a `pose` with 1–9 `times`, up to nine images per call.
- `godot_inspect` takes `baseline`, an earlier inspection, and reports the metrics, bounds, meshes, materials and clips that changed.
- `budget.profile`: `mobile`, `desktop`, `scene-item` or `banner` limits from the Khronos 3D Commerce Publishing Guidelines 1.0.
- Embedded WebP and KTX2 images through `EXT_texture_webp` and `KHR_texture_basisu`.
- `godot_status` lists each tool's path and version, or how to install it.
- Surfaces without normals, vertex colors or a material render in clay shading, counted as `clay_surfaces`.

### Removed

- The `view` and `all_views` review arguments, `cleanup_pending`, `geometry_preview_surfaces`, and the motion `linear_proof` and `angular_proof` fields.

## 0.2.0 - 2026-11-22

### Added

- Every MCP tool declares a result schema.
- Interactive pose reviews open paused at the requested time and provide playback, scrubbing and reset controls.
- Static reviews accept a reference camera frame and can capture front, three-quarter and side views in one session.
- Static reviews support geometry-only and vertex-colored drafts.
- Inspection reports `qa` metrics for the whole scene: triangles, vertices, zero-area triangles, UV0 outside 0–1, materials, textures and their RGBA8 size, non-power-of-two textures, bone weights, blend shapes, mirrored and non-uniformly scaled meshes, animation keys and rest-pose bounds; surfaces and clips record their zero-area triangles, UV0 range and keys.
- `godot_asset_inspect` takes a `budget` of upper limits on those metrics, draw calls, bones and the base offset from the scene origin, and records each check in the result and receipt.
- Motion reports `qa` from 30 fps sampling of the whole clip: the loop seam between the first and last frame, the fastest node or bone movement and rotation, and root motion of top-level nodes and root bones.
- Motion samples each mesh's blend-shape weights and the CPU-skinned bounds of skinned meshes; the 30 fps scan reports the largest skinned-bounds size change from the rest pose and the largest blend-shape weight gap between the first and last frame.
- Inspection records each BaseMaterial3D's albedo, metallic, roughness, emission, emission energy, normal scale, transparency, cull and shading, each clip's loop mode and track-type counts, vertices whose skin weights are all zero or do not sum to 1, and the KHR_materials_* extensions Godot 4.7 does not map onto the imported material.
- `godot_review_prepare` takes `lighting`: `studio` (the default grey sky and key), `clay` (neutral shading that shows face normals), or `sun` (a directional light with a shadow on a ground plane that does not change the camera frame). Captured scene metadata records `lighting`.

### Changed

- Requires `cavi-mcp-core>=0.1.4`.
- Source and output paths follow MCP Core's workspace rules.
- Godot, Chromium, Node.js and the Web template are found where they are installed; `CAVI_GODOT_BIN`, `CAVI_GODOT_WEB_TEMPLATE`, `CAVI_CHROMIUM_BIN` and `CAVI_NODE_BIN` override them.
- The inspection receipt records `report_sha256` instead of the report, as the motion receipt does; inspection and motion refuse a run whose copied GLB or script changed.
- A capture's `request.json` records `camera_frame_evidence` for static views.
- The review camera distance fits the asset's bounding sphere to the field of view, with no minimum size, and the clip planes follow it; the three-quarter view is at 45°.
- Captured scene metadata records `camera_position` and `camera_clip`; the review scene prints its metadata when run outside a browser.
- The scale bar is the largest power of ten that fits the asset's bottom front edge instead of a fixed 1 m bar in front of it; `scale_bar` records its length and ends.
- Pose reviews frame skinned meshes by their vertices at the selected time instead of bone origins with padding.
- Inspection and motion reports give `units` as `metres`; motion reports replace `Godot scene units`.
- Inspection counts surface vertices, indices and UV sets without copying mesh arrays.
- The review scene lights the asset with a neutral grey sky for ambient light and reflections and uses AgX tonemapping; captured scene metadata records `renderer`.
- Capture caches the Web export for each review runtime, Godot editor and Web template. Each bundle loads its own `subject.glb` and `selection.json` with Godot's runtime glTF importer. The receipt records the export key and selection hash.

### Fixed

- Smooth metallic materials reflect the review sky instead of rendering black.
- Inspection reports full-precision numbers; clip durations were rounded to 15 digits and could exceed the clip's length.
- Malformed GLB JSON (a non-object document, NaN or non-object entries) is refused before any output is written.
- Pose and motion requests for a missing clip, a time past the clip end or a zero-length clip are refused before Godot runs.
- The Godot inspection report's shape, counts, truncation flags and references are checked before a receipt is written.
- Inspecting a captured review without tool configuration is refused instead of raising `KeyError`.
- Editing one review bundle no longer changes the cached Web export or other captures.

## 0.1.0 - 2026-11-16

### Added

- `godot_asset_inspect` reports scene nodes, mesh surfaces, materials, UV presence, skeletons and animation clips for a self-contained GLB 2.0 file up to 64 MiB.
- `godot_motion_inspect` samples node and skeleton transforms of one clip at 2–9 normalized times.
- `godot_review_prepare`, `godot_review_capture` and `godot_review_inspect` prepare a front, three-quarter or side view or a selected animation pose, capture it through a Godot Web export, and check source, tool and artifact hashes.
- `godot_status` reports whether each review dependency is configured without launching it.
- A release workflow that publishes `cavi-godot-mcp` to PyPI.
