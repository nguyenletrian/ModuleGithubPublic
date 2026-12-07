"""Replace FBX ASCII escape tokens with underscores in one asset namespace."""
import re

import maya.cmds as cmds

LABEL = "Rename FBX Names"
_ROLES = {
    "Rig": ("new_rig", "target_namespace"),
    "Anim": ("old_animations", "source_namespace_animation"),
    "REF": ("reference_pose", "reference_pose_namespace"),
}
_TOKEN = re.compile(r"FBXASC[0-9]{3}")


def DefaultSetting():
    return {"namespace_role": "REF"}


def Fields():
    return [("Namespace", "namespace_role", "choice", tuple(_ROLES))]


def _namespace(role, context):
    if role not in _ROLES:
        raise ValueError("Rename FBX Names: choose Rig, Anim or REF.")
    key, fallback = _ROLES[role]
    namespace = context.get(fallback) or (context.get("reference_namespaces") or {}).get(key)
    if not namespace:
        raise ValueError("Rename FBX Names: namespace unavailable for " + role)
    return str(namespace).strip(":")


def _short(node):
    return node.split("|")[-1].lstrip(":")


def _clean(name):
    return _TOKEN.sub("_", name)


def Run(settings, context):
    role = settings.get("namespace_role", "REF")
    namespace = _namespace(role, context)
    prefix = namespace + ":"
    # Match exactly this namespace, not its nested namespaces or other assets.
    nodes = list(dict.fromkeys(node for node in
        (cmds.ls(":" + prefix + "*", long=True) or [])
        if _short(node).rpartition(":")[0] == namespace))
    if not nodes:
        raise ValueError("Rename FBX Names: no nodes in namespace " + namespace)
    occupied = {_short(node) for node in nodes}
    planned = []
    destinations = set()
    for node in nodes:
        original = _short(node)
        name = original.rsplit(":", 1)[-1]
        cleaned = _clean(name)
        if cleaned == name:
            continue
        target = prefix + cleaned
        # Avoid auto-numbering and ambiguous leaf names for later Retarget steps.
        if target in occupied or target in destinations:
            raise ValueError("Rename FBX Names: name collision: " + target)
        if (cmds.lockNode(node, query=True, lock=True) or [False])[0]:
            raise ValueError("Rename FBX Names: locked node: " + node)
        if cmds.referenceQuery(node, isNodeReferenced=True):
            raise ValueError("Rename FBX Names: import referenced asset before renaming: " + node)
        destinations.add(target)
        planned.append((node, original, target))
    # Children/shapes first, so ancestor renames never invalidate pending paths.
    planned.sort(key=lambda item: item[0].count("|"), reverse=True)
    renamed = []
    if planned:
        cmds.undoInfo(openChunk=True, chunkName=LABEL)
        try:
            for node, original, target in planned:
                actual = cmds.rename(node, ":" + target, ignoreShape=True)
                if _short(actual) != target:
                    raise RuntimeError("Rename FBX Names: unexpected rename: " + str(actual))
                renamed.append({"from": original, "to": target})
        finally:
            cmds.undoInfo(closeChunk=True)
    for item in renamed:
        print("[Rename FBX Names] {} -> {}".format(item["from"], item["to"]))
    return {"namespace": namespace, "renamed": len(renamed)}
