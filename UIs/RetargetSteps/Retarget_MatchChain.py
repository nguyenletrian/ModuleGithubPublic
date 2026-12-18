"""Rotate-plane IK pose match to the last control, with control-chain pole guidance."""
import itertools
import math
import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match Like IK"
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
              "to_role": data.get("to_role") or "REF",
              "mirror": bool(data.get("mirror", False)), "pairs": pairs}
    for key in ("from_role", "to_role"):
        if result[key] not in ROLES:
            raise ValueError("Match Like IK: choose a common namespace for each column.")
        for pair in pairs:
            pair[key] = result[key]
    return result


def DefaultSetting():
    return NormalizeSettings({})


def Fields():
    return [("Mirror", "mirror", "bool"),
            ("Chain (root to end)", "pairs", "match_rotate_pairs")]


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


def _precise_swing(actual, desired):
    """Shortest arc without Maya rotateTo's near-parallel angular dead zone."""
    cross = actual ^ desired
    sine = cross.length()
    cosine = max(-1.0, min(1.0, actual * desired))
    if sine > 1e-15:
        axis = cross * (1.0 / sine)
        half = 0.5 * math.atan2(sine, cosine)
        scale = math.sin(half)
        return om.MQuaternion(axis.x * scale, axis.y * scale,
                              axis.z * scale, math.cos(half))
    if cosine >= 0.0:
        return om.MQuaternion()
    # Opposite vectors have no unique shortest axis. Choose a stable one.
    axes = (om.MVector(1, 0, 0), om.MVector(0, 1, 0), om.MVector(0, 0, 1))
    axis = (actual ^ min(axes, key=lambda v: abs(v * actual))).normal()
    return om.MQuaternion(axis.x, axis.y, axis.z, 0.0)


def _solve_linear3(matrix, rhs):
    """Small pivoted linear solve, in ordinary Python double precision."""
    rows = [list(row) + [value] for row, value in zip(matrix, rhs)]
    for i in range(3):
        pivot = max(range(i, 3), key=lambda j: abs(rows[j][i]))
        if abs(rows[pivot][i]) < 1e-30:
            return None
        rows[i], rows[pivot] = rows[pivot], rows[i]
        divisor = rows[i][i]
        rows[i] = [value / divisor for value in rows[i]]
        for j in range(3):
            if i != j:
                factor = rows[j][i]
                rows[j] = [a - factor*b for a, b in zip(rows[j], rows[i])]
    return [row[3] for row in rows]


def _local_delta(columns, error):
    """Damped least squares; choose the smallest local Euler correction."""
    scale = max(col * col for col in columns)
    if scale <= 1e-30:
        return None
    # J J^T is rank deficient for a single fixed-length segment.
    # Damping keeps the radial null direction stable.
    vectors = [tuple(col) for col in columns]
    matrix = [[sum(v[i]*v[j] for v in vectors) +
               (scale*1e-8 if i == j else 0.0)
               for j in range(3)] for i in range(3)]
    dual = _solve_linear3(matrix, tuple(error))
    if dual is None:
        return None
    return [sum(a*b for a,b in zip(col, dual)) for col in vectors]


def _refine_local_rotation(joint, child, goal, tolerance):
    """Correct the actual child position through local rotate channels.

    Bypass world Euler/quaternion conversions for very small corrections,
    including joints with jointOrient, rotateAxis and parent transforms.
    No translation, scale, jointOrient or hierarchy edits.
    """
    plug = joint + ".rotate"
    probe = 0.05  # degrees; large enough to measure Maya's real response
    for _ in range(8):
        base = list(cmds.getAttr(plug)[0])
        position = _position(child)
        error = goal - position
        if error.length() <= tolerance:
            return
        columns = []
        try:
            for axis in range(3):
                plus, minus = list(base), list(base)
                plus[axis] += probe
                minus[axis] -= probe
                cmds.setAttr(plug, *plus, type="double3")
                p = _position(child)
                cmds.setAttr(plug, *minus, type="double3")
                q = _position(child)
                columns.append((p-q) * (0.5/probe))
        finally:
            cmds.setAttr(plug, *base, type="double3")
        delta = _local_delta(columns, error)
        if delta is None:
            return
        # Backtracking accepts only a measured improvement; never drift
        # away from the initial axis mapping to chase a radial residual.
        largest = max(abs(value) for value in delta)
        if largest > 5.0:
            delta = [value * (5.0/largest) for value in delta]
        improved = False
        for factor in (1.0, 0.5, 0.25, 0.125):
            candidate = [a + factor*b for a,b in zip(base, delta)]
            cmds.setAttr(plug, *candidate, type="double3")
            if (goal - _position(child)).length() < error.length():
                improved = True
                break
        if not improved:
            cmds.setAttr(plug, *base, type="double3")
            return


def _project(vector, normal):
    return vector - normal * (vector * normal)


def _plane_normal(points, axes):
    offsets = [p - points[0] for p in points[1:]]
    crosses = [a ^ b for i, a in enumerate(offsets) for b in offsets[i + 1:]]
    normal = max(crosses, key=lambda v: v.length()) if crosses else om.MVector()
    if normal.length() > _EPS:
        return normal.normal(), True
    axis = max(offsets, key=lambda v: v.length()).normal()
    normal = max((_project(om.MVector(*v), axis) for v in axes),
                 key=lambda v: v.length())
    return normal.normal(), False


def _solve(root, goal, controls, initial, lengths, control_axes, joint_axes):
    """Analytic rotate-plane IK for two bones; planar FABRIK for longer chains."""
    total = sum(lengths)
    lower = max(0.0, 2.0 * max(lengths) - total)
    delta = goal - root
    distance = delta.length()
    fallback = _unit(initial[-1] - root, initial[1] - root)
    axis = _unit(delta, fallback)
    control_normal, control_defined = _plane_normal(controls, control_axes)
    original_normal, _ = _plane_normal(initial, joint_axes)
    reference_normal = control_normal if control_defined else original_normal
    # Nearest feasible plane: contains the root-to-goal axis.
    normal = _project(reference_normal, axis)
    if normal.length() <= _EPS:
        normal = _project(original_normal, axis)
    if normal.length() <= _EPS:
        normal = max((_project(om.MVector(*v), axis) for v in joint_axes),
                     key=lambda v: v.length())
    normal = normal.normal()
    side = normal ^ axis
    control_axis = _unit(controls[-1] - controls[0], axis)
    bend = om.MVector()
    for p in controls[1:-1]:
        candidate = _project(p - controls[0], control_axis)
        if candidate.length() > bend.length():
            bend = candidate
    sign = bend * side
    if abs(sign) <= _EPS:
        sign = max((p - root for p in initial[1:-1]),
                   key=lambda v: abs(v * side), default=om.MVector()) * side
    if sign < 0.0:
        side = -side
    reach = max(lower, min(total, distance))
    end = root + axis * reach
    if len(lengths) == 1:
        return [root, end], normal, reference_normal, control_defined
    if len(lengths) == 2:
        a, b = lengths
        if reach <= _EPS:
            middle = root + side * a
        else:
            along = (a*a - b*b + reach*reach) / (2.0 * reach)
            height = math.sqrt(max(0.0, a*a - along*along))
            middle = root + axis * along + side * height
        return [root, middle, end], normal, reference_normal, control_defined
    if reach >= total - _EPS:
        points = [root]
        for length in lengths:
            points.append(points[-1] + axis * length)
        return points, normal, reference_normal, control_defined
    if lower > _EPS and reach <= lower + _EPS:
        longest = max(range(len(lengths)), key=lambda i: lengths[i])
        points = [root]
        for i, length in enumerate(lengths):
            points.append(points[-1] + axis * length * (1 if i == longest else -1))
        return points, normal, reference_normal, control_defined
    # Seed the redundant chain with the control chain's shape.
    source_side = control_normal ^ control_axis
    source_span = (controls[-1] - controls[0]).length()
    lateral_sign = 1.0 if bend * source_side >= 0.0 else -1.0
    points = [root]
    count = len(lengths)
    for i, p in enumerate(controls[1:-1], 1):
        offset = p - controls[0]
        fraction = (offset * control_axis / source_span
                    if source_span > _EPS else i / count)
        lateral = offset * source_side * lateral_sign
        if bend.length() <= _EPS:
            lateral = 0.1 * total * math.sin(math.pi * i / count)
        points.append(root + axis * (reach * fraction) + side * lateral)
    points.append(end)
    tol = max(_TOL, total * 1e-8)
    for _ in range(512):
        points[-1] = end
        for i in range(count - 1, -1, -1):
            points[i] = points[i+1] + _unit(points[i] - points[i+1], -axis) * lengths[i]
        points[0] = root
        for i, length in enumerate(lengths):
            points[i+1] = points[i] + _unit(points[i+1] - points[i], axis) * length
        if (points[-1] - end).length() <= tol:
            break
    return points, normal, reference_normal, control_defined


def _mirror_name(name):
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


def Run(settings, context):
    data = NormalizeSettings(settings)
    pairs = []
    for item in data["pairs"]:
        source, target = item["from"].strip(), item["to"].strip()
        if not source and not target:
            continue
        if not source or not target:
            raise ValueError("Match Like IK: complete both columns or leave the row empty.")
        pairs.append((rt.resolve(_namespace(data["from_role"], context), source),
                      rt.resolve(_namespace(data["to_role"], context), target)))
    if not pairs:
        return {"matched": 0}
    chains = [pairs]
    if data["mirror"]:
        opposite = [(_mirror_name(rt.leaf(src)), _mirror_name(rt.leaf(dst)))
                    for src, dst in pairs]
        changed = [(a != rt.leaf(src), b != rt.leaf(dst))
                   for (a, b), (src, dst) in zip(opposite, pairs)]
        if any(a or b for a, b in changed):
            if not all(a and b for a, b in changed):
                raise ValueError("Match Like IK: Mirror requires side names on every Source and Affect object.")
            from_ns = _namespace(data["from_role"], context)
            to_ns = _namespace(data["to_role"], context)
            chains.append([(rt.resolve(from_ns, a), rt.resolve(to_ns, b))
                           for a, b in opposite])
    used = set()
    for chain in chains:
        _validate_chain(chain)
        targets = {dst for _, dst in chain}
        if targets & used:
            raise ValueError("Match Like IK: mirrored chain overlaps the original Affect objects.")
        used.update(targets)
    # Mirror is one operation: if either chain fails, restore both sides.
    saved = {node: cmds.getAttr(node + ".rotate")[0] for chain in chains
             for _, node in chain}
    try:
        results = [_run_chain(chain) for chain in chains]
        if context.get("pairs") and context.get("bind"):
            context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"], context["target_namespace"])
    except Exception:
        for chain in chains:
            for _, node in chain:
                cmds.setAttr(node + ".rotate", *saved[node], type="double3")
        raise
    if len(results) == 1:
        return results[0]
    return {"matched": sum(item["matched"] for item in results),
            "mirror": True, "chains": results,
            "end_distance": max(item["end_distance"] for item in results),
            "max_length_error": max(item["max_length_error"] for item in results),
            "max_plane_error": max(item["max_plane_error"] for item in results),
            "rotation_only": True}


def _validate_chain(pairs):
    if len(pairs) < 2:
        raise ValueError("Match Like IK: add at least two pairs in root-to-end order.")
    controls, joints = zip(*pairs)
    if len(set(controls)) != len(controls) or len(set(joints)) != len(joints) or set(controls) & set(joints):
        raise ValueError("Match Like IK: repeated or overlapping chain objects.")
    for i, joint in enumerate(joints):
        if cmds.nodeType(joint) not in ("joint", "transform"):
            raise ValueError("Match Like IK Affect must be a joint or FK control transform: " + joint)
        if i and not joint.startswith(joints[i - 1] + "|"):
            raise ValueError("Match Like IK Affect must follow one hierarchy, root to end.")
        for axis in "XYZ":
            if not cmds.getAttr(joint + ".rotate" + axis, settable=True):
                raise ValueError("Match Like IK rotation is not settable: " + joint)



def _run_chain(pairs):
    controls, joints = zip(*pairs)
    # Capture source and initial target goals before any scene changes.
    positions = [_position(node) for node in controls]
    initial = [_position(node) for node in joints]
    lengths = [(b - a).length() for a, b in zip(initial, initial[1:])]
    if min(lengths) <= _EPS:
        raise ValueError("Match Like IK: coincident consecutive Affect objects.")
    original_bases = [_world_axes(joint) for joint in joints]
    control_bases = [_world_axes(control) for control in controls]
    bases = [_axis_mapping(src, dst)[2]
             for src, dst in zip(control_bases, original_bases)]
    root, goal = initial[0], positions[-1]
    if max((p - positions[0]).length() for p in positions[1:]) <= _EPS:
        raise ValueError("Match Like IK: control chain has no measurable direction.")
    solved, normal, reference_normal, control_defined = _solve(
        root, goal, positions, initial, lengths, control_bases[0], original_bases[0])
    tolerance = max(_TOL, sum(lengths) * 1e-7)
    saved = {joint: cmds.getAttr(joint + ".rotate")[0] for joint in joints}
    try:
        for i, joint in enumerate(joints):
            # Closest mapped control orientation, then minimal swing to
            # satisfy the IK direction while keeping the reference twist.
            _set_rotation(joint, _quaternion(bases[i]))
            if i == len(joints) - 1:
                break
            child = joints[i+1]
            for _ in range(12):
                actual = _position(child) - _position(joint)
                desired = solved[i+1] - _position(joint)
                if min(actual.length(), desired.length()) <= _EPS:
                    break
                # Check position-space residual, not an angular threshold
                # whose physical error varies with the length of the limb.
                if (actual - desired).length() <= tolerance * 0.1:
                    break
                actual, desired = actual.normal(), desired.normal()
                swing = _precise_swing(actual, desired)
                basis = [tuple(om.MVector(*v).rotateBy(swing)) for v in _world_axes(joint)]
                _set_rotation(joint, _quaternion(basis))
            if (_position(child) - solved[i+1]).length() > tolerance * 0.1:
                _refine_local_rotation(joint, child, solved[i+1], tolerance * 0.1)
        final = [_position(joint) for joint in joints]
        plane_error = max(abs((p - root) * normal) for p in final)
        length_error = max(abs((b - a).length() - length)
                           for a, b, length in zip(final, final[1:], lengths))
        root_error = (final[0] - root).length()
        solve_error = max((p - q).length() for p, q in zip(final, solved))
        if max(plane_error, length_error, root_error, solve_error) > tolerance:
            worst = max(range(len(final)), key=lambda i: (final[i] - solved[i]).length())
            residuals = ", ".join("{}={:.8g}".format(rt.leaf(node), (p-q).length())
                                  for node,p,q in zip(joints, final, solved))
            raise RuntimeError("Match Like IK: cannot apply IK solution with rotation only: plane {:.8g}, length {:.8g}, root {:.8g}, solve {:.8g}, tolerance {:.8g}, worst {} | residuals: {}".format(
                plane_error, length_error, root_error, solve_error, tolerance, joints[worst], residuals))
    except Exception:
        for joint in joints:
            cmds.setAttr(joint + ".rotate", *saved[joint], type="double3")
        raise
    error = (final[-1] - goal).length()
    plane_angle = math.degrees(math.acos(min(1.0, max(0.0, abs(normal * reference_normal)))))
    if error > tolerance:
        cmds.warning("Match Like IK: end residual {:.6g} (reach or solver tolerance).".format(error))
    return {"matched": len(joints), "end_control": controls[-1],
            "end_joint": joints[-1], "end_affect": joints[-1], "end_distance": error,
            "solver_end_distance": (solved[-1] - goal).length(),
            "plane_mode": "control_plane" if control_defined else "original_joint_plane_fallback",
            "plane_normal": tuple(normal), "plane_angle_degrees": plane_angle,
            "fit_mode": "rotate_plane_ik",
            "pair_distances": [(p - c).length() for p, c in zip(final, positions)],
            "max_plane_error": plane_error, "max_length_error": length_error,
            "root_distance": root_error, "max_apply_error": solve_error,
            "rotation_only": True}
