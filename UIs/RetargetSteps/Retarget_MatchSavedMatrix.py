"""Match captured world or root-relative matrices with independent P/R/S flags."""
import math
import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match Saved Matrix"


def ItemData(data):
    return {"matrix": list(data.get("matrix") or []),
            "matrix_space": str(data.get("matrix_space") or "world"),
            "root_role": data.get("root_role") or data.get("target_role") or "Rig",
            "root": str(data.get("root") or "").strip(),
            "target_role": data.get("target_role") or "Rig",
            "target": str(data.get("target") or ""),
            "position": bool(data.get("position", True)),
            "rotate": bool(data.get("rotate", True)),
            "scale": bool(data.get("scale", False)),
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


def _world_matrix(node):
    return om.MMatrix(cmds.xform(node, query=True, worldSpace=True, matrix=True))


def _root_matrix(node):
    if cmds.nodeType(node) not in ("transform", "joint"):
        raise ValueError("Match Saved Matrix: Reference Root must be a transform or joint.")
    matrix = _world_matrix(node)
    if abs(matrix.det4x4()) <= 1e-12:
        raise ValueError("Match Saved Matrix: Reference Root matrix is singular: " + node)
    return matrix


def CaptureMatrix(node, root=None):
    matrix = _world_matrix(node)
    if root:
        matrix = matrix * _root_matrix(root).inverse()
    return list(matrix)


def _goal_matrix(matrix, root):
    return list(om.MMatrix(matrix) * _root_matrix(root)) if root else list(matrix)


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


_AXES = "XYZ"
_SCALE_TOLERANCE = 1e-5
_SCALE_EPSILON = 1e-10
_POSITION_TOLERANCE = 1e-5
_ANGLE_TOLERANCE = 0.01
_MAX_PASSES = 6


def _world_position(node):
    return tuple(cmds.xform(node, query=True, worldSpace=True, translation=True))


def _world_scale(node):
    """World axis lengths, including parent scale; direction sign is not scale."""
    matrix = cmds.xform(node, query=True, worldSpace=True, matrix=True)
    return tuple(math.sqrt(sum(matrix[i * 4 + j] ** 2 for j in range(3)))
                 for i in range(3))


def _scale_error(actual, desired):
    return max(abs(a - b) / max(1.0, abs(b)) for a, b in zip(actual, desired))


def _apply_scale(target, desired):
    """Adjust each target local scale by its mapped world-axis length ratio.

    The signed axis permutation determines correspondence, not a reflection.
    Retain the target's existing scale signs and avoid modifying its shear.
    """
    actual = _world_scale(target)
    changes = []
    for i, axis in enumerate(_AXES):
        plug = target + ".scale" + axis
        local = float(cmds.getAttr(plug))
        if abs(actual[i] - desired[i]) <= _SCALE_TOLERANCE * max(1.0, desired[i]):
            continue
        if actual[i] <= _SCALE_EPSILON or abs(local) <= _SCALE_EPSILON:
            raise ValueError("Match Saved Matrix: cannot map a zero-length scale axis: " + plug)
        changes.append((plug, local * desired[i] / actual[i]))
    for plug, value in changes:
        cmds.setAttr(plug, value)


def _matrix_scale(matrix):
    return tuple(math.sqrt(sum(matrix[i * 4 + j] ** 2 for j in range(3)))
                 for i in range(3))


def _rotation_error(actual, desired):
    dot = abs(actual.x * desired.x + actual.y * desired.y +
              actual.z * desired.z + actual.w * desired.w)
    return math.degrees(2.0 * math.acos(min(1.0, max(0.0, dot))))


def _errors(goal):
    node = goal["target"]
    return (
        math.dist(_world_position(node), goal["position"]) if goal["position"] is not None else 0.0,
        _rotation_error(rt._rotation(node), goal["rotate"]) if goal["rotate"] is not None else 0.0,
        _scale_error(_world_scale(node), goal["scale"]) if goal["scale"] is not None else 0.0,
    )


def _matched(errors):
    return all(value <= tolerance for value, tolerance in zip(
        errors, (_POSITION_TOLERANCE, _ANGLE_TOLERANCE, _SCALE_TOLERANCE)))


def Run(settings, context):
    planned = []
    used = set()
    roots = set()
    skipped = 0
    for index, item in enumerate(NormalizeSettings(settings)["items"], 1):
        matrix = item["matrix"]
        name = item["target"].strip()
        if not matrix or not name or not any(item[key] for key in ("position", "rotate", "scale")):
            skipped += 1
            continue
        if len(matrix) != 16 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in matrix):
            raise ValueError("Match Saved Matrix Item {}: invalid world matrix.".format(index))
        namespace = _namespace(item["target_role"], context)
        target = rt.resolve(namespace, name)
        space = item["matrix_space"]
        root_name = item["root"]
        root = None
        root_ns = None
        if space not in ("world", "root"):
            raise ValueError("Match Saved Matrix Item {}: invalid matrix space.".format(index))
        if space == "world" and root_name:
            raise ValueError("Match Saved Matrix Item {}: Pick Matrix again after setting Reference Root.".format(index))
        if space == "root":
            if not root_name:
                raise ValueError("Match Saved Matrix Item {}: root-relative matrix needs Reference Root.".format(index))
            root_ns = _namespace(item["root_role"], context)
            root = rt.resolve(root_ns, root_name)
        candidates = [(target, matrix, root)]
        if item["mirror"]:
            original = rt.leaf(target)
            opposite = mirrorName(original)
            if opposite == original:
                raise ValueError("Match Saved Matrix Mirror: Affect needs a side token: " + original)
            opposite_root = root
            if root:
                root_leaf = rt.leaf(root)
                mirrored_root_name = mirrorName(root_leaf)
                if mirrored_root_name != root_leaf:
                    opposite_root = rt.resolve(root_ns, mirrored_root_name)
            candidates.append((rt.resolve(namespace, opposite), mirrorMatrix(matrix), opposite_root))
        for node, stored, reference_root in candidates:
            if reference_root:
                roots.add(reference_root)
            values = _goal_matrix(stored, reference_root)
            if cmds.nodeType(node) not in ("transform", "joint"):
                raise ValueError("Match Saved Matrix: Affect must be a transform or joint: " + node)
            if node in used:
                raise ValueError("Match Saved Matrix: repeated Affect: " + node)
            used.add(node)
            for key, channel in (("position", "translate"), ("rotate", "rotate"), ("scale", "scale")):
                if item[key]:
                    for axis in _AXES:
                        plug = node + "." + channel + axis
                        if not cmds.getAttr(plug, settable=True):
                            raise ValueError("Match Saved Matrix channel is locked/connected: " + plug)
            desired_scale = _matrix_scale(values) if item["scale"] else None
            if desired_scale is not None and min(desired_scale + _world_scale(node)) <= _SCALE_EPSILON:
                raise ValueError("Match Saved Matrix: zero-length scale axis: " + node)
            planned.append({
                "target": node,
                "matrix_space": space,
                "reference_root": reference_root,
                "position": tuple(values[12:15]) if item["position"] else None,
                "rotate": (om.MTransformationMatrix(om.MMatrix(values)).rotation(asQuaternion=True)
                           if item["rotate"] else None),
                "scale": desired_scale,
            })

    # A reference frame must stay fixed throughout this module.
    for root in roots:
        if any(root == target or root.startswith(target + "|") for target in used):
            raise ValueError("Match Saved Matrix: Reference Root cannot be affected by this module: " + root)

    # Apply selected channels only. Never assign a full world matrix,
    # which can overwrite unselected scale and shear.
    passes = 0
    if planned:
        for passes in range(1, _MAX_PASSES + 1):
            for goal in planned:
                target = goal["target"]
                p_error, r_error, s_error = _errors(goal)
                if goal["rotate"] is not None and r_error > _ANGLE_TOLERANCE:
                    cmds.xform(target, worldSpace=True, rotation=rt._euler_angles(
                        goal["rotate"], cmds.getAttr(target + ".rotateOrder")))
                if goal["scale"] is not None:
                    if _scale_error(_world_scale(target), goal["scale"]) > _SCALE_TOLERANCE:
                        _apply_scale(target, goal["scale"])
                if goal["position"] is not None:
                    if math.dist(_world_position(target), goal["position"]) > _POSITION_TOLERANCE:
                        cmds.xform(target, worldSpace=True, translation=goal["position"])
            if all(_matched(_errors(goal)) for goal in planned):
                break
    results = []
    for goal in planned:
        errors = _errors(goal)
        matched = _matched(errors)
        target = goal["target"]
        if not matched:
            cmds.warning("Match Saved Matrix: {} P {:.6g}, R {:.4f} deg, S {:.6g}".format(
                target, *errors))
        print("[Match Saved Matrix] {} | P {:.6g} | R {:.4f} deg | S {:.6g}".format(
            target, *errors))
        results.append({"target": target, "matched": matched,
                        "matrix_space": goal["matrix_space"],
                        "reference_root": goal["reference_root"],
                        "position_error": errors[0], "rotation_error_degrees": errors[1],
                        "scale_error": errors[2]})
    if planned and context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                          context["target_namespace"])
    matched = sum(item["matched"] for item in results)
    return {"matched": matched, "unmatched": len(results) - matched,
            "skipped": skipped, "passes": passes, "results": results}
