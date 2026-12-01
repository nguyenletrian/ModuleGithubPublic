"""Set animation keys at an explicit frame in the chosen Retarget namespace."""
import math

import maya.cmds as cmds
import NLTA_RetargetV2 as rt

LABEL = "Add Key"
_ROLES = {
    "Rig": ("new_rig", "target_namespace"),
    "Anim": ("old_animations", "source_namespace_animation"),
    "REF": ("reference_pose", "reference_pose_namespace"),
}
_TYPES = ("Joint", "Control", "Joint + Control", "Transform", "Mesh", "Locator", "All")


def DefaultSetting():
    return {"namespace_role": "Rig", "object_type": "Control", "frame": 0.0}


def Fields():
    return [
        ("Namespace", "namespace_role", "choice", tuple(_ROLES)),
        ("Object Type", "object_type", "choice", _TYPES),
        ("Frame", "frame", "float"),
    ]


def _namespace(role, context):
    key, fallback = _ROLES[role]
    namespace = (context.get("reference_namespaces") or {}).get(key) or context.get(fallback)
    if not namespace:
        raise ValueError("Add Key: namespace unavailable for " + role)
    return str(namespace).strip(":")


def _objects(namespace, object_type):
    for node in dict.fromkeys(rt.namespace_nodes(namespace)):
        # Do not key another asset or a nested namespace unintentionally.
        if node.split("|")[-1].lstrip(":").rpartition(":")[0] != namespace:
            continue
        kind = cmds.nodeType(node)
        if kind == "joint":
            if object_type in ("Joint", "Joint + Control", "All"):
                yield node
            continue
        if kind != "transform":
            continue
        if object_type in ("Transform", "All"):
            yield node
            continue
        shape_type = {"Control": "nurbsCurve", "Joint + Control": "nurbsCurve",
                      "Mesh": "mesh", "Locator": "locator"}.get(object_type)
        if shape_type and cmds.listRelatives(
                node, shapes=True, noIntermediate=True, type=shape_type):
            yield node


def _expand_timeline(frame):
    """Expand playback and animation ranges only; never shrink existing bounds."""
    current = {
        "minTime": cmds.playbackOptions(query=True, minTime=True),
        "maxTime": cmds.playbackOptions(query=True, maxTime=True),
        "animationStartTime": cmds.playbackOptions(query=True, animationStartTime=True),
        "animationEndTime": cmds.playbackOptions(query=True, animationEndTime=True),
    }
    expanded = {
        "minTime": min(current["minTime"], frame),
        "maxTime": max(current["maxTime"], frame),
        "animationStartTime": min(current["animationStartTime"], current["minTime"], frame),
        "animationEndTime": max(current["animationEndTime"], current["maxTime"], frame),
    }
    changes = {key: value for key, value in expanded.items() if value != current[key]}
    # Expand the enclosing animation range before the visible playback range.
    for key in ("animationStartTime", "animationEndTime", "minTime", "maxTime"):
        if key in changes:
            cmds.playbackOptions(**{key: changes[key]})
    return expanded


def Run(settings, context):
    data = dict(DefaultSetting(), **settings)
    role = data["namespace_role"]
    object_type = data["object_type"]
    if role not in _ROLES or object_type not in _TYPES:
        raise ValueError("Add Key: choose a valid namespace role and object type.")
    frame = float(data["frame"])
    if not math.isfinite(frame):
        raise ValueError("Add Key: frame must be finite.")
    namespace = _namespace(role, context)
    nodes = list(_objects(namespace, object_type))
    if not nodes:
        raise ValueError("Add Key: no {} objects in namespace {}".format(object_type, namespace))

    # Key the pose evaluated at this frame, not the pose at the old current time.
    cmds.undoInfo(openChunk=True, chunkName="Retarget Add Key")
    try:
        timeline = _expand_timeline(frame)
        cmds.currentTime(frame, edit=True, update=True)
        plugs = []
        keyed_objects = 0
        for node in nodes:
            attrs = []
            for attr in cmds.listAttr(node, scalar=True, keyable=True, unlocked=True) or []:
                plug = node + "." + attr
                if cmds.getAttr(plug, settable=True):
                    attrs.append(plug)
            if attrs:
                plugs.extend(attrs)
                keyed_objects += 1
        if not plugs:
            raise ValueError("Add Key: no writable keyable attributes in " + namespace)
        # No pairBlend insertion on driven channels; existing animation stays intact.
        count = cmds.setKeyframe(plugs, time=(frame,), insertBlend=False,
                                 hierarchy="none", shape=False)
    finally:
        cmds.undoInfo(closeChunk=True)
    return {"namespace": namespace, "object_type": object_type, "frame": frame,
            "objects": keyed_objects, "keys": int(count or 0), "timeline": timeline}
