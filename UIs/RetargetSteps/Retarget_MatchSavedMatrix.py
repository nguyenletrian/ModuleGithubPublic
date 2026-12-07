"""Match existing transforms to captured world matrices; no live source is required."""
import math
import re
import maya.cmds as cmds
import NLTA_RetargetV2 as rt

LABEL = "Match Saved Matrix"


def ItemData(data):
    return {"matrix": list(data.get("matrix") or []),
            "target_role": data.get("target_role") or "Rig",
            "target": str(data.get("target") or ""),
            "mirror": bool(data.get("mirror", False))}


def DefaultSetting():
    return {"items": [ItemData({})]}


def NormalizeSettings(settings):
    items = settings.get("items", [ItemData({})])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise ValueError("Match Saved Matrix items must be a list of objects.")
    return {"items": [ItemData(item) for item in items]}


def Fields():
    return [("Matrices", "items", "saved_matrix_items")]


def _namespace(role, context):
    refs = context.get("reference_namespaces") or {}
    if role == "Rig":
        ns = context.get("target_namespace") or refs.get("new_rig")
    elif role == "Anim":
        ns = (context.get("source_namespace_animation") or
              refs.get("old_animations") or context.get("source_namespace"))
    elif role == "REF":
        if context.get("reference_pose_loaded") is False:
            raise ValueError("Reference Pose has not been imported.")
        ns = context.get("reference_pose_namespace") or refs.get("reference_pose")
    else:
        raise ValueError("Choose Rig, Anim or REF namespace.")
    if not ns:
        raise ValueError("Namespace is not available: " + str(role))
    return str(ns).strip(":")


def mirrorName(name):
    """Swap explicit side tokens without changing unrelated letters."""
    swaps = {"L": "R", "R": "L", "l": "r", "r": "l",
             "Left": "Right", "Right": "Left",
             "left": "right", "right": "left",
             "LEFT": "RIGHT", "RIGHT": "LEFT"}
    patterns = (
        r"(?<=FBXASC032)[LR](?=FBXASC032)",
        r"(?<![A-Za-z0-9])(?:Left|Right|left|right|LEFT|RIGHT|L|R|l|r)(?![A-Za-z0-9])",
        r"^(?:Left|Right)(?=[A-Z0-9])",
        r"(?:Left|Right)$",
    )
    for pattern in patterns:
        mirrored, count = re.subn(pattern, lambda match: swaps[match.group()], name)
        if count:
            return mirrored
    return name

def mirrorMatrix(matrix):
    # Maya row-vector matrices: reflect world X and local X (S * M * S).
    signs = (-1, 1, 1, 1)
    return [matrix[row * 4 + column] * signs[row] * signs[column]
            for row in range(4) for column in range(4)]


def Run(settings, context):
    planned = []
    used = set()
    skipped = 0
    for index, item in enumerate(NormalizeSettings(settings)["items"], 1):
        matrix = item["matrix"]
        name = item["target"].strip()
        if not matrix or not name:
            skipped += 1
            continue
        if len(matrix) != 16 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in matrix):
            raise ValueError("Match Saved Matrix Item {}: invalid world matrix.".format(index))
        namespace = _namespace(item["target_role"], context)
        target = rt.resolve(namespace, name)
        candidates = [(target, matrix)]
        if item["mirror"]:
            original = rt.leaf(target)
            opposite = mirrorName(original)
            if opposite == original:
                raise ValueError("Match Saved Matrix Mirror: Affect needs a side token: " + original)
            candidates.append((rt.resolve(namespace, opposite), mirrorMatrix(matrix)))
        for node, values in candidates:
            if cmds.nodeType(node) not in ("transform", "joint"):
                raise ValueError("Match Saved Matrix: Affect must be a transform or joint: " + node)
            if node in used:
                raise ValueError("Match Saved Matrix: repeated Affect: " + node)
            used.add(node)
            planned.append((node, values))

    for target, matrix in planned:
        cmds.xform(target, worldSpace=True, matrix=matrix)
        print("[Match Saved Matrix] " + target)
    if planned and context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                          context["target_namespace"])
    return {"matched": len(planned), "skipped": skipped}
