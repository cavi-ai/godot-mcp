extends RefCounted

static func apply_pose(player: AnimationPlayer, animation_name: String, seconds: float, nodes: Array, bones: Array) -> void:
    player.stop()
    for item in nodes:
        item.node.transform = item.baseline
    for item in bones:
        item.node.set_bone_pose(item.index, item.baseline)
    player.play(animation_name)
    player.seek(seconds, true, true)

static func find_players(node: Node, parent_path: String, found: Dictionary) -> void:
    var path = parent_path + "/" + str(node.name)
    if node is AnimationPlayer:
        found[path] = node
    for child in node.get_children():
        find_players(child, path, found)

# The path of the requested player, or of the scene's only one; "error" says why there is none.
static func choose_clip(scene: Node, wanted: Variant, animation: String) -> Dictionary:
    var players = {}
    find_players(scene, "", players)
    var path = wanted
    if path == null:
        if players.size() != 1:
            return {"error": "The scene has %d animation players; choose player from: %s" % [players.size(), ", ".join(players.keys())]}
        path = players.keys()[0]
    if not players.has(path):
        return {"error": "Animation player not found: %s; the scene has: %s" % [path, ", ".join(players.keys())]}
    if not players[path].has_animation(animation):
        return {"error": "Clip not found: %s; the player has: %s" % [animation, ", ".join(players[path].get_animation_list())]}
    if players[path].get_animation(animation).length <= 0.0:
        return {"error": "Animation duration must be positive"}
    return {"path": path, "player": players[path]}

# The arrays skinned_aabb reads, copied from the engine once.
static func skinned_surfaces(mesh: MeshInstance3D) -> Array:
    var surfaces = []
    for surface in mesh.mesh.get_surface_count():
        var arrays = mesh.mesh.surface_get_arrays(surface)
        var shapes = []
        if mesh.mesh is ArrayMesh and mesh.mesh.get_blend_shape_count() > 0:
            for shape in mesh.mesh.surface_get_blend_shape_arrays(surface):
                shapes.append(shape[Mesh.ARRAY_VERTEX])
        surfaces.append({"vertices": arrays[Mesh.ARRAY_VERTEX], "bones": arrays[Mesh.ARRAY_BONES], "weights": arrays[Mesh.ARRAY_WEIGHTS], "shapes": shapes})
    return surfaces

# The engine's skinning on the CPU; bake_mesh_from_current_skeleton_pose reads a rendering
# server skeleton, which headless runs do not have.
static func skinned_aabb(mesh: MeshInstance3D, surfaces: Array) -> AABB:
    var skeleton := mesh.get_node(mesh.skeleton) as Skeleton3D
    var binds: Array[Transform3D] = []
    for i in mesh.skin.get_bind_count():
        var bone = mesh.skin.get_bind_bone(i)
        if mesh.skin.get_bind_name(i) != &"":
            bone = skeleton.find_bone(mesh.skin.get_bind_name(i))
        binds.append(skeleton.get_bone_global_pose(bone) * mesh.skin.get_bind_pose(i))
    var relative = mesh.mesh is ArrayMesh and mesh.mesh.blend_shape_mode == Mesh.BLEND_SHAPE_MODE_RELATIVE
    var low := Vector3.INF
    var high := -Vector3.INF
    for surface in surfaces:
        var vertices: PackedVector3Array = surface.vertices
        if vertices.is_empty():
            continue
        var morphed := vertices
        var copied := false
        for i in surface.shapes.size():
            var amount: float = mesh.get_blend_shape_value(i)
            if amount == 0.0:
                continue
            var target: PackedVector3Array = surface.shapes[i]
            if not copied:
                morphed = vertices.duplicate()
                copied = true
            for v in vertices.size():
                morphed[v] += (target[v] if relative else target[v] - vertices[v]) * amount
        var bones: PackedInt32Array = surface.bones
        var weights: PackedFloat32Array = surface.weights
        var influences: int = bones.size() / vertices.size()
        var slot := 0
        for v in vertices.size():
            var vertex: Vector3 = morphed[v]
            var point := vertex if influences == 0 else Vector3.ZERO
            for k in influences:
                var weight: float = weights[slot]
                if weight > 0.0:
                    point += binds[bones[slot]] * vertex * weight
                slot += 1
            low = low.min(point)
            high = high.max(point)
    return AABB(low, high - low) if low.is_finite() else AABB()
