"""Match selected transforms to a source world matrix in explicit Pair order."""
import re

import maya.cmds as cmds
import NLTA_RetargetV2 as rt

LABEL = "Match Transform (Matrix)"


def PairData(pair):
    return {"from_role": pair.get("from_role") or "REF",
            "from": str(pair.get("from") or ""),
            "to_role": pair.get("to_role") or "Rig",
            "to": str(pair.get("to") or ""),
            "mirror": bool(pair.get("mirror", True))}


def DefaultSetting():
    return {"pairs": [PairData({})]}


def Fields():
    return [("Transform Pairs", "pairs", "match_rotate_pairs")]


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


def _mirror_pair(pair, source, target, context):
    source_name, target_name = rt.leaf(source), rt.leaf(target)
    opposite_source = _mirror_name(source_name)
    opposite_target = _mirror_name(target_name)
    # Only expand an actual side-to-side pair; never write a center target twice.
    if opposite_source == source_name or opposite_target == target_name:
        return None
    try:
        return (rt.resolve(_namespace(pair["from_role"], context), opposite_source),
                rt.resolve(_namespace(pair["to_role"], context), opposite_target))
    except ValueError as exc:
        print("[Match Transform] Skip Mirror: {} -> {} ({})".format(
            opposite_source, opposite_target, exc))
        return None


def Run(settings, context):
    pairs = settings.get("pairs") or []
    if not pairs:
        raise ValueError("Match Transform: add at least one From / To pair.")
    originals = []
    for raw in pairs:
        pair = PairData(raw)
        source = rt.resolve(_namespace(pair["from_role"], context), pair["from"])
        target = rt.resolve(_namespace(pair["to_role"], context), pair["to"])
        if source == target:
            continue
        originals.append((pair, source, target))

    # Explicit pairs take priority over automatic mirrors.
    explicit_targets = {target for _, _, target in originals}
    mirrored_targets = set()
    resolved = []
    for pair, source, target in originals:
        resolved.append((source, target))
        if pair["mirror"]:
            opposite = _mirror_pair(pair, source, target, context)
            if opposite:
                mirrored_source, mirrored_target = opposite
                if (mirrored_source != mirrored_target and
                        mirrored_target not in explicit_targets and
                        mirrored_target not in mirrored_targets):
                    resolved.append(opposite)
                    mirrored_targets.add(mirrored_target)

    # Read the current world matrix immediately before each write. Respect
    # the UI order, including dependencies across separate DAG branches.
    for source, target in resolved:
        matrix = cmds.xform(source, query=True, worldSpace=True, matrix=True)
        cmds.xform(target, worldSpace=True, matrix=matrix)
        print("[Match Transform] {} -> {}".format(rt.leaf(source), rt.leaf(target)))

    if resolved and context.get("pairs") and context.get("bind"):
        context["bind"] = rt.capture_bind(context["pairs"], context["source_namespace"],
                                          context["target_namespace"])
    return {"matched": len(resolved)}
