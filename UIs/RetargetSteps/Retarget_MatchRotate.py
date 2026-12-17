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
# Require a clear signed axis on both rigs before trusting a bone segment.
_CHAIN_AXIS_MIN_DOT = 0.95
_CHAIN_AXIS_MIN_MARGIN = 0.25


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
            continue  # Incomplete pairs are optional placeholders.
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


def _axis_mapping(source_axes, target_axes, required=None):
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
            if required is not None:
                target_axis, source_axis, sign = required
                if order[target_axis] != source_axis or signs[target_axis] != sign:
                    continue
            basis = _mapped_basis(source_axes, order, signs)
            score = sum(sum(a * b for a, b in zip(basis[i], target_axes[i]))
                        for i in range(3))
            if best is None or score > best[0] + 1e-12:
                best = (score, order, signs, basis)
    return best[1], best[2], best[3]



def _mapped_basis(source_axes, order, signs):
    return tuple(tuple(signs[i] * x for x in source_axes[order[i]])
                 for i in range(3))


def _segment_axis(axes, start, end):
    delta = tuple(b - a for a, b in zip(start, end))
    length = math.sqrt(sum(x*x for x in delta))
    if length <= _SCALE_EPSILON:
        return None
    dots = tuple(sum(a*b for a, b in zip(axis, delta)) / length for axis in axes)
    ranked = sorted(range(3), key=lambda i: abs(dots[i]), reverse=True)
    first, second = ranked[:2]
    if (abs(dots[first]) < _CHAIN_AXIS_MIN_DOT or
            abs(dots[first]) - abs(dots[second]) < _CHAIN_AXIS_MIN_MARGIN):
        return None
    return first, (1 if dots[first] >= 0 else -1)


def _chain_requirement(parent, child):
    """Return (target axis, source axis, sign) from corresponding segments."""
    source = _segment_axis(parent["source_axes"], parent["source_pos"], child["source_pos"])
    target = _segment_axis(parent["target_axes"], parent["target_pos"], child["target_pos"])
    if source is None or target is None:
        return None
    return target[0], source[0], target[1] * source[1]


def _mapping_satisfies(mapping, required):
    i, j, sign = required
    return mapping[0][i] == j and mapping[1][i] == sign


def _quarter_turn(a, b):
    """A proper signed permutation with trace 1 differs by exactly 90 degrees."""
    return sum(a[1][i] * b[1][i] for i in range(3)
               if a[0][i] == b[0][i]) == 1


def _chain_axis_plans(records, joint_children):
    """Resolve rotation axes using a snapshot of the paired source-joint graph.

    An isolated segment is not enough evidence to change generic Match Transform.
    Two consecutive, unbranched source edges must agree on their signed forward
    axes, inferred independently in both rigs. At a terminal joint, only
    propagate a consistent upstream mapping to repair a 90-degree forward swap.
    Branches, ambiguous axes, incomplete chains and scale-only pairs retain the
    existing closest-orientation rule. No names or rig-specific axes are assumed.
    """
    plans = {}
    reasons = {}
    unique_sources = {}
    duplicates = set()
    for record in records:
        src, dst = record["source"], record["target"]
        plans[dst] = _axis_mapping(record["source_axes"], record["target_axes"])
        reasons[dst] = "closest"
        if record["flags"]["rotate"] and src in joint_children:
            if src in unique_sources:
                duplicates.add(src)
            unique_sources[src] = record
    for src in duplicates:
        unique_sources.pop(src, None)

    # The joint hierarchy determines topology; explicitly paired target controls
    # need not be direct DAG children (rigs often have intermediate offsets).
    edges = {}
    previous = {}
    for src, record in unique_sources.items():
        children = joint_children[src]
        if len(children) != 1 or children[0] not in unique_sources:
            continue
        child = children[0]
        required = _chain_requirement(record, unique_sources[child])
        if required is not None:
            edges[src] = (child, required)
            previous[child] = src

    supported = set()
    for src, (child, required) in edges.items():
        if child in edges and edges[child][1] == required:
            supported.update((src, child))

    for src in sorted(supported):
        record = unique_sources[src]
        dst = record["target"]
        required = edges[src][1]
        if not _mapping_satisfies(plans[dst], required):
            plans[dst] = _axis_mapping(record["source_axes"], record["target_axes"], required)
            reasons[dst] = "chain forward"

    # End controls have no reliable outgoing target segment. Use two upstream
    # edges only when both resolved maps agree and the nearest map swaps the
    # known forward axis by a quarter turn. Do not infer through branch joints.
    for src, record in unique_sources.items():
        children = joint_children[src]
        if children and not (len(children) == 1 and
                             children[0] not in unique_sources and
                             not joint_children.get(children[0], (None,))):
            continue
        parent = previous.get(src)
        grandparent = previous.get(parent)
        if parent not in supported or grandparent not in supported:
            continue
        required = edges[parent][1]
        if edges[grandparent][1] != required:
            continue
        dst = record["target"]
        parent_plan = plans[unique_sources[parent]["target"]]
        grandparent_plan = plans[unique_sources[grandparent]["target"]]
        if (parent_plan[:2] != grandparent_plan[:2] or
                _mapping_satisfies(plans[dst], required) or
                not _quarter_turn(plans[dst], parent_plan)):
            continue
        order, signs = parent_plan[:2]
        plans[dst] = (order, signs, _mapped_basis(record["source_axes"], order, signs))
        reasons[dst] = "chain tip"

    return plans, reasons


def _capture_axis_plans(resolved):
    records = []
    joint_children = {}
    for source, target, flags in resolved:
        if not (flags["rotate"] or flags["scale"]):
            continue
        record = {"source": source, "target": target, "flags": flags,
                  "source_axes": _world_axes(source), "target_axes": _world_axes(target)}
        if flags["rotate"] and cmds.nodeType(source) == "joint":
            record.update(source_pos=_world_position(source), target_pos=_world_position(target))
            if source not in joint_children:
                joint_children[source] = tuple(cmds.listRelatives(
                    source, children=True, fullPath=True, type="joint") or ())
        records.append(record)
    # An unmapped joint end marker can still be the tip's sole child.
    # Query only these immediate children, not the rest of the skeleton.
    for children in list(joint_children.values()):
        if len(children) == 1 and children[0] not in joint_children:
            joint_children[children[0]] = tuple(cmds.listRelatives(
                children[0], children=True, fullPath=True, type="joint") or ())
    return _chain_axis_plans(records, joint_children)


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
    resolved = _resolve_pairs(settings, context)
    for source, target, flags in resolved:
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
    axis_plans, axis_reasons = _capture_axis_plans(resolved)
    for source, target, flags in resolved:
        order, signs, basis = (None, None, None)
        mapping = {}
        if flags["rotate"] or flags["scale"]:
            order, signs, basis = axis_plans[target]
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
            "axis_method": axis_reasons.get(target, "position only"),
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
        print("[Match Transform] {} -> {} | {} ({}) | P {:.6g} | R {:.4f} deg | S {:.6g}".format(
            rt.leaf(source), rt.leaf(target),
            ", ".join("{}:{}".format(axis, mapping[axis]) for axis in _AXES) if mapping else "position only",
            goal["axis_method"], errors["position"], errors["rotate"], errors["scale"]))
        results.append({"from": source, "to": target, "axes": mapping,
                        "axis_method": goal["axis_method"],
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
