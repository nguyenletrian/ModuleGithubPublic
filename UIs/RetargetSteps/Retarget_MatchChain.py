"""Match a joint chain to a control chain, using the final control as the goal."""
import itertools
import math
import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match Chain"
ROLES = ("Rig", "Anim", "REF")
MIXED_ROLE = "Mixed (legacy)"
_EPS = 1e-8
_TOL = 1e-5


def PairData(pair):
    return {"from_role": pair.get("from_role") or "Rig",
            "to_role": pair.get("to_role") or "REF",
            "from": str(pair.get("from") or ""),
            "to": str(pair.get("to") or "")}


def NormalizeSettings(settings):
    data = dict(settings or {})
    pairs = [PairData(p) for p in data.get("pairs", [{}, {}, {}])]
    result = {"from_role": data.get("from_role") or "Rig",
              "to_role": data.get("to_role") or "REF", "pairs": pairs}
    for key in ("from_role", "to_role"):
        if result[key] not in ROLES:
            raise ValueError("Match Chain: choose a common namespace for each column.")
        for pair in pairs:
            pair[key] = result[key]
    return result


def DefaultSetting():
    return NormalizeSettings({})


def Fields():
    return [("Chain (root to end)", "pairs", "match_rotate_pairs")]


def _namespace(role, context):
    refs = context.get("reference_namespaces") or {}
    if role == "Rig":
        ns = context.get("target_namespace") or refs.get("new_rig")
    elif role == "Anim":
        ns = (context.get("source_namespace_animation") or
              refs.get("old_animations") or context.get("source_namespace"))
    elif role == "REF":
        if context.get("reference_pose_loaded") is False:
            raise ValueError("Reference Pose has not been imported. Select Anim instead.")
        ns = context.get("reference_pose_namespace") or refs.get("reference_pose")
    else:
        raise ValueError("Unknown namespace role: " + str(role))
    if not ns:
        raise ValueError("Namespace is not available: " + str(role))
    return str(ns).strip(":")


def _axis_mapping(source_axes, target_axes):
    """Choose the closest of 24 proper signed permutations (no reflection).

    Returns each target axis's source index and sign, plus the desired target
    world basis. Maximizing the trace minimizes the rotation angle.
    """
    best = None
    for order in itertools.permutations(range(3)):
        inversions = sum(order[i] > order[j] for i in range(3)
                         for j in range(i + 1, 3))
        parity = -1 if inversions % 2 else 1
        for signs in itertools.product((1, -1), repeat=3):
            if signs[0] * signs[1] * signs[2] != parity:
                continue
            basis = tuple(tuple(signs[i] * x for x in source_axes[order[i]])
                          for i in range(3))
            score = sum(sum(a * b for a, b in zip(basis[i], target_axes[i]))
                        for i in range(3))
            if best is None or score > best[0] + 1e-12:
                best = (score, order, signs, basis)
    return best[1], best[2], best[3]


def _world_axes(node):
    quaternion = rt._rotation(node)
    return tuple(tuple(om.MVector(*axis).rotateBy(quaternion))
                 for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))


def _quaternion(basis):
    matrix = om.MMatrix([*basis[0], 0.0, *basis[1], 0.0,
                         *basis[2], 0.0, 0.0, 0.0, 0.0, 1.0])
    return om.MTransformationMatrix(matrix).rotation(asQuaternion=True)


def _position(node):
    return om.MVector(*cmds.xform(node, q=True, ws=True, translation=True))


def _unit(vector, fallback):
    return vector.normal() if vector.length() > _EPS else fallback.normal()


def _set_rotation(node, quaternion):
    cmds.xform(node, ws=True, rotation=rt._euler_angles(
        quaternion, cmds.getAttr(node + ".rotateOrder")))


def _solve(root, goal, directions, lengths, bend):
    """FABRIK, seeded by the control-chain directions rather than a straight aim."""
    points = [om.MVector(root)]
    for direction, length in zip(directions, lengths):
        points.append(points[-1] + direction * length)
    axis = _unit(goal - root, directions[0])
    distance = (goal - root).length()
    if distance >= sum(lengths) - _EPS:
        points = [om.MVector(root)]
        for length in lengths:
            points.append(points[-1] + axis * length)
        return points
    # A perfectly straight seed can stall when the goal is nearer.
    if len(lengths) > 1 and all((direction ^ axis).length() < _EPS for direction in directions):
        normal = bend - axis * (bend * axis)
        if normal.length() < _EPS:
            normal = (om.MVector(0, 1, 0) if abs(axis.y) < 0.9 else om.MVector(1, 0, 0))
            normal -= axis * (normal * axis)
        normal.normalize()
        for i in range(1, len(points) - 1):
            points[i] += normal * (0.1 * sum(lengths) * math.sin(math.pi * i / len(lengths)))
    for _ in range(128):
        points[-1] = om.MVector(goal)
        for i in range(len(lengths) - 1, -1, -1):
            points[i] = points[i + 1] + _unit(points[i] - points[i + 1], -directions[i]) * lengths[i]
        points[0] = om.MVector(root)
        for i, length in enumerate(lengths):
            points[i + 1] = points[i] + _unit(points[i + 1] - points[i], directions[i]) * length
        if (points[-1] - goal).length() <= _TOL:
            break
    return points


def Run(settings, context):
    data = NormalizeSettings(settings)
    pairs = []
    for item in data["pairs"]:
        source, target = item["from"].strip(), item["to"].strip()
        if not source and not target:
            continue
        if not source or not target:
            raise ValueError("Match Chain: complete both columns or leave the row empty.")
        pairs.append((rt.resolve(_namespace(data["from_role"], context), source),
                      rt.resolve(_namespace(data["to_role"], context), target)))
    if not pairs:
        return {"matched": 0}
    if len(pairs) < 2:
        raise ValueError("Match Chain: add at least two pairs in root-to-end order.")
    controls, joints = zip(*pairs)
    if len(set(controls)) != len(controls) or len(set(joints)) != len(joints) or set(controls) & set(joints):
        raise ValueError("Match Chain: repeated or overlapping chain objects.")
    for i, joint in enumerate(joints):
        if cmds.nodeType(joint) != "joint":
            raise ValueError("Match Chain Affect must be a joint: " + joint)
        if i and not joint.startswith(joints[i - 1] + "|"):
            raise ValueError("Match Chain Affect must follow one hierarchy, root to end.")
        for axis in "XYZ":
            if not cmds.getAttr(joint + ".rotate" + axis, settable=True):
                raise ValueError("Match Chain rotation is not settable: " + joint)
    # Capture source and initial target goals before any scene changes.
    positions = [_position(node) for node in controls]
    initial = [_position(node) for node in joints]
    lengths = [(b - a).length() for a, b in zip(initial, initial[1:])]
    vectors = [b - a for a, b in zip(positions, positions[1:])]
    if min(lengths) <= _EPS or min(v.length() for v in vectors) <= _EPS:
        raise ValueError("Match Chain: coincident consecutive objects.")
    directions = [v.normal() for v in vectors]
    bases = [_axis_mapping(_world_axes(src), _world_axes(dst))[2] for src, dst in pairs]
    root, goal = initial[0], positions[-1]
    bend = initial[1] - initial[0]
    solved = _solve(root, goal, directions, lengths, bend)
    # First match each control's axes, then apply the smallest world swing
    # needed to aim the actual child direction at the solved next point.
    for i, joint in enumerate(joints):
        _set_rotation(joint, _quaternion(bases[i]))
        if i == len(joints) - 1:
            break
        for _ in range(4):
            actual = _position(joints[i + 1]) - _position(joint)
            desired = solved[i + 1] - _position(joint)
            if min(actual.length(), desired.length()) <= _EPS:
                break
            actual, desired = actual.normal(), desired.normal()
            if (actual - desired).length() <= _TOL:
                break
            swing = actual.rotateTo(desired)
            basis = [tuple(om.MVector(*axis).rotateBy(swing)) for axis in _world_axes(joint)]
            _set_rotation(joint, _quaternion(basis))
    error = (_position(joints[-1]) - goal).length()
    if error > _TOL:
        cmds.warning("Match Chain end residual: {:.6g} (chain reach or transform basis).".format(error))
    if context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"], context["target_namespace"])
    return {"matched": len(joints), "end_control": controls[-1],
            "end_joint": joints[-1], "end_distance": error,
            "solver_residual": (solved[-1] - goal).length(),
            "root_distance": (_position(joints[0]) - root).length(),
            "rotation_only": True}
