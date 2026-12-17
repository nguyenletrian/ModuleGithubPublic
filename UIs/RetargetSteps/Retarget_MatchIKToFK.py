"""Match an IK control and pole vector to a three-object FK/joint pose."""
import itertools
import math
import re
import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match FK to IK"
ROLES = ("Rig", "Anim", "REF")
_KEYS = ("start", "middle", "end", "ik", "pole")
_EPS = 1e-8


def DefaultSetting():
    return dict(source_role="Rig", target_role="Rig", mirror=False,
                direction="fk_to_ik", **{key: "" for key in _KEYS})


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
            ("Start", "start", "ik_chain_pick"),
            ("Middle", "middle", "ik_chain_pick"),
            ("End", "end", "ik_chain_pick"),
            ("Namespace", "target_role", "choice", ROLES),
            ("IK Control", "ik", "ik_chain_pick"),
            ("Pole Vector", "pole", "ik_chain_pick"),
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


def _pole_position(start, middle, end, current, fallback_axes):
    """Project the elbow/knee off the chord; preserve the existing PV distance."""
    upper, lower = (middle-start).length(), (end-middle).length()
    if min(upper, lower) <= _EPS:
        raise ValueError(LABEL + ": coincident consecutive Source objects.")
    chord = end-start
    # An exactly folded chain has no unique root-to-end axis.
    axis = _unit(chord, middle-start)
    bend = _project(middle-start, axis)
    if bend.length() <= _EPS:
        bend = _project(current-middle, axis)
    if bend.length() <= _EPS:
        bend = max((_project(v, axis) for v in fallback_axes),
                   key=lambda v: v.length())
    distance = (current-middle).length()
    if distance <= _EPS:
        distance = (upper+lower)*0.5
    return middle+bend.normal()*distance


def _validate(chain, ik, pole):
    nodes = list(chain)+[ik,pole]
    if len(set(nodes)) != 5:
        raise ValueError(LABEL + ": choose five distinct objects.")
    for node in nodes:
        if cmds.nodeType(node) not in ("joint", "transform"):
            raise ValueError(LABEL + ": expected a joint or transform: " + node)
    for node, channels in ((ik, ("translate", "rotate")), (pole, ("translate",))):
        for channel in channels:
            for axis in "XYZ":
                if not cmds.getAttr(node+"."+channel+axis, settable=True):
                    raise ValueError(LABEL + ": channel not settable: "+node+"."+channel+axis)


def _plan(chain, ik, pole):
    _validate(chain, ik, pole)
    start, middle, end = [_position(node) for node in chain]
    axes = _world_axes(chain[0])
    position = _pole_position(start, middle, end, _position(pole),
                              [om.MVector(*v) for v in axes])
    rotation = _quaternion(_axis_mapping(_world_axes(chain[-1]), _world_axes(ik))[2])
    return dict(chain=chain, ik=ik, pole=pole, goal=end, pv=position, rotation=rotation)


def Run(settings, context):
    data = NormalizeSettings(settings)
    if not any(data[key] for key in _KEYS):
        return {"matched": 0}
    if not all(data[key] for key in _KEYS):
        raise ValueError(LABEL + ": Pick Start, Middle, End, IK Control and Pole Vector.")
    source_ns = _namespace(data["source_role"], context)
    target_ns = _namespace(data["target_role"], context)
    def resolve(names):
        return [rt.resolve(source_ns if i < 3 else target_ns, name)
                for i, name in enumerate(names)]
    nodes = resolve([data[key] for key in _KEYS])
    chains = [nodes]
    if data["mirror"]:
        names = [rt.leaf(node) for node in nodes]
        opposite = [_mirror_name(name) for name in names]
        if any(a == b for a,b in zip(names, opposite)):
            raise ValueError(LABEL + ": Mirror needs a side name on all five objects.")
        chains.append(resolve(opposite))

    plans = []
    used = set()
    sources = {node for nodes in chains for node in nodes[:3]}
    for nodes in chains:
        chain, ik, pole = nodes[:3], nodes[3], nodes[4]
        if used.intersection((ik,pole)) or sources.intersection((ik,pole)):
            raise ValueError(LABEL + ": repeated or overlapping Affect objects.")
        used.update((ik,pole))
        plans.append(_plan(chain, ik, pole))

    # Snapshot the source pose for both sides before moving any IK controls.
    operations = []
    saved = {}
    for plan in plans:
        ik, pole = plan["ik"], plan["pole"]
        operations.extend([(ik, plan["goal"], plan["rotation"]),
                           (pole, plan["pv"], None)])
        for node, channels in ((ik, ("translate","rotate")), (pole, ("translate",))):
            saved[node] = {channel: cmds.getAttr(node+"."+channel)[0] for channel in channels}
    operations.sort(key=lambda item: item[0].count("|"))
    try:
        for node, position, rotation in operations:
            if rotation is not None:
                _set_rotation(node, rotation)
            cmds.xform(node, ws=True, translation=tuple(position))
        results = []
        for plan in plans:
            end_error = (_position(plan["ik"])-plan["goal"]).length()
            pole_error = (_position(plan["pole"])-plan["pv"]).length()
            actual = rt._rotation(plan["ik"])
            desired = plan["rotation"]
            dot = abs(sum(getattr(actual,k)*getattr(desired,k) for k in "xyzw"))
            angle = math.degrees(2*math.acos(min(1.0, dot)))
            if max(end_error, pole_error) > 1e-4 or angle > 0.01:
                raise RuntimeError(LABEL + ": controls did not reach requested pose.")
            results.append(dict(matched=2, ik=plan["ik"], pole=plan["pole"],
                                end_distance=end_error, pole_distance=pole_error,
                                rotation_error_degrees=angle))
        if context.get("pairs") and context.get("bind"):
            context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                              context["target_namespace"])
    except Exception:
        for node, _, _ in operations:
            for channel, value in saved[node].items():
                cmds.setAttr(node+"."+channel, *value, type="double3")
        raise
    if len(results) == 1:
        return results[0]
    return {"matched": sum(r["matched"] for r in results), "mirror": True, "chains": results}
