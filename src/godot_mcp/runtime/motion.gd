extends SceneTree

const FRAME_RATE = 30
const MAX_FRAMES = 1801
const LISTED = 256
# Vertices skinned over the whole clip before frames are skipped evenly.
const MAX_SKINNED = 3000000
const Pose = preload("res://pose.gd")
var objects: Array = []
var skeletons: Array = []
var bones: Array = []
var meshes: Array = []
var player_node: AnimationPlayer = null
var blend_shape_total: int = 0

func vec(v: Vector3) -> Array:
    return [v.x, v.y, v.z]

func matrix(t: Transform3D) -> Dictionary:
    return {"origin": vec(t.origin), "basis": [vec(t.basis.x), vec(t.basis.y), vec(t.basis.z)]}

func collect(node: Node, parent_path: String) -> void:
    var path = parent_path + "/" + str(node.name)
    if node is Node3D:
        objects.append({"node": node, "path": path, "parent": parent_path, "baseline": node.transform})
    if node is Skeleton3D:
        skeletons.append(node)
        for i in node.get_bone_count():
            bones.append({"node": node, "path": path, "index": i, "name": node.get_bone_name(i), "parent": node.get_bone_parent(i), "baseline": node.get_bone_pose(i)})
    if node is MeshInstance3D and node.mesh != null:
        var surfaces = Pose.skinned_surfaces(node) if node.skin != null else []
        var vertices = 0
        for surface in surfaces:
            vertices += surface.vertices.size()
        meshes.append({"node": node, "path": path, "listed": objects.size() <= LISTED, "shapes": node.mesh.get_blend_shape_count(), "surfaces": surfaces, "vertices": vertices})
        blend_shape_total += node.mesh.get_blend_shape_count()
    for child in node.get_children():
        collect(child, path)

func fail(message: String) -> void:
    push_error(message)
    quit(1)

func pose_at(animation: String, seconds: float) -> void:
    Pose.apply_pose(player_node, animation, seconds, objects, bones)
    for skeleton in skeletons:
        skeleton.force_update_all_bone_transforms()

func bounds(box: AABB) -> Dictionary:
    return {"position": vec(box.position), "size": vec(box.size)}

func mesh_state() -> Array:
    var values = []
    var remaining = LISTED
    for item in meshes:
        if not item.listed:
            continue
        var shapes = []
        for i in mini(item.shapes, remaining):
            shapes.append({"name": str(item.node.mesh.get_blend_shape_name(i)), "weight": item.node.get_blend_shape_value(i)})
        remaining -= shapes.size()
        var skinned = bounds(Pose.skinned_aabb(item.node, item.surfaces)) if item.node.skin != null else null
        values.append({"node": item.path, "blend_shapes": shapes, "skinned_bounds": skinned})
    return values

func blend_weights() -> Array:
    var values = []
    for item in meshes:
        for i in item.shapes:
            values.append(item.node.get_blend_shape_value(i))
    return values

# Local transforms and world positions of every node, then every bone.
func frame_state() -> Array:
    var local = []
    var world = []
    for item in objects:
        local.append(item.node.transform)
        world.append(item.node.global_position)
    for item in bones:
        local.append(item.node.get_bone_pose(item.index))
        world.append((item.node.global_transform * item.node.get_bone_global_pose(item.index)).origin)
    return [local, world]

func turn(a: Transform3D, b: Transform3D) -> float:
    return a.basis.get_rotation_quaternion().angle_to(b.basis.get_rotation_quaternion())

func motion_qa(name: String, clip: Animation, scene_path: String, rest_sizes: Array) -> Dictionary:
    var targets = []
    for item in objects:
        targets.append({"path": item.path, "bone": null})
    for item in bones:
        targets.append({"path": item.path, "bone": item.name})
    var loop_mode = clip.loop_mode
    clip.loop_mode = Animation.LOOP_NONE
    var frames = mini(ceili(clip.length * FRAME_RATE) + 1, MAX_FRAMES)
    var step = clip.length / (frames - 1)
    var skinned_vertices = 0
    for item in meshes:
        skinned_vertices += item.vertices
    var stride = maxi(1, ceili(float(skinned_vertices) * frames / MAX_SKINNED))
    var extent_frames = 0
    var linear = {"value": 0.0, "path": null, "bone": null}
    var angular = {"value": 0.0, "path": null, "bone": null}
    var first = []
    var previous = []
    var state = []
    var max_extent_change = 0.0
    var first_weights = []
    var last_weights = []
    for frame in frames:
        pose_at(name, min(frame * step, clip.length))
        state = frame_state()
        if frame == 0:
            first = state
            first_weights = blend_weights()
        else:
            for i in targets.size():
                var speed = (state[1][i] - previous[1][i]).length() / step
                if speed > linear.value:
                    linear = {"value": speed, "path": targets[i].path, "bone": targets[i].bone}
                var spin = turn(previous[0][i], state[0][i]) / step
                if spin > angular.value:
                    angular = {"value": spin, "path": targets[i].path, "bone": targets[i].bone}
        if frame == frames - 1:
            last_weights = blend_weights()
        if skinned_vertices > 0 and (frame % stride == 0 or frame == frames - 1):
            extent_frames += 1
            for i in meshes.size():
                if meshes[i].node.skin != null:
                    max_extent_change = max(max_extent_change, Pose.skinned_aabb(meshes[i].node, meshes[i].surfaces).size.distance_to(rest_sizes[i]))
        previous = state
    clip.loop_mode = loop_mode
    var seam = {"position": 0.0, "rotation": 0.0}
    var root_motion = []
    for i in targets.size():
        seam.position = max(seam.position, (state[0][i].origin - first[0][i].origin).length())
        seam.rotation = max(seam.rotation, turn(first[0][i], state[0][i]))
        var is_root = false
        if i < objects.size():
            is_root = objects[i].parent == scene_path
        else:
            is_root = bones[i - objects.size()].parent == -1
        if is_root:
            root_motion.append({"path": targets[i].path, "bone": targets[i].bone, "displacement": vec(state[1][i] - first[1][i])})
    var blend_shape_seam = 0.0
    for i in first_weights.size():
        blend_shape_seam = max(blend_shape_seam, absf(last_weights[i] - first_weights[i]))
    return {"frame_rate": FRAME_RATE, "frames": frames, "seconds_per_frame": step, "loop_seam": seam, "max_linear_speed": linear, "max_angular_speed": angular, "root_motion": root_motion, "max_extent_change": max_extent_change, "extent_frames": extent_frames, "blend_shape_seam": blend_shape_seam}

# The bones each sample lists: those named in the request, or every bone.
func requested_bones(names: Variant) -> Array:
    if names == null:
        return bones
    return bones.filter(func(item): return names.has(item.name))

func _initialize() -> void:
    call_deferred("run")

func run() -> void:
    var config = JSON.parse_string(FileAccess.get_file_as_string("res://config.json"))
    var document = GLTFDocument.new()
    var state = GLTFState.new()
    if document.append_from_file("res://subject.glb", state) != OK:
        fail("GLB import failed")
        return
    var scene = document.generate_scene(state)
    if scene == null:
        fail("GLB scene generation failed")
        return
    root.add_child(scene)
    var chosen = Pose.choose_clip(scene, config.player, config.animation)
    if chosen.has("error"):
        fail(chosen.error)
        return
    player_node = chosen.player
    var animation = player_node.get_animation(config.animation)
    collect(scene, "")
    for name in config.bones if config.bones != null else []:
        if not bones.any(func(item): return item.name == name):
            fail("Bone not found: " + name)
            return
    var matching = requested_bones(config.bones)
    var listed_nodes = objects.slice(0, LISTED)
    var listed_bones = matching.slice(0, LISTED)
    player_node.callback_mode_process = AnimationMixer.ANIMATION_CALLBACK_MODE_PROCESS_MANUAL
    var node_inventory = []
    var bone_inventory = []
    for item in listed_nodes:
        node_inventory.append({"path": item.path, "type": item.node.get_class()})
    for item in listed_bones:
        bone_inventory.append({"skeleton": item.path, "index": item.index, "name": item.name, "parent": item.parent})
    var rest_sizes = []
    for item in meshes:
        rest_sizes.append(Pose.skinned_aabb(item.node, item.surfaces).size if item.node.skin != null else Vector3.ZERO)
    var samples = []
    for time in config.normalized_times:
        var seconds = float(time) * animation.length
        pose_at(config.animation, seconds)
        var node_values = []
        var bone_values = []
        for item in listed_nodes:
            node_values.append({"local_transform": matrix(item.node.transform), "world_transform": matrix(item.node.global_transform)})
        for item in listed_bones:
            var pose = item.node.get_bone_global_pose(item.index)
            bone_values.append({"skeleton_transform": matrix(pose), "world_transform": matrix(item.node.global_transform * pose)})
        samples.append({"normalized_time": time, "seconds": seconds, "nodes": node_values, "bones": bone_values, "meshes": mesh_state()})
    var qa = motion_qa(config.animation, animation, "/" + str(scene.name), rest_sizes)
    var totals = {"nodes": objects.size(), "bones": bones.size(), "blend_shapes": blend_shape_total}
    var truncated = {"nodes": objects.size() > LISTED, "bones": matching.size() > LISTED, "blend_shapes": blend_shape_total > LISTED}
    var report = {"status": "ok", "godot_version": Engine.get_version_info(), "player": chosen.path, "animation": config.animation, "duration": animation.length, "loop_mode": animation.loop_mode, "units": "metres", "bone_space": "skeleton relative and Godot world", "totals": totals, "truncated": truncated, "nodes": node_inventory, "bones": bone_inventory, "samples": samples, "qa": qa}
    var file = FileAccess.open("res://report.json", FileAccess.WRITE)
    if file == null:
        fail("Could not write motion report")
        return
    file.store_string(JSON.stringify(report, "", true, true))
    file.close()
    scene.free()
    quit(0)
