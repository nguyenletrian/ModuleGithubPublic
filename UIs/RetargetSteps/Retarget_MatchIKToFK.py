"""Match an IK goal and pole vector onto a three-object FK/joint chain."""
import itertools
import math
import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match IK to FK"
ROLES = ("Rig", "Anim", "REF")
_KEYS = ("ik", "pole", "start", "middle", "end")
_EPS = 1e-8
_TOL = 1e-5


def DefaultSetting():
    return dict(source_role="Rig", target_role="Rig", mirror=False,
                **{key: "" for key in _KEYS})


def NormalizeSettings(settings):
    data = DefaultSetting()
    for key in _KEYS:
        data[key] = str(settings.get(key) or "").strip()
    for key in ("source_role", "target_role"):
        data[key] = str(settings.get(key) or data[key])
        if data[key] not in ROLES:
            raise ValueError(LABEL + ": choose Rig, Anim or REF.")
    data["mirror"] = bool(settings.get("mirror", False))
    return data


def Fields():
    return [("Namespace", "source_role", "choice", ROLES),
            ("IK Control", "ik", "ik_chain_pick"),
            ("Pole Vector", "pole", "ik_chain_pick"),
            ("Namespace", "target_role", "choice", ROLES),
            ("Start", "start", "ik_chain_pick"),
            ("Middle", "middle", "ik_chain_pick"),
            ("End", "end", "ik_chain_pick"),
            ("Mirror", "mirror", "bool")]


def _namespace(role, context):
    refs = context.get("reference_namespaces") or {}
    if role == "Rig":
        ns = context.get("target_namespace") or refs.get("new_rig")
    elif role == "Anim":
        ns = context.get("source_namespace_animation") or refs.get("old_animations")
    elif role == "REF":
        if context.get("reference_pose_loaded") is False:
            raise ValueError(LABEL + ": Reference Pose has not been imported.")
        ns = context.get("reference_pose_namespace") or refs.get("reference_pose")
    else:
        ns = None
    if not ns:
        raise ValueError(LABEL + ": namespace unavailable: " + role)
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


def _solve_two(root, goal, pole, initial):
    """Solve two fixed-length segments in the plane defined by Goal and PV."""
    a, b = [(q - p).length() for p, q in zip(initial, initial[1:])]
    if min(a, b) <= _EPS:
        raise ValueError(LABEL + ": coincident Affect objects.")
    delta = goal - root
    distance = delta.length()
    axis = _unit(delta, _unit(initial[-1] - root, initial[1] - root))
    bend = _project(pole - root, axis)
    if bend.length() <= _EPS:
        raise ValueError(LABEL + ": Pole Vector lies on the IK axis.")
    side = bend.normal()
    normal = (axis ^ side).normal()
    reach = max(abs(a - b), min(a + b, distance))
    if reach <= _EPS:
        mid = root + side * a
    else:
        along = (a*a - b*b + reach*reach) / (2.0 * reach)
        height = math.sqrt(max(0.0, a*a - along*along))
        mid = root + axis * along + side * height
    return [root, mid, root + axis * reach], normal, (a, b)


def _validate(ik, pole, chain):
    nodes = [ik, pole] + list(chain)
    if len(set(nodes)) != 5:
        raise ValueError(LABEL + ": choose five distinct objects.")
    for node in nodes:
        if cmds.nodeType(node) not in ("joint", "transform"):
            raise ValueError(LABEL + ": expected a joint or transform: " + node)
    for index, node in enumerate(chain):
        if index and not node.startswith(chain[index - 1] + "|"):
            raise ValueError(LABEL + ": Affect must follow one hierarchy, Start to End.")
        if any(source.startswith(node + "|") for source in (ik, pole)):
            raise ValueError(LABEL + ": IK/Pole cannot be descendants of Affect.")
        for axis in "XYZ":
            if not cmds.getAttr(node + ".rotate" + axis, settable=True):
                raise ValueError(LABEL + ": rotation is not settable: " + node)


def _frame(direction, normal):
    x = direction.normal()
    z = _project(normal, x).normal()
    y = (z ^ x).normal()
    return om.MMatrix([*x, 0.0, *y, 0.0, *z, 0.0, 0, 0, 0, 1])


def _plan(ik, pole, chain):
    _validate(ik, pole, chain)
    initial = [_position(node) for node in chain]
    goal, pv = _position(ik), _position(pole)
    solved, normal, lengths = _solve_two(initial[0], goal, pv, initial)
    original = [_world_axes(node) for node in chain]
    old_normal, defined = _plane_normal(initial, original[0])
    # Preserve each control's own local aim/twist convention while rotating
    # the original chain plane onto the pole-defined plane.
    bases = []
    for i in range(2):
        before = initial[i+1] - initial[i]
        after = solved[i+1] - solved[i]
        delta = _frame(before, old_normal).inverse() * _frame(after, normal)
        bases.append([tuple(om.MVector(*v) * delta) for v in original[i]])
    bases.append(_axis_mapping(_world_axes(ik), original[-1])[2])
    return dict(ik=ik, pole=pole, chain=chain, goal=goal, solved=solved,
                lengths=lengths, normal=normal, bases=bases)


def _apply(plan):
    chain, solved, bases = plan["chain"], plan["solved"], plan["bases"]
    tolerance = max(_TOL, sum(plan["lengths"]) * 1e-7)
    for i, node in enumerate(chain):
        _set_rotation(node, _quaternion(bases[i]))
        if i == 2:
            break
        child = chain[i+1]
        for _ in range(6):
            actual = _position(child) - _position(node)
            desired = solved[i+1] - _position(node)
            if min(actual.length(), desired.length()) <= _EPS:
                break
            actual, desired = actual.normal(), desired.normal()
            if (actual - desired).length() <= _EPS:
                break
            swing = actual.rotateTo(desired)
            basis = [tuple(om.MVector(*v).rotateBy(swing)) for v in _world_axes(node)]
            _set_rotation(node, _quaternion(basis))
    final = [_position(node) for node in chain]
    length_error = max(abs((q-p).length()-length)
                       for p,q,length in zip(final, final[1:], plan["lengths"]))
    apply_error = max((p-q).length() for p,q in zip(final, solved))
    if max(length_error, apply_error) > tolerance:
        raise RuntimeError(LABEL + ": cannot match with rotation only (length {:.6g}, position {:.6g}).".format(length_error, apply_error))
    error = (final[-1] - plan["goal"]).length()
    if error > tolerance:
        cmds.warning(LABEL + ": IK goal outside reach; residual {:.6g}.".format(error))
    return {"matched": 3, "end_distance": error, "max_length_error": length_error,
            "max_apply_error": apply_error, "rotation_only": True,
            "ik": plan["ik"], "pole": plan["pole"], "affect": list(chain)}


def Run(settings, context):
    data = NormalizeSettings(settings)
    if not any(data[key] for key in _KEYS):
        return {"matched": 0}
    if not all(data[key] for key in _KEYS):
        raise ValueError(LABEL + ": Pick IK Control, Pole Vector, Start, Middle and End.")
    source_ns = _namespace(data["source_role"], context)
    target_ns = _namespace(data["target_role"], context)
    def resolve(names):
        return [rt.resolve(source_ns if i < 2 else target_ns, name)
                for i, name in enumerate(names)]
    nodes = resolve([data[key] for key in _KEYS])
    chains = [nodes]
    if data["mirror"]:
        names = [rt.leaf(node) for node in nodes]
        opposite = [_mirror_name(name) for name in names]
        if any(a == b for a, b in zip(names, opposite)):
            raise ValueError(LABEL + ": Mirror needs a side name on all five objects.")
        chains.append(resolve(opposite))
    used = set()
    plans = []
    for ik, pole, *chain in chains:
        if used.intersection(chain):
            raise ValueError(LABEL + ": mirrored Affect overlaps original.")
        used.update(chain)
        plans.append(_plan(ik, pole, chain))
    # Capture both sides before writing; restore every Affect on failure.
    saved = {node: cmds.getAttr(node + ".rotate")[0] for node in used}
    try:
        results = [_apply(plan) for plan in plans]
        if context.get("pairs") and context.get("bind"):
            context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                              context["target_namespace"])
    except Exception:
        for plan in plans:
            for node in plan["chain"]:
                cmds.setAttr(node + ".rotate", *saved[node], type="double3")
        raise
    if len(results) == 1:
        return results[0]
    return {"matched": sum(r["matched"] for r in results), "mirror": True,
            "chains": results, "end_distance": max(r["end_distance"] for r in results),
            "rotation_only": True}
