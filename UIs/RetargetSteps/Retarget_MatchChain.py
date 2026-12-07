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


def _solve(root, goal, directions, lengths, normal, initial):
    """Progressive planar fit: preserve source directions, reduce end error.

    Optimize independent world segment angles, not a root-to-goal aim.
    Distal segments are less expensive to rotate than proximal segments.
    Soft guides distribute the end correction along the original shape.
    """
    count = len(lengths)
    total = sum(lengths)
    reference = [om.MVector(root)]
    for direction, length in zip(directions, lengths):
        reference.append(reference[-1] + direction * length)
    residual = goal - reference[-1]
    guides = [p + residual * ((i / count) ** 2)
              for i, p in enumerate(reference)]
    guides[-1] = om.MVector(goal)
    # Endpoint is the primary positional objective; early segment
    # directions have greater regularization, avoiding a straight aim.
    weights = [0.0] + [1.0 + 3.0 * (i / count) ** 2
                       for i in range(1, count)] + [64.0]
    stiffness = [8.0 * (1.0 - i / max(1, count - 1)) ** 2 + 0.5
                 for i in range(count)]
    axis = _unit(goal - root, directions[0])
    original_side = normal * ((initial[1] - root) ^ (initial[-1] - root))
    def points_for(dirs):
        points = [om.MVector(root)]
        for direction, length in zip(dirs, lengths):
            points.append(points[-1] + direction * length)
        return points

    def valid(points):
        if count != 2 or abs(original_side) <= _EPS:
            return True
        side = normal * ((points[1] - root) ^ (points[-1] - root))
        return original_side * side >= -_EPS

    def cost(dirs, points):
        position = sum(w * (p - g).length() ** 2
                       for w, p, g in zip(weights, points, guides))
        rotation = sum(k * length ** 2 * (d - ref).length() ** 2
                       for k, length, d, ref in zip(stiffness, lengths, dirs, directions))
        return position + rotation

    # A second seed from the original chain helps retain the original
    # bend side even when the control directions are initially straight.
    seeds = [list(directions),
             [(b - a).normal() for a, b in zip(initial, initial[1:])]]
    best = None
    for seed in seeds:
        dirs = seed[:]
        points = points_for(dirs)
        if not valid(points):
            continue
        score = cost(dirs, points)
        for _ in range(192):
            improvement = 0.0
            # Distal first; solve each segment against all remaining
            # guides with an exact one-angle least-squares update.
            for i in reversed(range(count)):
                vector = directions[i] * (stiffness[i] * lengths[i])
                segment = dirs[i] * lengths[i]
                for j in range(i + 1, count + 1):
                    vector += (guides[j] - points[j] + segment) * weights[j]
                wanted = _unit(_project(vector, normal), dirs[i])
                angle = _planar_angle(dirs[i], wanted, normal)
                if abs(angle) <= _EPS:
                    continue
                # Bounded corrections also avoid abrupt changes near
                # a singular straight or fully folded pose.
                angle = max(-math.pi / 12.0, min(math.pi / 12.0, angle))
                for _ in range(12):
                    candidate = dirs[:]
                    candidate[i] = dirs[i].rotateBy(om.MQuaternion(angle, normal)).normal()
                    new_points = points_for(candidate)
                    new_score = cost(candidate, new_points)
                    if valid(new_points) and new_score < score:
                        improvement += score - new_score
                        dirs, points, score = candidate, new_points, new_score
                        break
                    angle *= 0.5
            if improvement <= max(1e-12, total * total * 1e-12):
                break
        if best is None or score < best[0]:
            best = (score, points)
    return best[1] if best is not None else points_for(seeds[-1])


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
    solved = _solve(root, projected_goal, directions, lengths, normal, initial)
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
            "fit_mode": "progressive_direction_fit",
            "pair_distances": [(p - c).length() for p, c in zip(final, positions)],
            "direction_corrections_degrees": [math.degrees(_planar_angle(ref, b - a, normal))
                for ref, a, b in zip(directions, final, final[1:])],
            "max_plane_error": plane_error, "max_length_error": length_error,
            "root_distance": root_error,
            "rotation_only": True}
