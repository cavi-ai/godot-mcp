# Cavi Godot MCP

## Take it for a spin.

![A frog king on a turntable, inspected by an otter curator](https://cavi-ai.xyz/docs-assets/godot-mcp/548552de71068c5eee4fa51a580ecb80ac9b8afe/assets/godot-mcp-hero.png)

[![PyPI version](https://img.shields.io/pypi/v/cavi-godot-mcp)](https://pypi.org/project/cavi-godot-mcp/) [![PyPI weekly downloads](https://img.shields.io/pypi/dw/cavi-godot-mcp?label=PyPI%20downloads%2Fweek)](https://pypistats.org/packages/cavi-godot-mcp) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

See your GLB as Godot imports it. Cavi Godot MCP lets your assistant measure meshes, materials, skeletons and animation clips, compare two versions, check them against a budget, and render views it shows you in the reply.

Try asking:

> Inspect my GLB in Godot. What meshes, materials and animation clips did it import? Then show me front, three-quarter and side views.

## Set up

Use macOS or Linux, Python 3.15 or newer, [uv](https://docs.astral.sh/uv/), a stable Godot editor and an existing workspace. Install the server:

```sh
uv tool install cavi-godot-mcp
```

Update an existing installation with `uv tool upgrade cavi-godot-mcp`.

Configure your MCP client with the executable and the absolute workspace path:

```json
{
  "mcpServers": {
    "godot": {
      "command": "cavi-godot-mcp",
      "env": {
        "CAVI_GAME_ART_WORKSPACE": "/absolute/path/to/workspace"
      }
    }
  }
}
```

If the client cannot find the command, use the absolute path to `cavi-godot-mcp` in the directory printed by `uv tool dir --bin`.

Inspection needs the Godot editor. Reviews also need Chrome or Chromium with WebGL 2 support, Node.js 22 or newer and the editor's matching single-threaded Web export template (`web_nothreads_release.zip`). Install the export templates from the Godot editor.

The server looks for `/Applications/Godot.app`, `/Applications/Google Chrome.app` and `/opt/homebrew/bin/node`, then checks `PATH` for `godot` or `godot4`, `chromium`, `chromium-browser`, `google-chrome` or `google-chrome-stable`, and `node` or `nodejs`. To choose specific files, set `CAVI_GODOT_BIN`, `CAVI_GODOT_WEB_TEMPLATE`, `CAVI_CHROMIUM_BIN` or `CAVI_NODE_BIN` to their absolute paths. `godot_status` lists each tool's path and version, or how to install it.

## Review your asset

- `godot_inspect` measures a self-contained GLB as Godot imports it: scene nodes, mesh surfaces, materials, UV presence, skeletons, clips, and the material extensions Godot drops. Add `motion` to sample one clip, `budget` to check limits, or `baseline` to compare with an earlier inspection.
- `godot_review` renders the GLB from up to three views and at up to nine pose times, nine images per call, and returns the pictures in its reply. Texture-free, vertex-colored and rigged drafts render too.
- `godot_status` checks the installed tools, or verifies an earlier output and says whether it is complete, can be resumed, failed with Godot's error, or may still be running.
- Serve a review's bundle locally to orbit and zoom; press R to reset the camera. A white bar on the asset's bottom front edge is the largest power of ten that fits it, such as 1 cm or 1 m, and the label names its length. Pose reviews open paused at the first requested time. Play or pause the clip, scrub the timeline, or select Reset pose.

<details>
<summary>Operations, limits and recovery</summary>

Every tool takes workspace-relative paths. `godot_inspect` and `godot_review` take a `source` GLB 2.0 file of up to 64 MiB with embedded buffers and images; images may be PNG, JPEG, WebP (`EXT_texture_webp`) or KTX2 (`KHR_texture_basisu`). Each call writes to a new `directory`, except that `godot_review` with the same source and request continues the review already in that directory.

`godot_inspect` returns a summary: totals, truncation flags, the `qa` metrics, meshes with their surfaces, triangles and materials, material names, clips and dropped material extensions. A long summary drops the end of its longest lists and counts what it dropped in `omitted`. `detail: "full"` returns the complete reports; `report.json` and `motion.json` are always saved in the directory. Mesh bounds describe the imported rest pose. The `qa` section counts every drawn mesh instance: triangles, vertices, zero-area triangles (under 1e-12 m²), surfaces with UV0 outside 0–1, unique materials and textures, texture memory as uncompressed RGBA8 with mipmaps, the largest texture side, non-power-of-two textures, bone weights per vertex (4 or 8), vertices with all skin weights zero, vertices whose weights do not sum to 1, the most blend shapes on one mesh, mirrored and non-uniformly scaled meshes, animation keys after Godot's import resampling, and the scene's rest-pose bounds. Each BaseMaterial3D records albedo, metallic, roughness, emission, emission energy, normal scale, transparency, cull and shading; each clip records loop mode and track-type counts. The report lists KHR_materials_* extensions Godot 4.7 and 4.8 do not map onto the imported material (clearcoat, transmission, volume, iridescence, sheen, anisotropy, specular, variants, and the rest outside unlit, emissive strength, and specular-glossiness).

`budget` sets upper limits on any `qa` count, `draw_calls` (surfaces), `bones`, or `base_offset`, the distance in metres from the scene origin to the bottom centre of the bounds. `profile` starts from the Khronos 3D Commerce Publishing Guidelines 1.0 targets, and limits you give replace the profile's:

| Profile | Triangles | Draw calls | Texture side |
|---|---|---|---|
| `mobile` | 150,000 | 500 | 2048 |
| `desktop` | 250,000 | 800 | 2048 |
| `scene-item` | 40,000 | 50 | 1024 |
| `banner` | 30,000 | 100 | 512 |

The result records each limit, its value and whether every limit is met. `baseline` names an earlier `godot_inspect` directory; `changes` lists the metrics and bounds that differ and the meshes, materials and clips added, removed or changed.

`motion` takes a clip `animation` and 2–9 strictly increasing `normalized_times` between 0 and 1. `player` is needed only when the scene has more than one AnimationPlayer. Each sample records node and skeleton transforms, each mesh's blend-shape weights and the CPU-skinned bounds of skinned meshes. Samples list at most 256 nodes and 256 bones with totals and truncation flags; `bones` lists only the bones you name. The `qa` section samples the whole clip at 30 frames per second or finer, up to 1,801 frames, and covers every node and bone: the largest position and rotation difference between the first and last frame (`loop_seam`), the fastest world-space movement and local rotation with its node or bone, the world displacement of top-level nodes and root bones (`root_motion`), the largest change in skinned bounds size from the rest pose, and the largest blend-shape weight gap between the first and last frame. On dense skinned meshes the bounds use an evenly spaced subset of frames, always including the last; `extent_frames` says how many.

`godot_review` takes `views` (`front`, `three-quarter` or `side`; `three-quarter` by default) and an optional `pose` with a clip `animation` and 1–9 `times` in seconds. Every view is rendered at each time with one camera, framed on the skinned bounds over all requested times. Without a pose, rigged assets render in their imported rest pose. The three-quarter view is 45° between front and side, and the camera distance fits the bounding sphere to the 45° field of view at any size. Surfaces without normals, vertex colors or a material of their own render in neutral clay shading, counted in `scene.clay_surfaces`. `lighting` is `studio` (a neutral grey sky that metals reflect, and a key light), `clay` (neutral shading that shows face normals) or `sun` (a directional light with a shadow on a ground plane that does not change the camera frame). Captures use AgX tonemapping; `scene.renderer` records Godot's rendering method, driver and adapter. For matched comparisons, review the larger asset first and pass its `scene.camera_frame` as `framing` for the other. The reply shows each picture at most 960 pixels on its long side, or 512 when there are more than three; the PNGs in the bundle keep the full size.

To open the interactive view, serve the result's `bundle`:

```sh
python3 -m http.server --bind 127.0.0.1 --directory <workspace>/<bundle>
```

Stop the server after review. Reviews use Godot's Web export, Compatibility renderer and WebGL 2. The workspace's `.godot-review-runtime` directory caches the export by review runtime, Godot editor and Web template. Each bundle has its own export files, `subject.glb` and `selection.json`, so you can serve the bundle on its own. The scene loads the GLB with the same runtime glTF importer used for inspection.

When Godot reports an error, such as a missing clip or player, the call fails at once with Godot's message and the directory keeps the process logs. Use `godot_status` with the directory after any unknown outcome. A review interrupted between native operations reports `incomplete`; call `godot_review` again with the same arguments to continue it. `pending` means native cleanup could not be verified, and the directory refuses another capture. Verification compares the source, server and tool files with their recorded hashes. After upgrading the server or the tools, review into a new directory.

</details>

## Security

The server runs locally over MCP stdio. Report security concerns privately using the [security policy](https://cavi-ai.xyz/security/).

## License

MIT. See [LICENSE](LICENSE).
