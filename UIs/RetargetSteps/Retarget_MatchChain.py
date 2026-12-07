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


def _project(vector, normal):
    return vector - normal * (vector * normal)


def _chain_plane(points, root_axes, lengths):
    root = points[0]
    offsets = [p - root for p in points[1:]]
    candidates = [a ^ b for i, a in enumerate(offsets) for b in offsets[i + 1:]]
    normal = max(candidates, key=lambda v: v.length()) if candidates else om.MVector()
    size = sum(lengths)
    tolerance = max(_TOL, size * 1e-7)
    if normal.length() <= max(_EPS, size * size * 1e-10):
        # Straight chains have no unique plane; use the root's own axes.
        axis = offsets[0].normal()
        normal = max((_project(om.MVector(*v), axis) for v in root_axes),
                     key=lambda v: v.length())
        mode = "straight_chain_root_axis"
    else:
        mode = "original_joint_plane"
    normal = normal.normal()
    if max(abs(v * normal) for v in offsets) > tolerance:
        raise ValueError("Match Chain: original joints are not coplanar; no single plane to preserve.")
    return normal, mode, tolerance


def _planar_angle(a, b, normal):
    a, b = _project(a, normal), _project(b, normal)
    if min(a.length(), b.length()) <= _EPS:
        return 0.0
    a, b = a.normal(), b.normal()
    return math.atan2(normal * (a ^ b), max(-1.0, min(1.0, a * b)))


def _rotate_basis(basis, normal, angle):
    rotation = om.MQuaternion(angle, normal)
    return [tuple(om.MVector(*axis).rotateBy(rotation)) for axis in basis]


def _best_planar_angle(original, desired, normal):
    # Best-fit final control orientation, restricted to rotation about
    # the original plane normal. No out-of-plane twist.
    cosine = sine = 0.0
    for a, b in zip(original, desired):
        a, b = _project(om.MVector(*a), normal), _project(om.MVector(*b), normal)
        cosine += a * b
        sine += normal * (a ^ b)
    return math.atan2(sine, cosine)


def _solve(root, goal, directions, lengths, bend, normal, initial):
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
    # Two segments: analytic in-plane solution, keeping the original bend side.
    if len(lengths) == 2:
        a, b = lengths
        d = max(abs(a - b), min(a + b, distance))
        original_axis = _unit(initial[-1] - root, directions[0])
        original_side = normal ^ original_axis
        side = normal ^ axis
        if (initial[1] - root) * original_side < 0.0:
            side = -side
        if d <= _EPS:
            return [om.MVector(root), root + side * a, om.MVector(root)]
        along = (a * a - b * b + d * d) / (2.0 * d)
        height = math.sqrt(max(0.0, a * a - along * along))
        return [om.MVector(root), root + axis * along + side * height, root + axis * d]
    # A perfectly straight seed can stall when the goal is nearer.
    if len(lengths) > 1 and all((direction ^ axis).length() < _EPS for direction in directions):
        side = normal ^ axis
        if bend * side < 0.0:
            side = -side
        for i in range(1, len(points) - 1):
            points[i] += side * (0.1 * sum(lengths) * math.sin(math.pi * i / len(lengths)))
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
    original_bases = [_world_axes(joint) for joint in joints]
    normal, plane_mode, plane_tol = _chain_plane(initial, original_bases[0], lengths)
    initial_dirs = [(b - a).normal() for a, b in zip(initial, initial[1:])]
    directions = [_unit(_project(v, normal), fallback)
                  for v, fallback in zip(vectors, initial_dirs)]
    bases = [_axis_mapping(_world_axes(src), basis)[2]
             for (src, _), basis in zip(pairs, original_bases)]
    root, goal = initial[0], positions[-1]
    projected_goal = root + _project(goal - root, normal)
    off_plane = abs((goal - root) * normal)
    solved = _solve(root, projected_goal, directions, lengths,
                    initial[1] - root, normal, initial)
    # Rotate each original basis around the fixed plane normal only.
    # Unlike a free world-space swing, this preserves the bend plane and
    # prevents introducing axial twist just to match the source axes.
    saved = {joint: cmds.getAttr(joint + ".rotate")[0] for joint in joints}
    try:
        for i, joint in enumerate(joints):
            if i == len(joints) - 1:
                angle = _best_planar_angle(original_bases[i], bases[i], normal)
            else:
                angle = _planar_angle(initial_dirs[i], solved[i + 1] - solved[i], normal)
            _set_rotation(joint, _quaternion(_rotate_basis(original_bases[i], normal, angle)))
            if i == len(joints) - 1:
                continue
            for _ in range(4):
                actual = _position(joints[i + 1]) - _position(joint)
                desired = solved[i + 1] - _position(joint)
                correction = _planar_angle(actual, desired, normal)
                if abs(correction) <= _EPS:
                    break
                _set_rotation(joint, _quaternion(_rotate_basis(_world_axes(joint), normal, correction)))
        final = [_position(joint) for joint in joints]
        plane_error = max(abs((p - root) * normal) for p in final)
        length_error = max(abs((b - a).length() - length)
                           for a, b, length in zip(final, final[1:], lengths))
        root_error = (final[0] - root).length()
        if max(plane_error, length_error, root_error) > plane_tol:
            raise RuntimeError("Match Chain: plane/length/root preservation failed: {:.8g} / {:.8g} / {:.8g}".format(
                plane_error, length_error, root_error))
    except Exception:
        for joint in joints:
            cmds.setAttr(joint + ".rotate", *saved[joint], type="double3")
        raise
    error = (final[-1] - goal).length()
    projected_error = (final[-1] - projected_goal).length()
    if off_plane > plane_tol:
        cmds.warning("Match Chain: goal is outside the original plane by {:.6g}; using its projection.".format(off_plane))
    if projected_error > plane_tol:
        cmds.warning("Match Chain projected end residual: {:.6g} (chain reach or transform basis).".format(projected_error))
    if context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"], context["target_namespace"])
    return {"matched": len(joints), "end_control": controls[-1],
            "end_joint": joints[-1], "end_distance": error,
            "solver_residual": (solved[-1] - projected_goal).length(),
            "projected_end_distance": projected_error, "goal_off_plane": off_plane,
            "plane_mode": plane_mode, "plane_normal": tuple(normal),
            "max_plane_error": plane_error, "max_length_error": length_error,
            "root_distance": root_error,
            "rotation_only": True}
