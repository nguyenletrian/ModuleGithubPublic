"""Copy Anim TRS keys to REF joints and their DAG ancestors, not mesh-only transforms."""
import math

import maya.cmds as cmds
import NLTA_RetargetV2 as rt

LABEL = "Ref match to Anim"
_ATTRS = ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz")
_TOL = 1e-6


def DefaultSetting():
    return {}


def Fields():
    return []


def _keys(plug):
    times = cmds.keyframe(plug, q=True, tc=True) or []
    values = cmds.keyframe(plug, q=True, vc=True) or []
    return tuple(times), tuple(values)


def _skeleton_nodes(nodes):
    """Keep joints and their in-namespace transform ancestors (including root groups)."""
    allowed = set(nodes)
    joints = [node for node in nodes if cmds.nodeType(node) == "joint"]
    skeleton = set(joints)
    for joint in joints:
        parent = joint.rpartition("|")[0]
        while parent:
            if parent in allowed:
                skeleton.add(parent)
            parent = parent.rpartition("|")[0]
    return [node for node in nodes if node in skeleton]


def _key_state(nodes):
    result = {}
    for node in nodes:
        for attr in _ATTRS:
            plug = node + "." + attr
            times, values = _keys(plug)
            if times:
                result[plug] = (times, values)
    return result


def _same_keys(a, b):
    return (len(a[0]) == len(b[0]) and len(a[1]) == len(b[1])
            and all(math.isclose(x, y, rel_tol=0.0, abs_tol=_TOL)
                    for x, y in zip(a[0], b[0]))
            and all(math.isclose(x, y, rel_tol=0.0, abs_tol=_TOL)
                    for x, y in zip(a[1], b[1])))


def _world_matrix(node):
    return tuple(cmds.xform(node, q=True, ws=True, matrix=True))


def _matrix_error(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


def _outside(keys, start, end):
    pairs = [(t, v) for t, v in zip(*keys) if t < start or t > end]
    return tuple(t for t, _ in pairs), tuple(v for _, v in pairs)


def _connection(plug):
    # A direct connection is needed for temporarily freeing the destination.
    incoming = cmds.listConnections(plug, s=True, d=False, plugs=True,
                                    skipConversionNodes=True) or []
    if incoming:
        if len(incoming) != 1:
            raise ValueError("Multiple drivers: " + plug)
        output = incoming[0]
        if cmds.nodeType(output.rsplit(".", 1)[0]) not in (
                "animCurveTA", "animCurveTL", "animCurveTT", "animCurveTU"):
            raise ValueError("Driven: " + plug)
        outputs = cmds.listConnections(output, s=False, d=True, plugs=True,
                                       skipConversionNodes=True) or []
        if len(set(outputs)) > 1:
            raise ValueError("Shared curve: " + plug)
    direct = cmds.connectionInfo(plug, sourceFromDestination=True) or ""
    if direct and not incoming:
        raise ValueError("Unsupported driver: " + plug)
    if not cmds.getAttr(plug, settable=True):
        raise ValueError("Not settable: " + plug)
    return direct


def _pose_properties(node):
    # xform(matrix) can introduce shear when the parent basis differs. Do
    # not silently change the static rig definition in order to match a pose.
    names = ["shear", "rotateAxis", "rotatePivot", "rotatePivotTranslate",
             "scalePivot", "scalePivotTranslate", "rotateOrder"]
    if cmds.nodeType(node) == "joint":
        names += ["jointOrient", "segmentScaleCompensate"]
    result = {}
    for attr in names:
        plug = node + "." + attr
        value = cmds.getAttr(plug)
        result[plug] = tuple(value[0]) if isinstance(value, list) else value
    return result


def _restore_properties(saved):
    for plug, value in saved.items():
        actual = cmds.getAttr(plug)
        actual = tuple(actual[0]) if isinstance(actual, list) else actual
        if actual != value:
            if isinstance(value, tuple):
                cmds.setAttr(plug, *value, type="double3")
            else:
                cmds.setAttr(plug, value)


def Run(settings, context):
    namespaces = context.get("reference_namespaces") or {}
    source_ns = str(namespaces.get("old_animations")
                    or context.get("source_namespace_animation") or "").strip(":")
    target_ns = str(context.get("reference_pose_namespace")
                    or namespaces.get("reference_pose") or "").strip(":")
    if not source_ns or not target_ns or source_ns == target_ns:
        raise ValueError("Ref match to Anim: configure distinct Anim and REF namespaces.")
    source_all = rt.namespace_nodes(source_ns)
    target_all = rt.namespace_nodes(target_ns)
    if not source_all or not target_all:
        raise ValueError("Ref match to Anim: load both namespaces first: {} -> {}."
                         .format(source_ns, target_ns))
    if set(source_all) & set(target_all):
        raise ValueError("Ref match to Anim: source and target overlap.")

    source = _skeleton_nodes(source_all)
    target = _skeleton_nodes(target_all)
    if not source or not target:
        raise ValueError("Ref match to Anim: both namespaces must contain joints.")
    source_all_keys = _key_state(source_all)
    source_set = set(source)
    source_keys = {plug: keys for plug, keys in source_all_keys.items()
                   if plug.rsplit(".", 1)[0] in source_set}
    ignored_channels = len(source_all_keys) - len(source_keys)
    print("[NLTA Retarget] Ref match to Anim skeleton scope: "
          "{} -> {} transforms; ignored {} non-skeleton keyed channels."
          .format(len(source), len(target), ignored_channels), flush=True)
    if not source_keys:
        raise ValueError("Ref match to Anim: no TRS keys in " + source_ns
                         + ". Import the animation FBX with an animation take first.")
    # Match every skeleton transform, including channels without source keys.
    def index_nodes(nodes):
        result = {}
        for node in nodes:
            name = rt.leaf(node)
            if name in result:
                raise ValueError("Ref match to Anim: ambiguous skeleton name: " + name)
            result[name] = node
        return result

    by_name = index_nodes(target)
    source_by_name = index_nodes(source)
    missing = sorted(set(source_by_name) - set(by_name))
    if missing:
        raise ValueError("Ref match to Anim: missing skeleton nodes: " + ", ".join(missing[:12]))
    pairs = sorted([(src, by_name[name]) for name, src in source_by_name.items()],
                   key=lambda pair: (pair[1].count("|"), pair[1]))
    source_times = {t for keys in source_keys.values() for t in keys[0]}
    clip_start, clip_end = min(source_times), max(source_times)
    frames = sorted(source_times | set(range(math.ceil(clip_start), math.floor(clip_end) + 1)))
    plugs = [dst + "." + attr for _, dst in pairs for attr in _ATTRS]
    current = cmds.currentTime(q=True)
    connections = {plug: _connection(plug) for plug in plugs}
    original_values = {plug: cmds.getAttr(plug) for plug in plugs}
    original_keys = {plug: _keys(plug) for plug in plugs}
    outside = {plug: _outside(keys, clip_start, clip_end) for plug, keys in original_keys.items()}
    static = {}
    for _, dst in pairs:
        static.update(_pose_properties(dst))

    # Cache source before touching REF. Sample every integer frame and every
    # original fractional source key. Source animation remains untouched.
    matrices, samples = [], []
    disconnected = []
    tolerance = 1e-4
    max_solve_error = 0.0
    max_bake_error = 0.0
    max_position_error = 0.0
    cmds.undoInfo(openChunk=True, chunkName="Ref match to Anim World Bake")
    try:
        for frame in frames:
            cmds.currentTime(frame, edit=True)
            matrices.append([_world_matrix(src) for src, _ in pairs])
        cmds.currentTime(current, edit=True)
        # Free REF TRS temporarily, then solve local channels against the
        # already-matched parent. Existing curves are kept, not deleted.
        try:
            for plug, driver in connections.items():
                if driver:
                    cmds.disconnectAttr(driver, plug)
                    disconnected.append((driver, plug))
            for frame, goals in zip(frames, matrices):
                cmds.currentTime(frame, edit=True)
                values = []
                for (_, dst), goal in zip(pairs, goals):
                    cmds.xform(dst, ws=True, matrix=goal)
                    # Only TRS is baked; preserve the original static basis.
                    _restore_properties({p: static[p] for p in static if p.startswith(dst + ".")})
                    actual = _world_matrix(dst)
                    error = _matrix_error(actual, goal)
                    max_solve_error = max(max_solve_error, error)
                    if error > tolerance:
                        raise RuntimeError("World solve failed: {} frame {} error {:.8g}".format(dst, frame, error))
                    values.extend(cmds.getAttr(dst + "." + attr) for attr in _ATTRS)
                samples.append(values)
        finally:
            # Restore the static pose and original connections before baking.
            cmds.currentTime(current, edit=True)
            try:
                _restore_properties(static)
                for plug, value in original_values.items():
                    if not cmds.connectionInfo(plug, sourceFromDestination=True):
                        cmds.setAttr(plug, value)
            finally:
                for driver, plug in disconnected:
                    if not cmds.isConnected(driver, plug):
                        cmds.connectAttr(driver, plug)

        # Replace only the clip interval. Preserve pose keys outside it.
        # Reuse the original anim curves whenever they still contain keys.
        for plug in plugs:
            if len(original_keys[plug][0]) > len(outside[plug][0]):
                cmds.cutKey(plug, animation="objects", time=(clip_start, clip_end),
                            option="keys", clear=True)
        for frame, values in zip(frames, samples):
            for plug, value in zip(plugs, values):
                # Minimize Euler wraps at newly baked samples, without
                # filtering the user's keys outside the animation range.
                cmds.setKeyframe(plug, time=(frame,), value=value,
                                 inTangentType="linear", outTangentType="linear",
                                 minimizeRotation=plug.rsplit(".", 1)[-1] in ("rx", "ry", "rz"))

        for plug in plugs:
            if not _same_keys(_outside(_keys(plug), clip_start, clip_end), outside[plug]):
                raise RuntimeError("Outside-clip key verification failed: " + plug)
        if _key_state(source_all) != source_all_keys:
            raise RuntimeError("Source animation changed unexpectedly.")
        worst = None
        for frame, goals in zip(frames, matrices):
            cmds.currentTime(frame, edit=True)
            for (_, dst), goal in zip(pairs, goals):
                actual = _world_matrix(dst)
                error = _matrix_error(actual, goal)
                max_position_error = max(max_position_error, math.dist(actual[12:15], goal[12:15]))
                if error > max_bake_error:
                    max_bake_error, worst = error, (dst, frame)
        if max_bake_error > tolerance:
            raise RuntimeError("World bake verification failed: {} error {:.8g}".format(worst, max_bake_error))
    finally:
        try:
            cmds.currentTime(current, edit=True)
        finally:
            cmds.undoInfo(closeChunk=True)

    return {"from": source_ns, "to": target_ns, "mode": "world_matrix_bake",
            "matched_transforms": len(pairs), "sampled_frames": len(frames),
            "copied_channels": len(plugs), "copied_keys": len(plugs) * len(frames),
            "preserved_ref_keys": sum(len(keys[0]) for keys in outside.values()),
            "source_preserved": True, "ignored_non_skeleton_channels": ignored_channels,
            "max_solve_error": max_solve_error, "max_world_matrix_error": max_bake_error,
            "max_position_error": max_position_error, "frame_range": [clip_start, clip_end]}
