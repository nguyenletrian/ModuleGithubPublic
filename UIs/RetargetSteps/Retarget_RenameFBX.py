"""Replace FBX ASCII escape tokens with underscores in selected asset namespaces."""
import re

import maya.cmds as cmds

LABEL = "Clean FBX Names"
_ROLES = {
    "Rig": ("new_rig", "target_namespace"),
    "Anim": ("old_animations", "source_namespace_animation"),
    "REF": ("reference_pose", "reference_pose_namespace"),
}
_TOKEN = re.compile(r"FBXASC[0-9]{3}")


def DefaultSetting():
    return {"namespace_roles": ["REF"]}


def NormalizeSettings(settings):
    roles = settings.get("namespace_roles")
    if roles is None:
        roles = [settings.get("namespace_role", "REF")]
    if not isinstance(roles, (list, tuple)) or any(role not in _ROLES for role in roles):
        raise ValueError("Clean FBX Names: choose Rig, Anim or REF.")
    return {"namespace_roles": list(dict.fromkeys(roles))}


def Fields():
    return [("Namespaces", "namespace_roles", "fbx_namespace_roles", tuple(_ROLES))]


def _namespace(role, context):
    if role not in _ROLES:
        raise ValueError("Clean FBX Names: choose Rig, Anim or REF.")
    key, fallback = _ROLES[role]
    namespace = context.get(fallback) or (context.get("reference_namespaces") or {}).get(key)
    if not namespace:
        raise ValueError("Clean FBX Names: namespace unavailable for " + role)
    return str(namespace).strip(":")


def _short(node):
    return node.split("|")[-1].lstrip(":")


def _clean(name):
    return _TOKEN.sub("_", name)


def _plan(namespace):
    prefix = namespace + ":"
    # Match exactly this namespace, not its nested namespaces or other assets.
    nodes = list(dict.fromkeys(node for node in
        (cmds.ls(":" + prefix + "*", long=True) or [])
        if _short(node).rpartition(":")[0] == namespace))
    if not nodes:
        raise ValueError("Clean FBX Names: no nodes in namespace " + namespace)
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
            raise ValueError("Clean FBX Names: name collision: " + target)
        if (cmds.lockNode(node, query=True, lock=True) or [False])[0]:
            raise ValueError("Clean FBX Names: locked node: " + node)
        if cmds.referenceQuery(node, isNodeReferenced=True):
            raise ValueError("Clean FBX Names: import referenced asset before renaming: " + node)
        destinations.add(target)
        planned.append((node, original, target))
    return planned


def Run(settings, context):
    roles = NormalizeSettings(settings)["namespace_roles"]
    namespaces = list(dict.fromkeys(_namespace(role, context) for role in roles))
    planned = [item for namespace in namespaces for item in _plan(namespace)]
    # Preflight all namespaces; children/shapes first even across namespaces.
    planned.sort(key=lambda item: item[0].count("|"), reverse=True)
    renamed = []
    if planned:
        cmds.undoInfo(openChunk=True, chunkName=LABEL)
        try:
            for node, original, target in planned:
                actual = cmds.rename(node, ":" + target, ignoreShape=True)
                if _short(actual) != target:
                    raise RuntimeError("Clean FBX Names: unexpected rename: " + str(actual))
                renamed.append({"from": original, "to": target})
        finally:
            cmds.undoInfo(closeChunk=True)
    for item in renamed:
        print("[Clean FBX Names] {} -> {}".format(item["from"], item["to"]))
    return {"namespaces": namespaces, "renamed": len(renamed),
            "renamed_by_namespace": {ns: sum(item["to"].rpartition(":")[0] == ns
                                              for item in renamed)
                                     for ns in namespaces}}
