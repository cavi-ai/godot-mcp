extends Node3D
const SELECTION_FILE = "selection.json"
const VIEW_YAW = {"front": 0.0, "three-quarter": PI / 4, "side": PI / 2}
const PITCH = 0.3
const FOV = 45.0
const BONES_LISTED = 256
const Pose = preload("res://pose.gd")
const CLAY = """shader_type spatial;
render_mode specular_disabled;
void fragment() {
 vec3 face = cross(dFdx(VERTEX), dFdy(VERTEX));
 float magnitude = length(face);
 if (magnitude > 0.0) {
  face /= magnitude;
  NORMAL = dot(face, VIEW) < 0.0 ? -face : face;
 } else {
  NORMAL = VIEW;
 }
 ALBEDO = vec3(0.55);
 ROUGHNESS = 1.0;
}"""
var view := "three-quarter"
var camera: Camera3D
var center: Vector3
var distance := 1.0
var yaw: float = VIEW_YAW[view]
var pitch := PITCH
var initial_distance: float
var dragging := false
var pose_player: AnimationPlayer
var pose_player_path := ""
var pose_nodes := []
var pose_bones := []
var frames := []
var pose_animation := ""
var initial_pose_time := 0.0
var pose_duration := 0.0
var play_button: Button
var pose_slider: HSlider
var pose_time_label: Label
var playback_elapsed := 0.0
var frame_callback
var camera_fit = null

# The exported runtime is shared by every review: each bundle serves its own subject
# and selection next to it, and headless runs read them from the project.
func fetch(name: String) -> PackedByteArray:
 if not OS.has_feature("web"):
  return FileAccess.get_file_as_bytes("res://" + name)
 var request = HTTPRequest.new()
 add_child(request)
 var url = str(JavaScriptBridge.eval("new URL(" + JSON.stringify(name) + ", window.location.href).href"))
 var result = [HTTPRequest.RESULT_CANT_CONNECT, 0, PackedStringArray(), PackedByteArray()]
 if request.request(url) == OK:
  result = await request.request_completed
 request.queue_free()
 if result[0] != HTTPRequest.RESULT_SUCCESS or result[1] != 200:
  return PackedByteArray()
 return result[3]

# Godot's own reason reaches the capture client, which otherwise only sees a missing signal.
func fail(message: String) -> void:
 push_error(message)
 if OS.has_feature("web"):
  JavaScriptBridge.eval("window.godotReviewError = " + JSON.stringify(message))
 else:
  print("godot-review-error ", JSON.stringify(message))

func _ready():
 var choice = JSON.parse_string((await fetch(SELECTION_FILE)).get_string_from_utf8())
 if not choice is Dictionary or not choice.get("frames") is Array or choice.frames.is_empty():
  fail("Invalid review selection")
  return
 frames = choice.frames
 for frame in frames:
  if not VIEW_YAW.has(frame.get("view")):
   fail("Invalid review view")
   return
 view = frames[0].view
 yaw = VIEW_YAW[view]
 var lighting = choice.get("lighting")
 if lighting != "studio" and lighting != "clay" and lighting != "sun":
  fail("Invalid review lighting")
  return
 var source = await fetch("subject.glb")
 var document = GLTFDocument.new()
 var state = GLTFState.new()
 if source.is_empty() or document.append_from_buffer(source, "", state) != OK:
  fail("Subject GLB could not be loaded")
  return
 var model = document.generate_scene(state)
 if model == null:
  fail("Subject scene could not be generated")
  return
 model.name = "subject"
 add_child(model)
 if choice.get("pose") != null:
  var problem = select_pose(model, choice.pose)
  if problem != "":
   fail(problem)
   return
 var meshes: Array[MeshInstance3D] = []
 collect_meshes(model, meshes)
 if meshes.is_empty():
  fail("No mesh instances")
  return
 var clay_surfaces = shade(meshes, lighting == "clay")
 var bounds = subject_bounds(meshes)
 center = bounds.get_center()
 if bounds.size.length() == 0.0:
  fail("Subject has no extent")
  return
 distance = fit_distance(bounds.size.length() / 2)
 if choice.get("framing") != null:
  var frame = choice.framing
  center = Vector3(frame.center[0], frame.center[1], frame.center[2])
  distance = float(frame.distance)
  camera_fit = null
 initial_distance = distance
 camera = Camera3D.new()
 add_child(camera)
 camera.fov = FOV
 camera.current = true
 update_camera()
 var key = DirectionalLight3D.new()
 add_child(key)
 key.rotation_degrees = Vector3(-45, -35, 0)
 key.light_energy = 1.4
 if lighting == "sun":
  key.shadow_enabled = true
  key.directional_shadow_max_distance = distance * 4.0
 # A neutral grey sky lights the subject and gives metals something to reflect;
 # the visible background stays a flat colour.
 var sky_material = ProceduralSkyMaterial.new()
 sky_material.sky_top_color = Color(0.62, 0.63, 0.65)
 sky_material.sky_horizon_color = Color(0.78, 0.78, 0.78)
 sky_material.ground_horizon_color = Color(0.45, 0.45, 0.45)
 sky_material.ground_bottom_color = Color(0.18, 0.18, 0.18)
 var sky = Sky.new()
 sky.sky_material = sky_material
 var env = WorldEnvironment.new()
 env.environment = Environment.new()
 env.environment.sky = sky
 env.environment.background_mode = Environment.BG_COLOR
 env.environment.background_color = Color(0.12, 0.13, 0.15)
 env.environment.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
 env.environment.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
 env.environment.tonemap_mode = Environment.TONE_MAPPER_AGX
 if lighting == "sun":
  env.environment.ambient_light_energy = 0.25
 add_child(env)
 # The bar is the largest power of ten that fits along the bottom front edge of the bounds.
 var axis = Vector3.AXIS_X if bounds.size.x >= bounds.size.z else Vector3.AXIS_Z
 if bounds.size[axis] == 0.0:
  axis = Vector3.AXIS_Y
 var bar_length = pow(10.0, floor(log(bounds.size[axis]) / log(10.0) + 1e-9))
 var bar_start = Vector3(bounds.position.x, bounds.position.y, bounds.end.z)
 if axis == Vector3.AXIS_Z:
  bar_start = Vector3(bounds.end.x, bounds.position.y, bounds.position.z)
 var bar_end = bar_start
 bar_end[axis] += bar_length
 var bar = BoxMesh.new()
 bar.size = Vector3.ONE * bar_length * 0.025
 bar.size[axis] = bar_length
 var ruler = MeshInstance3D.new()
 ruler.mesh = bar
 add_child(ruler)
 ruler.position = (bar_start + bar_end) / 2
 if lighting == "sun":
  var span = bounds.size[bounds.size.max_axis_index()]
  var ground_mesh = PlaneMesh.new()
  ground_mesh.size = Vector2(span * 6.0, span * 6.0)
  var ground = MeshInstance3D.new()
  ground.name = "ground"
  ground.mesh = ground_mesh
  ground.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
  var ground_material = StandardMaterial3D.new()
  ground_material.albedo_color = Color(0.45, 0.45, 0.45)
  ground_material.roughness = 1.0
  ground.material_override = ground_material
  add_child(ground)
  var footprint = bounds.get_center()
  ground.position = Vector3(footprint.x, bounds.position.y, footprint.z)
 var surfaces = 0
 var textures = 0
 var materials = []
 for m in meshes:
  surfaces += m.mesh.get_surface_count()
  for i in range(m.mesh.get_surface_count()):
   var mat = m.get_active_material(i)
   var texture_path = ""
   if mat is BaseMaterial3D and mat.albedo_texture:
    textures += 1
    texture_path = mat.albedo_texture.resource_path
   materials.append({"node": str(m.get_path()), "surface": i,
    "material": mat.resource_name if mat else "", "albedo_texture": texture_path})
 var metadata = {"mesh_nodes": meshes.size(), "material_surfaces": surfaces, "textured_surfaces": textures, "materials": materials,
  "bounds_origin": [bounds.position.x, bounds.position.y, bounds.position.z],
  "bounds_size": [bounds.size.x, bounds.size.y, bounds.size.z], "units": "metres",
  "godot_version": Engine.get_version_info(), "lighting": lighting}
 metadata["camera_frame"] = {"center": vector(center), "distance": camera.global_position.distance_to(center)}
 metadata["clay_surfaces"] = clay_surfaces
 if pose_player != null:
  metadata["clip"] = {"player": pose_player_path, "animation": pose_animation, "duration": pose_duration}
 if camera_fit != null:
  metadata["camera_fit"] = camera_fit
 metadata["renderer"] = {"method": RenderingServer.get_current_rendering_method(),
  "driver": RenderingServer.get_current_rendering_driver_name(), "adapter": RenderingServer.get_video_adapter_name()}
 metadata["camera_clip"] = [camera.near, camera.far]
 metadata["scale_bar"] = {"length": bar_length, "start": vector(bar_start), "end": vector(bar_end)}
 var label = Label.new()
 label.text = "Drag to orbit · Scroll to zoom · R to reset | white bar = " + length_text(bar_length)
 var hud = CanvasLayer.new()
 add_child(hud)
 hud.add_child(label)
 if pose_player != null:
  create_playback_controls(hud)
  update_playback_controls()
  publish_playback()
 await get_tree().process_frame
 await get_tree().process_frame
 if OS.has_feature("web"):
  frame_callback = JavaScriptBridge.create_callback(select_capture_frame)
  JavaScriptBridge.get_interface("window").godotReviewShow = frame_callback
  JavaScriptBridge.eval("window.godotReviewReady = " + JSON.stringify(metadata, "", true, true))
 else:
  print("godot-review-ready ", JSON.stringify(metadata, "", true, true))
  for index in frames.size():
   print("godot-review-frame ", JSON.stringify(show_frame(index), "", true, true))

# Chooses the clip and moves the subject to the first requested time; returns what is wrong.
func select_pose(model: Node, selected: Dictionary) -> String:
 var chosen = Pose.choose_clip(model, selected.get("player"), selected.animation)
 if chosen.has("error"):
  return chosen.error
 pose_player = chosen.player
 pose_player_path = chosen.path
 pose_animation = selected.animation
 pose_duration = pose_player.get_animation(pose_animation).length
 for seconds in selected.times:
  if seconds > pose_duration:
   return "Pose time %s is after the end of the clip at %s seconds" % [seconds, pose_duration]
 pose_player.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
 collect_baselines(model, pose_nodes, pose_bones)
 initial_pose_time = float(selected.times[0])
 pose_at(initial_pose_time)
 return ""

func pose_at(seconds: float) -> void:
 Pose.apply_pose(pose_player, pose_animation, seconds, pose_nodes, pose_bones)
 pose_player.pause()

# The bounds of the subject over every requested pose, so each picture shares one camera.
func subject_bounds(meshes: Array[MeshInstance3D]) -> AABB:
 var surfaces = {}
 for mesh in meshes:
  if mesh.skin != null:
   surfaces[mesh] = Pose.skinned_surfaces(mesh)
 var times = [null]
 if pose_player != null:
  times = []
  for frame in frames:
   if not times.has(frame.time_seconds):
    times.append(frame.time_seconds)
 var bounds: AABB
 var first = true
 for seconds in times:
  if seconds != null:
   pose_at(float(seconds))
  for mesh in meshes:
   var local = Pose.skinned_aabb(mesh, surfaces[mesh]) if surfaces.has(mesh) else mesh.get_aabb()
   var box = mesh.global_transform * local
   bounds = box if first else bounds.merge(box)
   first = false
 if times.size() > 1:
  pose_at(initial_pose_time)
 return bounds

# Draws every surface, or only those with nothing to light them, in neutral clay.
func shade(meshes: Array[MeshInstance3D], everything: bool) -> int:
 var clay = ShaderMaterial.new()
 clay.shader = Shader.new()
 clay.shader.code = CLAY
 var count = 0
 for mesh in meshes:
  for surface in range(mesh.mesh.get_surface_count()):
   if everything or unlit(mesh, surface):
    mesh.set_surface_override_material(surface, clay)
    count += 1
    continue
   if not mesh.mesh is ArrayMesh:
    continue
   var material := mesh.get_active_material(surface) as BaseMaterial3D
   var has_color: bool = (mesh.mesh.surface_get_format(surface) & Mesh.ARRAY_FORMAT_COLOR) != 0
   # Imported drafts may have vertex colors without the material flag.
   if has_color and material != null and not material.vertex_color_use_as_albedo and material.albedo_texture == null:
    var adjusted := material.duplicate() as BaseMaterial3D
    adjusted.vertex_color_use_as_albedo = true
    mesh.set_surface_override_material(surface, adjusted)
 return count

# A triangle surface without normals, vertex colors or a material of its own.
func unlit(mesh: MeshInstance3D, surface: int) -> bool:
 if not mesh.mesh is ArrayMesh or mesh.mesh.surface_get_primitive_type(surface) != Mesh.PRIMITIVE_TRIANGLES:
  return false
 if mesh.mesh.surface_get_format(surface) & (Mesh.ARRAY_FORMAT_NORMAL | Mesh.ARRAY_FORMAT_COLOR):
  return false
 var material = mesh.get_active_material(surface)
 if material == null:
  return true
 return material is BaseMaterial3D and material.resource_name == "" and material.albedo_texture == null and material.albedo_color == Color.WHITE

# Moves the camera and the pose to one requested picture and describes it.
func show_frame(index: int) -> Dictionary:
 var frame = frames[index]
 yaw = VIEW_YAW[frame.view]
 pitch = PITCH
 distance = initial_distance
 update_camera()
 var state = {"name": frame.name, "view": frame.view, "camera_position": vector(camera.global_position)}
 if pose_player != null:
  pose_at(float(frame.time_seconds))
  update_playback_controls()
  publish_playback()
  var bones = []
  var total = collect_pose(get_node("subject"), "", bones)
  state["pose"] = {"player": pose_player_path, "animation": str(pose_player.assigned_animation),
   "time_seconds": pose_player.current_animation_position, "duration": pose_duration,
   "bone_count": total, "bones": bones}
 return state

func fit_distance(radius: float) -> float:
 # The bounding sphere touches the narrower of the vertical and horizontal fields of view.
 var size = get_viewport().get_visible_rect().size
 camera_fit = {"fov": FOV, "viewport": [size.x, size.y], "radius": radius}
 var half_vertical = deg_to_rad(FOV) / 2
 var half_horizontal = atan(tan(half_vertical) * size.x / size.y)
 return radius / sin(min(half_vertical, half_horizontal))

func length_text(length: float) -> String:
 if length >= 1.0:
  return "%d m" % roundi(length)
 if length >= 0.01:
  return "%d cm" % roundi(length * 100)
 if length >= 0.001:
  return "%d mm" % roundi(length * 1000)
 return "%s m" % length

func select_capture_frame(args: Array):
 var index = int(args[0])
 var state = show_frame(index)
 await RenderingServer.frame_post_draw
 await RenderingServer.frame_post_draw
 JavaScriptBridge.eval("window.godotReviewFrame = " + JSON.stringify(state, "", true, true))

func create_playback_controls(hud: CanvasLayer):
 var controls = HBoxContainer.new()
 hud.add_child(controls)
 controls.set_anchors_and_offsets_preset(Control.PRESET_TOP_WIDE)
 controls.offset_top = 28
 controls.offset_bottom = 68
 controls.offset_left = 8
 controls.offset_right = -8
 play_button = Button.new()
 play_button.custom_minimum_size.x = 72
 play_button.pressed.connect(toggle_playback)
 controls.add_child(play_button)
 pose_slider = HSlider.new()
 pose_slider.min_value = 0.0
 pose_slider.max_value = pose_duration
 pose_slider.step = 0.0
 pose_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
 pose_slider.value_changed.connect(seek_pose)
 controls.add_child(pose_slider)
 pose_time_label = Label.new()
 controls.add_child(pose_time_label)
 var reset_button = Button.new()
 reset_button.text = "Reset pose"
 reset_button.pressed.connect(reset_pose)
 controls.add_child(reset_button)

func toggle_playback():
 if pose_player.is_playing():
  pose_player.pause()
 else:
  pose_player.play(pose_animation)
 update_playback_controls()
 publish_playback()

func seek_pose(seconds: float):
 pose_player.pause()
 pose_player.seek(seconds, true, true)
 update_playback_controls()
 publish_playback()

func reset_pose():
 seek_pose(initial_pose_time)

func update_playback_controls():
 play_button.text = "Pause" if pose_player.is_playing() else "Play"
 pose_slider.set_value_no_signal(pose_player.current_animation_position)
 pose_time_label.text = "%.2f / %.2f s" % [pose_player.current_animation_position, pose_duration]

func publish_playback():
 if OS.has_feature("web"):
  var state = {"player": pose_player_path, "animation": str(pose_player.assigned_animation),
   "time_seconds": pose_player.current_animation_position, "duration": pose_duration,
   "is_playing": pose_player.is_playing()}
  JavaScriptBridge.eval("window.godotReviewPlayback = " + JSON.stringify(state, "", true, true))
 playback_elapsed = 0.0

func _process(delta: float):
 if pose_player != null and pose_player.is_playing():
  pose_player.advance(delta)
  update_playback_controls()
  playback_elapsed += delta
  if playback_elapsed >= 0.2 or not pose_player.is_playing():
   publish_playback()

func vector(v: Vector3) -> Array:
 return [v.x, v.y, v.z]

func collect_baselines(node: Node, nodes: Array, bones: Array) -> void:
 if node is Node3D:
  nodes.append({"node": node, "baseline": node.transform})
 if node is Skeleton3D:
  for i in node.get_bone_count():
   bones.append({"node": node, "index": i, "baseline": node.get_bone_pose(i)})
 for child in node.get_children():
  collect_baselines(child, nodes, bones)

# Lists the first bones in world space and returns how many the subject has.
func collect_pose(node: Node, parent_path: String, bones: Array) -> int:
 var path = parent_path + "/" + str(node.name)
 var total = 0
 if node is Skeleton3D:
  node.force_update_all_bone_transforms()
  total = node.get_bone_count()
  for i in mini(total, BONES_LISTED - bones.size()):
   var t = node.global_transform * node.get_bone_global_pose(i)
   bones.append({"skeleton": path, "index": i, "name": node.get_bone_name(i),
    "origin": vector(t.origin), "basis": [vector(t.basis.x), vector(t.basis.y), vector(t.basis.z)]})
 for child in node.get_children():
  total += collect_pose(child, path, bones)
 return total

func collect_meshes(node: Node, meshes: Array[MeshInstance3D]):
 if node is MeshInstance3D and node.mesh:
  meshes.append(node)
 for child in node.get_children():
  collect_meshes(child, meshes)

func update_camera():
 camera.position = center + Vector3(sin(yaw)*cos(pitch), sin(pitch), cos(yaw)*cos(pitch)) * distance
 camera.look_at(center)
 camera.near = distance / 100.0
 camera.far = distance * 100.0

func _unhandled_input(event):
 if event is InputEventMouseButton:
  if event.button_index == MOUSE_BUTTON_LEFT:
   dragging = event.pressed
  if event.pressed and event.button_index == MOUSE_BUTTON_WHEEL_UP:
   distance = max(distance * 0.9, initial_distance * 0.05)
   update_camera()
  if event.pressed and event.button_index == MOUSE_BUTTON_WHEEL_DOWN:
   distance *= 1.1
   update_camera()
 if event is InputEventMouseMotion and dragging and event.button_mask & MOUSE_BUTTON_MASK_LEFT:
  yaw -= event.relative.x * 0.01
  pitch = clamp(pitch + event.relative.y * 0.01, -1.3, 1.3)
  update_camera()

 if event is InputEventKey and event.pressed and event.keycode == KEY_R:
  yaw = VIEW_YAW[view]
  pitch = PITCH
  distance = initial_distance
  update_camera()
