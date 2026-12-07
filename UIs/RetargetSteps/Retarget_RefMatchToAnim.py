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
    by_name = {}
    for node in target:
        by_name.setdefault(rt.leaf(node), []).append(node)
    source_by_name = {}
    for node in source:
        source_by_name.setdefault(rt.leaf(node), []).append(node)

    plan, missing, blocked = [], [], []
    for src_plug, keys in source_keys.items():
        src, attr = src_plug.rsplit(".", 1)
        name = rt.leaf(src)
        matches = by_name.get(name, [])
        if not matches:
            missing.append(src_plug)
            continue
        if len(matches) != 1 or len(source_by_name[name]) != 1:
            blocked.append("Ambiguous: " + src_plug)
            continue
        dst_plug = matches[0] + "." + attr
        if not cmds.getAttr(dst_plug, settable=True):
            blocked.append("Not settable: " + dst_plug)
            continue
        # Never replace a driven or shared curve connection.
        incoming = cmds.listConnections(dst_plug, s=True, d=False,
                                        plugs=True, skipConversionNodes=True) or []
        for output in incoming:
            node = output.rsplit(".", 1)[0]
            if cmds.nodeType(node) not in ("animCurveTA", "animCurveTL",
                                           "animCurveTT", "animCurveTU"):
                blocked.append("Driven: " + dst_plug)
                break
            outputs = cmds.listConnections(output, s=False, d=True, plugs=True,
                                           skipConversionNodes=True) or []
            if len(set(outputs)) > 1:
                blocked.append("Shared curve: " + dst_plug)
                break
        else:
            plan.append((src_plug, dst_plug, keys))

    if blocked or missing:
        problems = blocked + ["Missing skeleton match: " + plug for plug in missing]
        raise RuntimeError("Ref match to Anim: blocked or missing skeleton channels "
                           "(no keys changed): " + "; ".join(problems[:12]))
    if not plan:
        raise RuntimeError("Ref match to Anim: no matching keyed channels.")

    copied_nodes, frames = set(), []
    cmds.undoInfo(openChunk=True, chunkName="Ref match to Anim")
    try:
        for src_plug, dst_plug, keys in plan:
            src, attr = src_plug.rsplit(".", 1)
            dst = dst_plug.rsplit(".", 1)[0]
            if not cmds.copyKey(src, attribute=attr, animation="objects"):
                raise RuntimeError("Copy failed: " + src_plug)
            if not cmds.pasteKey(dst, attribute=attr, animation="objects",
                                 option="replaceCompletely", connect=False):
                raise RuntimeError("Paste failed: " + dst_plug)
            if not _same_keys(_keys(dst_plug), keys):
                raise RuntimeError("Key verification failed: " + dst_plug)
            copied_nodes.add(dst)
            frames.extend(keys[0])
        if _key_state(source_all) != source_all_keys:
            raise RuntimeError("Source animation changed unexpectedly.")
        cmds.playbackOptions(minTime=min(frames), maxTime=max(frames),
                             animationStartTime=min(frames), animationEndTime=max(frames))
        cmds.currentTime(min(frames))
    finally:
        cmds.undoInfo(closeChunk=True)

    result = {"from": source_ns, "to": target_ns,
              "source_channels": len(source_keys), "copied_channels": len(plan),
              "copied_transforms": len(copied_nodes), "source_preserved": True,
              "missing_channels": len(missing),
              "source_skeleton_transforms": len(source),
              "target_skeleton_transforms": len(target),
              "ignored_source_transforms": len(source_all) - len(source),
              "ignored_target_transforms": len(target_all) - len(target),
              "ignored_non_skeleton_channels": ignored_channels,
              "frame_range": [min(frames), max(frames)]}
    return result
