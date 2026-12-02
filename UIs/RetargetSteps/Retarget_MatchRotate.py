"""Match world position, orientation and mapped world scale per pair."""
import itertools
import math
import re

import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_RetargetV2 as rt

LABEL = "Match Transform"
_AXES = "XYZ"
_ANGLE_TOLERANCE = 0.01
_MAX_PASSES = 6
_POSITION_TOLERANCE = 1e-5
_SCALE_TOLERANCE = 1e-5
_SCALE_EPSILON = 1e-10


def PairData(pair):
    return {"from_role": pair.get("from_role") or "REF",
            "from": str(pair.get("from") or ""),
            "to_role": pair.get("to_role") or "Rig",
            "to": str(pair.get("to") or ""),
            # Old Match Rotate JSON contains no channel flags: R only.
            "position": bool(pair.get("position", False)),
            "rotate": bool(pair.get("rotate", True)),
            "scale": bool(pair.get("scale", False))}


ROLES = ("Rig", "Anim", "REF")
MIXED_ROLE = "Mixed (legacy)"


def NormalizeSettings(settings):
    """Promote common legacy pair roles; preserve genuinely mixed old profiles."""
    data = dict(settings or {})
    raw_pairs = data.get("pairs", [PairData({})])
    pairs = [PairData(pair) for pair in raw_pairs]
    normalized = {"mirror": bool(data.get("mirror", True)), "pairs": pairs}
    for key, fallback in (("from_role", "REF"), ("to_role", "Rig")):
        shared = data.get(key)
        if shared not in ROLES and shared != MIXED_ROLE:
            roles = list(dict.fromkeys(pair[key] for pair in pairs))
            shared = roles[0] if len(roles) == 1 else (MIXED_ROLE if roles else fallback)
        if shared == MIXED_ROLE:
            roles = list(dict.fromkeys(pair[key] for pair in pairs))
            if len(roles) <= 1:
                shared = roles[0] if roles else fallback
        normalized[key] = shared
        if shared != MIXED_ROLE:
            for pair in pairs:
                pair.pop(key, None)
    return normalized


def DefaultSetting():
    return NormalizeSettings({"from_role": "REF", "to_role": "Rig",
                              "mirror": True, "pairs": [PairData({})]})


def Fields():
    return [("Mirror", "mirror", "bool"),
            ("Transform Pairs", "pairs", "match_rotate_pairs")]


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


def _resolve_pairs(settings, context):
    """Resolve enabled channels and mirror the same flags to opposite pairs."""
    settings = NormalizeSettings(settings)
    pairs = settings.get("pairs") or []
    if not isinstance(pairs, list) or not pairs:
        raise ValueError("Match Transform: add at least one Source / Affect pair.")
    result = []
    inputs = []
    for index, raw in enumerate(pairs, start=1):
        if not isinstance(raw, dict):
            raise ValueError("Invalid Match Transform pair: " + str(index))
        pair = PairData(raw)
        flags = {key: pair[key] for key in ("position", "rotate", "scale")}
        if not any(flags.values()):
            continue
        source = pair["from"].strip()
        target = pair["to"].strip()
        if not source or not target:
            raise ValueError("Match Transform Pair {}: select Source and Affect.".format(index))
        from_role = settings["from_role"]
        to_role = settings["to_role"]
        from_ns = _namespace(pair["from_role"] if from_role == MIXED_ROLE else from_role, context)
        to_ns = _namespace(pair["to_role"] if to_role == MIXED_ROLE else to_role, context)
        resolved = (rt.resolve(from_ns, source), rt.resolve(to_ns, target), flags)
        result.append(resolved)
        inputs.append((from_ns, to_ns, resolved))

    if settings.get("mirror", True):
        explicit_targets = {target for _, target, _ in result}
        for from_ns, to_ns, (source, target, flags) in inputs:
            source_name, target_name = rt.leaf(source), rt.leaf(target)
            opposite_target = _mirror_name(target_name)
            if opposite_target == target_name:
                continue
            mirror_target = rt.resolve(to_ns, opposite_target)
            if mirror_target in explicit_targets:
                continue
            opposite_source = _mirror_name(source_name)
            if opposite_source == source_name:
                raise ValueError("Mirror needs a recognizable Source-side name: " +
                                 source_name)
            result.append((rt.resolve(from_ns, opposite_source), mirror_target, dict(flags)))
    return result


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


def _orientation_error(actual, desired):
    dot = abs(sum(a * b for a, b in zip(
        (actual.x, actual.y, actual.z, actual.w),
        (desired.x, desired.y, desired.z, desired.w))))
    return math.degrees(2.0 * math.acos(min(1.0, max(0.0, dot))))


def _world_position(node):
    return tuple(cmds.xform(node, query=True, worldSpace=True, translation=True))


def _world_scale(node):
    """World axis lengths, including parent scale; direction sign is not scale."""
    matrix = cmds.xform(node, query=True, worldSpace=True, matrix=True)
    return tuple(math.sqrt(sum(matrix[i * 4 + j] ** 2 for j in range(3)))
                 for i in range(3))


def _scale_error(actual, desired):
    return max(abs(a - b) / max(1.0, abs(b)) for a, b in zip(actual, desired))


def _errors(goal):
    target = goal["target"]
    return {
        "position": math.dist(_world_position(target), goal["position"])
                    if goal["position"] is not None else 0.0,
        "rotate": _orientation_error(rt._rotation(target), goal["rotation"])
                  if goal["rotation"] is not None else 0.0,
        "scale": _scale_error(_world_scale(target), goal["scale"])
                 if goal["scale"] is not None else 0.0,
    }


def _matched(errors):
    return (errors["position"] <= _POSITION_TOLERANCE
            and errors["rotate"] <= _ANGLE_TOLERANCE
            and errors["scale"] <= _SCALE_TOLERANCE)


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
            raise ValueError("Match Transform: cannot map a zero-length scale axis: " + plug)
        changes.append((plug, local * desired[i] / actual[i]))
    for plug, value in changes:
        cmds.setAttr(plug, value)


def _apply_goals(pending):
    """Fixed goals, saved pair order and correction passes across dependencies."""
    for pass_index in range(_MAX_PASSES):
        for goal in pending:
            target = goal["target"]
            errors = _errors(goal)
            if goal["rotation"] is not None and errors["rotate"] > _ANGLE_TOLERANCE:
                values = rt._euler_angles(goal["rotation"],
                                          cmds.getAttr(target + ".rotateOrder"))
                cmds.xform(target, worldSpace=True, rotation=values)
            if goal["scale"] is not None:
                if _scale_error(_world_scale(target), goal["scale"]) > _SCALE_TOLERANCE:
                    _apply_scale(target, goal["scale"])
            # Rotate/scale pivots can change position; set position last.
            if goal["position"] is not None:
                if math.dist(_world_position(target), goal["position"]) > _POSITION_TOLERANCE:
                    cmds.xform(target, worldSpace=True, translation=goal["position"])
        if all(_matched(_errors(goal)) for goal in pending):
            return pass_index + 1
    return _MAX_PASSES


def Run(settings, context):
    pending = []
    used = set()
    for source, target, flags in _resolve_pairs(settings, context):
        if source == target or target in used:
            raise ValueError("Invalid or repeated Affect: " + target)
        used.add(target)
        # Only the selected P/R/S channels must be writable.
        for key, channel in (("position", "translate"), ("rotate", "rotate"), ("scale", "scale")):
            if flags[key]:
                for axis in _AXES:
                    plug = target + "." + channel + axis
                    if not cmds.getAttr(plug, settable=True):
                        raise ValueError("Match Transform channel is locked/connected: " + plug)
        order, signs, basis = (None, None, None)
        mapping = {}
        if flags["rotate"] or flags["scale"]:
            order, signs, basis = _axis_mapping(_world_axes(source), _world_axes(target))
            mapping = {_AXES[i]: ("+" if signs[i] > 0 else "-") + _AXES[order[i]]
                       for i in range(3)}
        scale = None
        if flags["scale"]:
            source_scale = _world_scale(source)
            target_scale = _world_scale(target)
            if min(source_scale + target_scale) <= _SCALE_EPSILON:
                raise ValueError("Match Transform: zero-length world scale axis in {} or {}".format(source, target))
            scale = tuple(source_scale[order[i]] for i in range(3))
        pending.append({
            "source": source, "target": target, "flags": flags, "axes": mapping,
            "position": _world_position(source) if flags["position"] else None,
            "rotation": _quaternion(basis) if flags["rotate"] else None,
            "scale": scale,
        })

    if not pending:
        return {"matched": 0, "unmatched": 0, "passes": 0}
    passes = _apply_goals(pending)
    results = []
    for goal in pending:
        source, target = goal["source"], goal["target"]
        mapping = goal["axes"]
        errors = _errors(goal)
        matched = _matched(errors)
        if not matched:
            cmds.warning("Match Transform: {} P error {:.6g}, R error {:.4f} deg, S error {:.6g}".format(
                rt.leaf(target), errors["position"], errors["rotate"], errors["scale"]))
        print("[Match Transform] {} -> {} | {} | P {:.6g} | R {:.4f} deg | S {:.6g}".format(
            rt.leaf(source), rt.leaf(target),
            ", ".join("{}:{}".format(axis, mapping[axis]) for axis in _AXES) if mapping else "position only",
            errors["position"], errors["rotate"], errors["scale"]))
        results.append({"from": source, "to": target, "axes": mapping,
                        "channels": goal["flags"], "error_degrees": errors["rotate"],
                        "position_error": errors["position"], "scale_error": errors["scale"],
                        "matched": matched})

    if context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                          context["target_namespace"])
    context["rotate_matches"] = results  # Preserve legacy context consumers.
    context["transform_matches"] = results
    matched = sum(item["matched"] for item in results)
    return {"matched": matched, "unmatched": len(results) - matched,
            "mapping": "automatic axes", "passes": passes,
            "max_error_degrees": max(item["error_degrees"] for item in results),
            "max_position_error": max(item["position_error"] for item in results),
            "max_scale_error": max(item["scale_error"] for item in results)}
