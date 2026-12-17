"""Retarget PySide inline ordered modules embedded in the NLTA Tools form.

Each step's settings and local move up/down controls live in a collapsible card.
The V2 engine remains shared; reference assets can use distinct namespaces.
"""
import copy
import importlib.util
import json
import math
import os
import re
import tempfile
from pathlib import Path
import traceback
import uuid

import maya.cmds as cmds
import maya.mel as mel
import maya.OpenMayaUI as omui
import NLTA_RetargetV2 as rt

# Maya keeps libraries in sys.modules even after the Shelf downloads new files.
# Reload the shared engine with the UI so both use the same revision.
rt = importlib.reload(rt)
if not callable(getattr(rt, "filename_namespace", None)):
    raise ImportError("Retarget engine is outdated: {}. Synchronize Libs/NLTA_RetargetV2.py and reopen Retarget.".format(
        getattr(rt, "__file__", "<unknown>")))
print("[NLTA Retarget] Engine reloaded: " + str(rt.__file__))

try:
    from PySide6 import QtWidgets, QtCore, QtGui
    from shiboken6 import getCppPointer
except ImportError:
    from PySide2 import QtWidgets, QtCore, QtGui
    from shiboken2 import getCppPointer


UIs = {}
_STATE = {"steps": [], "path": "", "context": {}, "general": {},
          "expanded": {}, "selected_id": None, "folder_profile": ""}
STEP_FILES = (
    ("RenameFBX", "Retarget_RenameFBX.py"),
    ("Scale", "Retarget_Scale.py"),
    ("ScaleFromObjectDistance", "Retarget_ScaleFromObjectDistance.py"),
    ("MatchTransform", "Retarget_MatchTransform.py"),
    ("MatchSavedMatrix", "Retarget_MatchSavedMatrix.py"),
    ("Transform", "Retarget_Transform.py"),  # Legacy kind: Extra Transform.
    ("SetValue", "Retarget_SetValue.py"),
    ("CopyAttribute", "Retarget_CopyAttribute.py"),
    ("OffsetPosition", "Retarget_OffsetPosition.py"),
    ("Mapping", "Retarget_Mapping.py"),
    ("MatchRotatePair", "Retarget_MatchRotatePair.py"),
    ("MatchRotate", "Retarget_MatchRotate.py"),
    ("MatchChain", "Retarget_MatchChain.py"),
    ("MatchIKToFK", "Retarget_MatchIKToFK.py"),
    ("CreateJoint", "Retarget_CreateJoint.py"),
    ("PoleVector", "Retarget_PoleVector.py"),
    ("Connect", "Retarget_Connect.py"),
    ("Import", "Retarget_Import.py"),
    ("RefMatchToAnim", "Retarget_RefMatchToAnim.py"),
    ("MoveToFrame", "Retarget_MoveToFrame.py"),
    ("AddKey", "Retarget_AddKey.py"),
    ("Constraint", "Retarget_Constraint.py"),
    ("Bake", "Retarget_Bake.py"),
    ("CleanAnimation", "Retarget_CleanAnimation.py"),
    ("Clean", "Retarget_Clean.py"),
    ("Script", "Retarget_Script.py"),
    ("PythonFile", "Retarget_PythonFile.py"),
    ("Save", "Retarget_Save.py"),
    ("Group", "Retarget_Group.py"),
)
STEP_MAP = dict(STEP_FILES, Rotate="Retarget_Rotate.py", Note="Retarget_Note.py",
                Animation="Retarget_Animation.py")
# This identifier is accepted only while migrating older saved JSONs.
LEGACY_STEP_MAP = dict(STEP_MAP, Reference="Retarget_Reference.py")


def _module(kind):
    """Load only a whitelisted step module, relative to this file."""
    if kind not in STEP_MAP:
        raise ValueError("Unknown Retarget step: " + str(kind))
    path = Path(__file__).resolve().parent / "RetargetSteps" / STEP_MAP[kind]
    if not path.is_file():
        raise FileNotFoundError("Missing Retarget submodule: " + str(path))
    spec = importlib.util.spec_from_file_location("NLTA_Retarget_" + kind,
                                                  str(path))
    if spec is None or spec.loader is None:
        raise ImportError("Cannot load Retarget module: " + str(path))
    module = importlib.util.module_from_spec(spec)
    # Compile the source, not __pycache__ bytecode. This also avoids Maya
    # reusing an older step implementation after a repository update.
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    required = ("LABEL", "DefaultSetting", "Fields")
    if kind not in ("Note", "Group"):
        required += ("Run",)
    missing = [name for name in required
               if not hasattr(module, name) or
               (name != "LABEL" and not callable(getattr(module, name)))]
    if missing:
        raise ImportError(
            "Retarget step {!r} is outdated or incomplete: {}. "
            "Missing: {}. Update the entire UIs/RetargetSteps folder "
            "together with UIs/Retarget.py, then reopen the tool.".format(
                kind, path, ", ".join(missing)))
    return module


def _new_step(kind, order):
    module = _module(kind)
    # Every card is an independent module instance; its display name is not a key.
    identifier = uuid.uuid4().hex
    while any(item["id"] == identifier for item in _STATE["steps"]):
        identifier = uuid.uuid4().hex
    return {"id": identifier, "kind": kind,
            "name": module.LABEL, "order": int(order), "enabled": kind != "Note",
            "group_id": "", "apply_files": [], "data": module.DefaultSetting()}


def _default_steps():
    steps = [_new_step(kind, (index + 1) * 10)
             for index, (kind, _) in enumerate(STEP_FILES) if kind not in ("Note", "Group", "Import", "RefMatchToAnim")]
    # Optional modules require an object/file or a later Bake stage.
    for step in steps:
        if step["kind"] in ("RenameFBX", "ScaleFromObjectDistance", "Bake", "MoveToFrame", "AddKey", "CleanAnimation", "Clean", "PythonFile", "Transform",
                            "OffsetPosition", "SetValue", "CopyAttribute", "MatchTransform", "MatchRotatePair", "MatchRotate", "MatchChain", "MatchIKToFK", "CreateJoint", "MatchSavedMatrix", "PoleVector", "Connect", "Constraint"):
            step["enabled"] = False
    return steps


def _ordered_groups(records):
    ordered = sorted(records, key=lambda item: int(item["order"]))
    children = {}
    groups = {item["id"] for item in ordered if item.get("kind") == "Group"}
    for item in ordered:
        group = item.get("group_id")
        if group:
            if item.get("kind") == "Group" or group not in groups:
                raise ValueError("Invalid Retarget group membership: " + str(group))
            children.setdefault(group, []).append(item)
    result = []
    for item in ordered:
        if not item.get("group_id"):
            result.append(item)
            if item.get("kind") == "Group":
                result.extend(children.get(item["id"], []))
    return result


def _sorted_steps():
    return _ordered_groups(_STATE["steps"])


def _migrate_groups(records):
    """Keep old execution order; wrap consecutive equally filtered modules."""
    result = []
    previous = None
    migrated = False
    ordered = _ordered_groups(records)
    for item in ordered:
        if item["kind"] == "Note":
            migrated = True
            item = dict(item, kind="Group", name="Group" if item["name"] == "Note" else item["name"],
                        enabled=True, group_id="", apply_files=[])
        names = item.get("apply_files") or []
        if item["kind"] != "Group" and names:
            migrated = True
            if item.get("group_id"):
                raise ValueError("Grouped module has an obsolete individual Apply Files filter.")
            if previous is None or previous["apply_files"] != names:
                previous = {"id": uuid.uuid4().hex, "kind": "Group",
                            "name": "Animation Group", "enabled": True,
                            "group_id": "", "apply_files": list(names), "data": {"text": ""}}
                result.append(previous)
            item = dict(item, group_id=previous["id"], apply_files=[])
        else:
            previous = None
        result.append(item)
    if migrated or any(int(a["order"]) > int(b["order"]) for a, b in zip(result, result[1:])):
        for index, item in enumerate(result, 1):
            item["order"] = index * 10
    return result


def _execution_records(records):
    """Flatten groups into transient execution metadata, never module JSON."""
    groups = {item["id"]: item for item in records if item.get("kind") == "Group"}
    result = []
    for item in _ordered_groups(records):
        if item["kind"] in ("Group", "Note") or not item.get("enabled"):
            continue
        group = groups.get(item.get("group_id"))
        if group is not None:
            if not group.get("enabled"):
                continue
            item = dict(item, apply_files=list(group.get("apply_files") or []))
        result.append(item)
    # The flattened order is authoritative even for manually edited profiles.
    return [dict(item, order=(index + 1) * 10) for index, item in enumerate(result)]

def _general_defaults():
    """Fields owned by the main Retarget form, not an execution module."""
    return {
        "new_path": "", "new_namespace": rt.NEW_NS, "new_load_mode": "Import",
        "old_animations_path": "", "old_animations_mode": "File",
        "old_animations_namespace": rt.OLD_NS, "old_animations_load_mode": "Import",
        "old_animations_excluded": [],
        "reference_pose_path": "", "reference_pose_namespace": "RT_REF_POSE",
        "reference_pose_load_mode": "Import",
        "output_folder": "",
    }


def _normalize_general(data):
    defaults = _general_defaults()
    if isinstance(data, dict):
        normalized = dict(data)
        if "old_animations_path" not in normalized:
            normalized["old_animations_path"] = normalized.get("old_path", "")
        if "old_animations_namespace" not in normalized and "old_namespace" in normalized:
            normalized["old_animations_namespace"] = normalized["old_namespace"]
        defaults.update({key: value for key, value in normalized.items()
                         if key in defaults})
        for path_key, ns_key, fallback in (
            ("new_path", "new_namespace", rt.NEW_NS),
            ("old_animations_path", "old_animations_namespace", rt.OLD_NS),
            ("reference_pose_path", "reference_pose_namespace", "RT_REF_POSE"),
        ):
            path = str(defaults.get(path_key) or "").strip()
            if path and not str(normalized.get(ns_key) or "").strip():
                folder = (path_key == "old_animations_path" and
                          str(defaults["old_animations_mode"]).title() == "Folder")
                defaults[ns_key] = "" if folder else rt.filename_namespace(path, fallback)
        defaults["old_animations_excluded"] = _normalize_apply_files(
            defaults.get("old_animations_excluded"))
        for key in ("new_load_mode", "old_animations_load_mode", "reference_pose_load_mode"):
            defaults[key] = str(defaults.get(key) or "Import").strip().title()
    return defaults


def _root_general(settings):
    """Main form owns only rig, pose and output; group JSON owns animations."""
    return {key: value for key, value in _normalize_general(settings).items()
            if not key.startswith("old_animations_")}


def _group_general(general, group):
    data = _root_general(general)
    if group is not None:
        data.update({key: value for key, value in group.get("data", {}).items()
                     if key.startswith("old_animations_")})
    return _normalize_general(data)


def _group_clips(group):
    data = group.get("data", {})
    path = str(data.get("old_animations_path") or "").strip()
    if not path:
        return None  # An ordinary, non-looping group.
    mode = data.get("old_animations_mode", "File")
    if mode == "File" and not os.path.isfile(path):
        raise ValueError("Group {}: select an existing animation file.".format(group["name"]))
    if mode == "Folder" and not os.path.isdir(path):
        raise ValueError("Group {}: select an existing animation folder.".format(group["name"]))
    if mode not in ("File", "Folder"):
        raise ValueError("Group {}: invalid File / Folder mode.".format(group["name"]))
    files = rt.selected_animation_files(path, data.get("old_animations_excluded", []))
    return [clip for clip in files if _applies_to_clip(group, clip)]


def _migrate_animation_source(records):
    """Move legacy main-form source into groups without silently dropping modules."""
    general = _normalize_general(_STATE.get("general"))
    source = general["old_animations_path"]
    records = _ordered_groups(records)
    if source:
        settings = {key: value for key, value in general.items()
                    if key.startswith("old_animations_")}
        groups = [item for item in records if item["kind"] == "Group"]
        if not groups:
            # All legacy steps used to run once per clip. Preserve that behavior.
            identifier = uuid.uuid5(uuid.NAMESPACE_URL,
                "NLTA Retarget legacy " + "|".join(item["id"] for item in records)).hex
            owner = {"id": identifier, "kind": "Group", "name": "Old Animations",
                     "order": 0, "enabled": True, "group_id": "", "apply_files": [],
                     "data": dict(_module("Group").DefaultSetting(), **settings)}
            records = [owner] + [dict(item, group_id=identifier) for item in records]
        else:
            for owner in groups:
                if not owner.get("data", {}).get("old_animations_path"):
                    owner["data"].update(copy.deepcopy(settings))
                    # Convert the legacy Apply Files whitelist into checkbox exclusions.
                    if owner.get("apply_files"):
                        try:
                            files = rt.animation_files(source)
                        except (ValueError, OSError):
                            files = []
                        if files:
                            excluded = owner["data"].get("old_animations_excluded", [])
                            owner["data"]["old_animations_excluded"] = _normalize_apply_files(
                                excluded + [_animation_filename(clip) for clip in files
                                            if not _applies_to_clip(owner, clip)])
                            owner["apply_files"] = []
        for index, item in enumerate(records, 1):
            item["order"] = index * 10
    _STATE["general"] = _root_general(general)
    return _ordered_groups(records)


def _effective_general(settings, clip=None):
    """Resolve automatic folder namespaces for the current clip or first preview."""
    data = _normalize_general(settings)
    if not data["old_animations_namespace"]:
        source = data["old_animations_path"]
        if not clip and os.path.isdir(source):
            try:
                clips = rt.selected_animation_files(source, data["old_animations_excluded"])
                clip = clips[0] if clips else None
            except ValueError:
                pass
        data["old_animations_namespace"] = rt.filename_namespace(
            clip or (source if str(data["old_animations_mode"]).title() != "Folder" else ""), rt.OLD_NS)
    return data


def _general_context(settings, context):
    """Validate general metadata and initialize step context without imports."""
    data = _effective_general(settings, context.get("animation_path_override") or context.get("animation_path"))
    mode = str(data["old_animations_mode"] or "File").strip().title()
    if mode not in ("File", "Folder"):
        raise ValueError("Old Animations mode must be File or Folder.")
    namespaces = {}
    files = {}
    for role, path_key, namespace_key, load_key in (
        ("new_rig", "new_path", "new_namespace", "new_load_mode"),
        ("old_animations", "old_animations_path", "old_animations_namespace", "old_animations_load_mode"),
        ("reference_pose", "reference_pose_path", "reference_pose_namespace", "reference_pose_load_mode"),
    ):
        path = str(data.get(path_key) or "").strip()
        if (path and (role != "old_animations" or mode == "File")
                and not path.lower().endswith((".ma", ".mb", ".fbx"))):
            raise ValueError("{} must be a .ma, .mb or .fbx file.".format(
                role))
        namespace = str(data.get(namespace_key) or "").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", namespace):
            raise ValueError("Invalid Retarget namespace: " + namespace)
        if namespace == rt.CLIP_NS:
            raise ValueError("Namespace reserved for clips: " + namespace)
        namespaces[role] = namespace
        load_mode = data[load_key]
        if load_mode not in ("Import", "Reference"):
            raise ValueError("Invalid Retarget load mode: " + load_mode)
        record = {"path": path, "namespace": namespace, "load_mode": load_mode}
        if role == "old_animations":
            record["mode"] = mode
        files[role] = record
    used_namespaces = [record["namespace"] for record in files.values() if record["path"]]
    if len(set(used_namespaces)) != len(used_namespaces):
        raise ValueError("Each Retarget input must use a unique namespace.")
    context.update({
        "reference_files": files, "reference_namespaces": namespaces,
        "source_namespace": namespaces["reference_pose"] if not files["old_animations"]["path"] and files["reference_pose"]["path"] else namespaces["old_animations"],
        "target_namespace": namespaces["new_rig"],
        "reference_pose_namespace": namespaces["reference_pose"],
        "new_path": files["new_rig"]["path"],
        "old_animations_path": files["old_animations"]["path"],
        "old_animations_mode": mode,
        "old_animations_load_mode": data["old_animations_load_mode"],
        "old_animations_excluded": list(data["old_animations_excluded"]) if mode == "Folder" else [],
        "new_load_mode": data["new_load_mode"],
        "reference_pose_load_mode": data["reference_pose_load_mode"],
        "reference_pose_path": files["reference_pose"]["path"],
        "output_folder": str(data.get("output_folder") or "").strip(),
        "references_loaded": False,
    })
    return context


def _take_general(records, explicit=None):
    """Move obsolete Reference step values to the main form on legacy load."""
    general = _normalize_general(explicit)
    retained = []
    for record in records:
        if record.get("kind") == "Reference":
            previous = record.get("data") or {}
            general.update({key: value for key, value in
                            _normalize_general(previous).items()
                            if key in previous or (
                                key == "old_animations_path" and
                                "old_path" in previous) or (
                                key == "old_animations_namespace" and
                                "old_namespace" in previous)})
            continue
        retained.append(record)
    save = next((record for record in retained
                 if record.get("kind") == "Save"), None)
    if save and not general["output_folder"]:
        general["output_folder"] = str(
            (save.get("data") or {}).get("output") or "").strip()
    _STATE["general"] = general
    return retained


def _animation_filename(path):
    return str(path or "").strip().replace("\\", "/").rsplit("/", 1)[-1]


def _normalize_apply_files(value):
    if isinstance(value, str):
        value = re.split(r"[\r\n,;]+", value)
    names = []
    seen = set()
    for entry in value or []:
        name = _animation_filename(entry)
        if name and name.casefold() not in seen:
            names.append(name)
            seen.add(name.casefold())
    return names


def _applies_to_clip(item, clip):
    names = item.get("apply_files") or []
    if not names:
        return True
    filename = _animation_filename(clip).casefold()
    if not filename:
        return False
    stem = os.path.splitext(filename)[0]
    return any(name.casefold() == filename or
               (os.path.splitext(name)[1].lower() not in (".fbx", ".ma", ".mb")
                and name.casefold() == stem)
               for name in names)


def _validate_entries(records):
    if not isinstance(records, list):
        raise ValueError("Retarget profile steps must be a list.")
    cleaned = []
    ids = set()
    for index, item in enumerate(records):
        if not isinstance(item, dict) or item.get("kind") not in STEP_MAP:
            raise ValueError("Retarget profile contains an unknown step.")
        key = str(item.get("id") or uuid.uuid4().hex[:16])
        if key in ids:
            raise ValueError("Duplicate Retarget step ID: " + key)
        ids.add(key)
        old_kind = item["kind"]
        kind = "Import" if old_kind == "Animation" else old_kind
        defaults = _module(kind).DefaultSetting()
        settings = item.get("data", {})
        if not isinstance(settings, dict):
            raise ValueError("Invalid settings for step " + kind)
        defaults.update(settings)
        if kind == "Import":
            defaults = _module(kind).NormalizeSettings(settings if old_kind == "Import" else {})
        if kind == "Group":
            defaults.pop("old_animations_load_mode", None)
        if kind in ("RenameFBX", "Transform", "PoleVector", "CopyAttribute", "CreateJoint", "MatchSavedMatrix"):
            defaults = _module(kind).NormalizeSettings(settings)
        if kind == "Constraint":
            defaults = _module(kind).NormalizeSettings(defaults)
        if kind == "MatchIKToFK" and settings.get("direction") != "fk_to_ik":
            # The first revision exposed the same five names in reverse roles.
            settings = dict(settings, source_role=settings.get("target_role", "Rig"),
                            target_role=settings.get("source_role", "Rig"),
                            direction="fk_to_ik")
        if kind in ("MatchRotate", "MatchChain", "MatchIKToFK"):
            defaults = _module(kind).NormalizeSettings(settings)
        if kind == "SetValue" and "items" not in settings:
            defaults["items"] = ([{
                "source": settings.get("source", "Rig"),
                "object": settings.get("object", ""),
                "attribute": settings.get("attribute", ""),
                "value": settings.get("value", "0"),
                "mirror": bool(settings.get("mirror", False)),
            }] if any(key in settings for key in (
                "source", "object", "attribute", "value")) else [])
        if kind == "Scale":
            if "scale_target" not in settings:
                defaults["legacy_root_scale"] = True
            if "source_role" not in settings:
                defaults["source_role"] = (
                    "REF" if (_STATE.get("general") or {}).get(
                        "reference_pose_path") else "Anim")
        label = str(item.get("name") or _module(kind).LABEL)
        if kind == "Import" and label in ("Import", "Animation", "Load Animation"):
            label = "Import Animation"
        if kind == "Scale" and label in ("Scale", "Set Scale", "Match Scale"):
            label = "Scale From Objects Height"
        if kind == "Transform" and label == "Transform":
            label = "Extra Transform"
        if kind == "MatchRotatePair" and label in ("Match Rotate Pair", "MatchRotatePair"):
            label = "Match Rotate Vector"
        if kind == "MatchRotate":
            label = "Match Transform"
        if kind == "MatchTransform":
            label = "Match Transform (Matrix)"
        if kind == "MatchChain" and label in ("Match rotate IK", "Match IK to FK"):
            label = _module(kind).LABEL
        if kind == "MatchIKToFK":
            label = _module(kind).LABEL
        if kind == "Clean":
            label = "Clean Scene"
        if kind == "RenameFBX" and label == "Rename FBX Names":
            label = _module(kind).LABEL
        cleaned.append({
            "id": key, "kind": kind,
            "name": label,
            "order": int(item.get("order", (index + 1) * 10)),
            "enabled": kind != "Note" and bool(item.get("enabled", True)),
            "group_id": str(item.get("group_id") or ""),
            "apply_files": _normalize_apply_files(item.get("apply_files")) if kind != "Note" else [],
            "data": defaults,
        })
    return _migrate_groups(cleaned)


def _legacy_v2_profile(profile):
    """Migrate V2 data into current steps plus main form settings."""
    if profile.get("version") != 2:
        raise ValueError("Expected a version 2 Retarget profile.")
    values = copy.deepcopy(profile)
    refs = values.get("refs") or {}
    def ref(key):
        return values.get(key) or refs.get(key, "")
    _STATE["general"] = _normalize_general({
        "new_path": values.get("new_path", ""),
        "old_animations_path": values.get("animation")
                               or values.get("old_path", ""),
        "old_animations_mode": "File",
        "output_folder": values.get("output", ""),
    })
    steps = [_new_step("Rotate", step["order"])
             if step["kind"] == "MatchTransform" else step
             for step in _default_steps()]
    by_kind = {step["kind"]: step for step in steps}
    by_kind["Rotate"]["data"]["bind_frame"] = int(values.get("bind_frame", 0))
    by_kind["Scale"]["data"].update({
        key: ref(key) for key in ("old_low", "old_high", "new_low", "new_high")})
    by_kind["Scale"]["data"]["scale_attribute"] = values.get(
        "scale_attribute", "")
    by_kind["Scale"]["data"]["legacy_root_scale"] = True
    anchor = values.get("anchor", "Lowest").lower()
    by_kind["Rotate"]["data"].update({
        "old_anchor": ref("old_low") if anchor == "lowest" else ref("old_high"),
        "new_anchor": ref("new_low") if anchor == "lowest" else ref("new_high"),
        "old_low": ref("old_low"), "new_low": ref("new_low"),
        "old_forward": ref("old_forward"), "new_forward": ref("new_forward"),
        "up": values.get("up", "Y")})
    by_kind["Mapping"]["data"].update({
        "pairs": values.get("pairs", []),
        "match_world_bind": bool(values.get("match_world_bind", False))})
    steps.insert(0, _new_step("Import", 0))
    by_kind["Script"]["data"]["code"] = values.get("post_script", "")
    by_kind["Save"]["data"].update({
        "keep_sources": bool(values.get("keep_sources", False))})
    return steps


def _load_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("Retarget JSON must contain an object.")
    if payload.get("version") == 2:
        records = _legacy_v2_profile(payload)
    elif payload.get("version") == 3:
        records = payload.get("steps")
    else:
        raise ValueError("Expected Retarget profile version 2 or 3.")
    if not isinstance(records, list):
        raise ValueError("Retarget profile steps must be a list.")
    old_bind = next((
        item["data"]["bind_frame"] for item in records
        if isinstance(item, dict) and item.get("kind") == "Reference"
        and isinstance(item.get("data"), dict)
        and "bind_frame" in item["data"]), None)
    if payload.get("version") == 3:
        records = _take_general(records, payload.get("general"))
    cleaned = _validate_entries(records)
    if old_bind is not None:
        original_rotate = next(
            (item for item in records if item.get("kind") == "Rotate"), None)
        if original_rotate is not None and "bind_frame" not in (
                original_rotate.get("data") or {}):
            rotate = next((item for item in cleaned
                           if item["kind"] == "Rotate"), None)
            if rotate:
                rotate["data"]["bind_frame"] = int(old_bind)
    return cleaned


def _default_path():
    """Use RetargetData next to the current Maya scene, never userAppDir."""
    scene = cmds.file(query=True, sceneName=True) or ""
    if not scene:
        return ""
    return os.path.join(os.path.dirname(os.path.abspath(scene)),
                        "RetargetData", "Retarget.json")


def _folder_profile_path(folder):
    """Resolve a selected RetargetData directory or its immediate parent."""
    folder = os.path.abspath(os.path.expanduser(os.fspath(folder)))
    if not os.path.isdir(folder):
        raise NotADirectoryError("Retarget folder not found: " + folder)
    direct = os.path.join(folder, "Retarget.json")
    nested = os.path.join(folder, "RetargetData", "Retarget.json")
    for path in (direct, nested):
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "Retarget.json not found in the selected folder or its RetargetData subfolder: " + folder)


def _active_profile_path():
    """An explicitly loaded folder is the saved execution source until Save or Load."""
    return _STATE.get("folder_profile") or _default_path()


def _module_data_path(folder, kind):
    """Legacy per-type JSON location (for older RetargetData migrations)."""
    return os.path.join(folder, LEGACY_STEP_MAP[kind][:-3] + ".json")


def _instance_data_path(folder, kind, identifier):
    """Stable per-instance JSON; a UUID suffix prevents duplicate filenames."""
    identifier = str(identifier)
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
    if not identifier or len(identifier) > 64 or any(
            character not in allowed for character in identifier):
        raise ValueError("Unsafe Retarget module ID: " + identifier)
    return os.path.join(
        folder, LEGACY_STEP_MAP[kind][:-3] + "_" + identifier + ".json")


def _write_json(path, payload):
    """Atomically replace one JSON file after all data is serialized."""
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def _read_manifest(path=None):
    """Read only V7 execution metadata and general settings."""
    path = _active_profile_path() if path is None else path
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as stream:
        profile = json.load(stream)
    if profile.get("version") != 7:
        # Older formats must be migrated through their module JSON layout.
        return _read_profile(path)
    _STATE["general"] = _normalize_general(profile.get("general"))
    items = profile.get("steps")
    if not isinstance(items, list):
        raise ValueError("Retarget.json must contain a module list: " + path)
    seen = set()
    result = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in STEP_MAP:
            raise ValueError("Unknown module in Retarget.json: " + str(item))
        identifier = str(item.get("id", ""))
        _instance_data_path(os.path.dirname(path), item["kind"], identifier)
        if identifier in seen:
            raise ValueError("Duplicate module ID in Retarget.json: " +
                             identifier)
        if "order" not in item or "enabled" not in item:
            raise ValueError(
                "Retarget.json module lacks order or enabled: " + identifier)
        try:
            order = int(item["order"])
        except (ValueError, TypeError):
            raise ValueError(
                "Invalid order in Retarget.json for module: " + identifier)
        seen.add(identifier)
        label = str(item.get("name") or item["kind"])
        if item["kind"] == "Transform" and label == "Transform":
            label = "Extra Transform"
        if item["kind"] == "MatchRotatePair" and label in ("Match Rotate Pair", "MatchRotatePair"):
            label = "Match Rotate Vector"
        if item["kind"] == "MatchRotate":
            label = "Match Transform"
        if item["kind"] == "MatchTransform":
            label = "Match Transform (Matrix)"
        if item["kind"] == "Clean":
            label = "Clean Scene"
        result.append({
            "id": identifier,
            "kind": item["kind"],
            "name": label,
            "order": order,
            "enabled": item["kind"] != "Note" and bool(item["enabled"]),
            "group_id": str(item.get("group_id") or ""),
            "apply_files": _normalize_apply_files(item.get("apply_files")) if item["kind"] != "Note" else [],
        })
    return result


def _read_instance(item, path=None):
    """Resolve one saved module beside its manifest, never in another project."""
    if "data" in item:  # Compatibility for V2–V5 loaded profiles.
        return item
    path = _active_profile_path() if path is None else path
    folder = os.path.dirname(path)
    path = _instance_data_path(folder, item["kind"], item["id"])
    if not os.path.isfile(path):
        raise FileNotFoundError("Missing Retarget module JSON: " + path)
    with open(path, "r", encoding="utf-8") as stream:
        stored = json.load(stream)
    if (stored.get("version") != 3
            or stored.get("id") != item["id"]
            or stored.get("kind") != item["kind"]
            or not isinstance(stored.get("data"), dict)):
        raise ValueError("Invalid Retarget module JSON: " + path)
    record = dict(item)
    record["data"] = stored["data"]
    return record


def _write_profile(snapshot=None, verify=None):
    """Publish one consistent profile, or restore the previous JSON files.

    All module data is serialized before writing. The V7 manifest is written
    last, and an optional read-back verifier runs before the save commits.
    A failed write/verification restores every previously existing file.
    """
    source = snapshot if snapshot is not None else _STATE
    path = _default_path()
    if not path:
        raise ValueError(
            "Save the current Maya scene (.ma/.mb) before saving Retarget.")
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)

    previous_paths = set()
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as stream:
            previous = json.load(stream)
        if previous.get("version") in (6, 7):
            for entry in previous.get("steps", []):
                if (isinstance(entry, dict) and
                        entry.get("kind") in LEGACY_STEP_MAP):
                    previous_paths.add(_instance_data_path(
                        folder, entry["kind"], entry.get("id", "")))
        elif previous.get("version") in (4, 5):
            for entry in previous.get("steps", []):
                if (isinstance(entry, dict) and
                        entry.get("kind") in LEGACY_STEP_MAP):
                    previous_paths.add(_module_data_path(
                        folder, entry["kind"]))

    manifest = []
    instance_payloads = []
    current_paths = set()
    used_ids = set()
    for step in source["steps"]:
        file_path = _instance_data_path(folder, step["kind"], step["id"])
        if step["id"] in used_ids:
            raise ValueError("Duplicate Retarget module ID: " + step["id"])
        used_ids.add(step["id"])
        current_paths.add(file_path)
        manifest.append({
            "id": step["id"], "kind": step["kind"],
            "name": step["name"],
            "order": int(step["order"]),
            "enabled": bool(step["enabled"]),
            "group_id": str(step.get("group_id") or ""),
            "apply_files": list(step.get("apply_files") or []) if step["kind"] == "Group" else [],
        })
        instance_payloads.append((file_path, {
            "version": 3, "id": step["id"], "kind": step["kind"],
            "data": step["data"],
        }))

    expanded = {
        step["id"]: bool(source.get("expanded", {}).get(
            step["id"], step["kind"] == "Scale"))
        for step in source["steps"]
    }
    manifest_data = {
        "version": 7, "steps": manifest,
        "general": _root_general(source["general"]),
        "expanded": expanded,
    }

    # Reject invalid JSON values before any files are replaced.
    for _, payload in instance_payloads:
        json.dumps(payload, ensure_ascii=False, allow_nan=False)
    json.dumps(manifest_data, ensure_ascii=False, allow_nan=False)

    targets = [filename for filename, _ in instance_payloads] + [path]
    previous_bytes = {}
    for filename in targets:
        if os.path.isfile(filename):
            with open(filename, "rb") as stream:
                previous_bytes[filename] = stream.read()
        else:
            previous_bytes[filename] = None

    try:
        for filename, payload in instance_payloads:
            _write_json(filename, payload)
        # Only Retarget.json controls run order. Publish it last.
        _write_json(path, manifest_data)
        if verify is not None:
            verify(path, source)
    except Exception:
        # Module JSON and Retarget.json must not disagree after a failed
        # Save. Restore originals even if verification (not writing) failed.
        for filename in reversed(targets):
            previous_data = previous_bytes[filename]
            if previous_data is None:
                if os.path.isfile(filename):
                    os.remove(filename)
            else:
                rollback = filename + ".rollback"
                try:
                    with open(rollback, "wb") as stream:
                        stream.write(previous_data)
                    os.replace(rollback, filename)
                finally:
                    if os.path.exists(rollback):
                        os.remove(rollback)
        raise

    # Delete stale instance files only after the new profile is verified.
    for stale_path in sorted(previous_paths - current_paths):
        if os.path.isfile(stale_path):
            os.remove(stale_path)

    if snapshot is None:
        _STATE["path"] = path
        _STATE["folder_profile"] = ""
        _STATE["dirty"] = False
    return path


def _read_profile(path=None):
    """Load every instance JSON using the specified manifest directory."""
    path = _default_path() if path is None else path
    if not path or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as stream:
        profile = json.load(stream)
    version = profile.get("version")
    if version not in (4, 5, 6, 7):
        return _load_payload(profile)  # Older single-file V2/V3 profiles.

    expanded = profile.get("expanded", {})
    if not isinstance(expanded, dict):
        raise ValueError("Invalid Retarget.json expanded state: " + path)
    _STATE["expanded"] = {str(key): bool(value)
                          for key, value in expanded.items()}

    if version == 7:
        manifest = _read_manifest(path)
        return _validate_entries([_read_instance(item, path)
                                  for item in manifest])
    if version == 6:
        records = [_read_instance(item, path) for item in profile.get("steps", [])]
        return _validate_entries(_take_general(records))

    # Read the previous V4/V5 shared-per-type JSON format.
    metadata = profile.get("steps")
    if not isinstance(metadata, list):
        raise ValueError("Invalid Retarget.json module list: " + path)
    folder = os.path.dirname(path)
    per_kind = {}
    records = []
    for entry in metadata:
        if (not isinstance(entry, dict) or
                entry.get("kind") not in LEGACY_STEP_MAP):
            raise ValueError("Unknown module in Retarget.json: " + str(entry))
        kind = entry["kind"]
        if kind not in per_kind:
            data_path = _module_data_path(folder, kind)
            if not os.path.isfile(data_path):
                raise FileNotFoundError(
                    "Missing Retarget module settings: " + data_path)
            with open(data_path, "r", encoding="utf-8") as stream:
                saved = json.load(stream)
            expected = 1 if version == 4 else 2
            if saved.get("version") != expected or not isinstance(
                    saved.get("modules"), list):
                raise ValueError("Invalid Retarget module JSON: " + data_path)
            modules = {}
            for record in saved["modules"]:
                if not isinstance(record, dict) or not isinstance(
                        record.get("data"), dict):
                    raise ValueError("Invalid module data: " + data_path)
                module_id = str(record.get("id", ""))
                if not module_id or module_id in modules:
                    raise ValueError("Duplicate/empty module ID: " + data_path)
                modules[module_id] = record
            per_kind[kind] = modules
        identifier = str(entry.get("id", ""))
        if identifier not in per_kind[kind]:
            raise ValueError("Missing settings for {} ({}) in {}".format(
                kind, identifier, _module_data_path(folder, kind)))
        saved_record = per_kind[kind][identifier]
        if version == 4:
            item = dict(entry)
            item["data"] = saved_record["data"]
        else:
            item = {"id": identifier, "kind": kind,
                    "name": saved_record["name"],
                    "order": saved_record["order"],
                    "enabled": saved_record["enabled"],
                    "group_id": entry.get("group_id", ""),
                    "apply_files": entry.get("apply_files", saved_record.get("apply_files", [])),
                    "data": saved_record["data"]}
        records.append(item)
    return _validate_entries(_take_general(records))


def _status(message):
    """Report full feedback to Script Editor and short feedback in the panel."""
    message = str(message)
    print("[NLTA Retarget] " + message, flush=True)
    label = UIs.get("status")
    if label is not None:
        try:
            label.setText(message)
            label.setToolTip(message)
        except RuntimeError:
            pass


def _safe(action):
    try:
        return action()
    except Exception as exc:
        traceback.print_exc()
        cmds.warning("Retarget: " + str(exc))
        _status("Error: " + str(exc))
        return None


def _run_exclusive(action):
    """Prevent another Retarget action during Maya file I/O or module execution."""
    if _STATE.get("running"):
        _status("Retarget is already running.")
        return None
    _STATE["running"] = True
    widget = UIs.get("widget")
    previous_enabled = None
    try:
        if widget is not None:
            previous_enabled = widget.isEnabled()
            widget.setEnabled(False)
        return _safe(action)
    finally:
        _STATE["running"] = False
        if widget is not None and previous_enabled is not None:
            try:
                widget.setEnabled(previous_enabled)
            except RuntimeError:
                pass


def _get_step(identifier):
    return next((item for item in _STATE["steps"]
                 if item["id"] == identifier), None)


def _transform_number(text, channel):
    """Validate a Transform text field and preserve a numeric JSON value."""
    raw = str(text).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError("Transform {} must be a number.".format(channel))
    if not math.isfinite(value):
        raise ValueError("Transform {} must be a finite number.".format(channel))
    return value


def _queue_save(*args):
    """Mark unsaved form changes; only the main Save button writes files."""
    if not UIs.get("building"):
        _STATE["dirty"] = True


def _save_editor(write=False):
    """Collect every card into memory; never auto-save individual changes."""
    for identifier, card in list(UIs.get("cards", {}).items()):
        item = _get_step(identifier)
        if item is not None:
            item.update(card.settings())
    if write:
        _write_profile()


def _selected_step():
    return _get_step(_STATE.get("selected_id"))


def _run_card(identifier):
    """Test one module in the open Maya scene, using unsaved editor values.

    Manual tests preserve context from earlier cards (e.g. Mapping -> Bake),
    but never reset or save the current scene. Save Retarget remains batch-only.
    """
    def work():
        _save_editor(write=False)
        item = _get_step(identifier)
        if item is None:
            raise ValueError("The selected Retarget module no longer exists.")
        owner = item if item["kind"] == "Group" else _get_step(item.get("group_id"))
        general = _group_general(_root_general_from_form(), owner)
        context = _STATE["context"]
        if owner is not None and context.get("animation_group_id") != owner["id"]:
            context.pop("animation_path", None)
            context.pop("animation_path_override", None)
            context.pop("imported_animation_path", None)
            context["animation_loaded"] = False
        if owner is not None and item["kind"] == "Import":
            card = UIs.get("cards", {}).get(owner["id"])
            if card is not None and card.group_mode.currentText() == "Folder":
                selected = card.group_files.currentItem()
                if selected is not None and selected.checkState() == QtCore.Qt.Checked:
                    context["animation_path_override"] = selected.toolTip()
        _general_context(general, context)
        if owner is not None:
            context["animation_group_id"] = owner["id"]
        if item["kind"] == "Save" and not context.get("output_folder"):
            _status("Skip Save Retarget: no Output Folder.")
            return None
        if item["kind"] == "Group":
            if not item.get("enabled"):
                _status("Skip muted group: " + item["name"])
                return []
            children = [child for child in _sorted_steps()
                        if child.get("group_id") == identifier and child.get("enabled")]
            if not context.get("output_folder"):
                if any(child["kind"] == "Save" for child in children):
                    _status("Skip Save Retarget: no Output Folder.")
                children = [child for child in children if child["kind"] != "Save"]
                if not children:
                    return []
            if item["data"].get("old_animations_path"):
                clips = _group_clips(item)
                if not clips:
                    _status("No checked files in " + item["name"])
                    return []
                if any(child["kind"] == "Save" for child in children):
                    raise ValueError("Use Run Retarget for a Group containing Save Retarget.")
                return _run_animation_group(item, children, _root_general_from_form(),
                                            context, clips, keep_last=True)
            clip = context.get("animation_path_override") or context.get("animation_path")
            if not clip and context.get("old_animations_mode") == "File":
                clip = context.get("old_animations_path")
            if not _applies_to_clip(item, clip):
                _status("Skip group {}: {}".format(item["name"], _animation_filename(clip) or "No active animation file; load an animation first"))
                return []
            plan = _validate_sequence(False, children)
            return [_run_step(child, context) for child in plan]
        group = _get_step(item.get("group_id")) if item.get("group_id") else None
        if group:
            if not group.get("enabled"):
                _status("Skip muted group: " + group["name"])
                return None
            item = dict(item, apply_files=group.get("apply_files", []))
        _status("Testing module: " + item["name"])
        return _run_step(item, context)
    return _run_exclusive(work)


def _pick_transform(field):
    selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    if len(selected) != 1:
        raise ValueError("Select exactly one Maya transform to Pick.")
    field.setText(rt.leaf(selected[0]))


def _selected_pick_transform():
    """Resolve selected DAG shapes to their owning transform."""
    selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    nodes = []
    for node in selected:
        if cmds.nodeType(node) not in ("transform", "joint"):
            if not cmds.objectType(node, isAType="shape"):
                raise ValueError("Select one Maya transform, joint or curve control.")
            parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
            if len(parents) != 1 or cmds.nodeType(parents[0]) not in ("transform", "joint"):
                raise ValueError("Selected shape has no unique transform parent.")
            node = parents[0]
        if node not in nodes:
            nodes.append(node)
    if len(nodes) != 1:
        raise ValueError("Select exactly one Maya transform, joint or curve control.")
    return nodes[0]


def _pick_pair_object(field, role):
    """Pick one pair object and infer its Rig/Anim/REF namespace when possible."""
    node = _selected_pick_transform().split("|")[-1]
    namespace = node.rsplit(":", 1)[0] if ":" in node else ""
    general = _effective_general(_general_from_form(), _STATE.get("context", {}).get("animation_path"))
    for name, key in (("Rig", "new_namespace"),
                      ("Anim", "old_animations_namespace"),
                      ("REF", "reference_pose_namespace")):
        if namespace == general.get(key, "").strip(":"):
            role.setCurrentText(name)
            break
    field.setText(rt.leaf(node))


def _constraint_role_namespace(role, general):
    key = {"Rig": "new_namespace", "Anim": "old_animations_namespace",
           "REF": "reference_pose_namespace"}[role]
    general = _effective_general(general, _STATE.get("context", {}).get("animation_path"))
    return str(general.get(key) or "").strip(":")


def _pick_constraint_object(field, role):
    """Pick from Maya, or select the saved name when nothing is selected."""
    namespace = _constraint_role_namespace(role.currentText(), _general_from_form())
    if not namespace:
        raise ValueError("Set the module's {} namespace first.".format(role.currentText()))
    selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    if not selected:
        name = field.text().strip()
        if not name:
            raise ValueError("Pick or enter an object name first.")
        node = _module("Constraint")._resolve(namespace, name)
        cmds.select(node, replace=True)
        return False
    if len(selected) != 1 or cmds.nodeType(selected[0]) not in ("transform", "joint"):
        raise ValueError("Select exactly one Maya transform or joint.")
    node = selected[0].split("|")[-1]
    if node.rpartition(":")[0].lstrip(":") != namespace:
        raise ValueError("Select an object in the module's {} namespace.".format(role.currentText()))
    field.setText(rt.leaf(node))
    return True


def _constraint_duplicate_groups(cards, general, mirror_name):
    """Group repeated target names, including effective mirror rows."""
    groups = {}
    for identifier, settings in cards:
        rows = settings["pairs"]
        explicit = {rt.leaf(row["to"]) for row in rows if row["to"] and row["from"]
                    and any(row[key] for key in ("translate", "rotate", "scale"))}
        generated = set()
        for index, row in enumerate(rows):
            names = {side: rt.leaf(row[side]) if row[side] else ""
                     for side in ("from", "to")}
            occurrences = [names]
            if (row["mirror"] and all(names.values())
                    and any(row[key] for key in ("translate", "rotate", "scale"))):
                opposite = mirror_name(names["to"])
                source = mirror_name(names["from"])
                if (opposite != names["to"] and source != names["from"]
                        and opposite not in explicit and opposite not in generated):
                    occurrences.append({"from": source, "to": opposite})
                    generated.add(opposite)
            for occurrence in occurrences:
                name = occurrence["to"]
                if not name:
                    continue
                namespace = _constraint_role_namespace(settings["to_role"], general)
                key = ("to", namespace, name)
                groups.setdefault(key, set()).add((identifier, index))
    return {key: members for key, members in groups.items() if len(members) > 1}


def _pick_channel_attribute(attribute_field, object_field, value_field=None,
                            role=None, group_id=None):
    """Pick an attribute; optionally capture its evaluated value for Set Value."""
    node = _selected_pick_transform()
    attributes = cmds.channelBox(
        "mainChannelBox", query=True, selectedMainAttributes=True) or []
    if len(attributes) != 1:
        raise ValueError("Select exactly one attribute in Maya Channel Box.")
    attribute = str(attributes[0]).strip()
    if not attribute or not cmds.objExists("{}.{}".format(node, attribute)):
        raise ValueError("Selected Channel Box attribute does not exist.")
    if not object_field.text().strip():
        raise ValueError("Pick the Sub Item object first.")
    if rt.leaf(node) != rt.leaf(object_field.text().strip()):
        raise ValueError("Select the Sub Item object to pick its attribute.")
    if value_field is not None:
        if role is not None:
            namespace = _constraint_role_namespace(role.currentText(), _general_from_form(group_id))
            selected_namespace = node.split("|")[-1].rpartition(":")[0].lstrip(":")
            if selected_namespace != namespace:
                raise ValueError("Select the Sub Item object in its chosen namespace.")
        plug = "{}.{}".format(node, attribute)
        kind = cmds.getAttr(plug, type=True)
        current = cmds.getAttr(plug)
        if kind in ("double3", "float3", "long3", "short3"):
            if isinstance(current, (list, tuple)) and len(current) == 1:
                current = current[0]
            value = ", ".join(str(component) for component in current)
        elif kind == "bool":
            value = "1" if current else "0"
        elif kind == "string":
            value = current if current is not None else ""
        else:
            value = str(current)
        # Confirm the captured text can be used by Set Value before changing UI.
        _module("SetValue")._attribute_value(kind, value, plug)
        value_field.setText(value)
    attribute_field.setText(attribute)


def _pick_copy_source_attribute(attribute, source, role):
    namespace = _constraint_role_namespace(role.currentText(), _general_from_form())
    node = _selected_pick_transform()
    if node.split("|")[-1].rpartition(":")[0].lstrip(":") != namespace:
        raise ValueError("Select Object From in its chosen namespace.")
    _pick_channel_attribute(attribute, source)


def _validate_scale_pick(node, role, group_id=""):
    """Keep the picked endpoint in its explicitly selected asset namespace."""
    general = _effective_general(
        _group_general(_root_general_from_form(), _live_group(group_id)),
        _STATE.get("context", {}).get("animation_path")
        if _STATE.get("context", {}).get("animation_group_id") == group_id else None)
    roles = {"Rig": "new_namespace", "Anim": "old_animations_namespace",
             "REF": "reference_pose_namespace"}
    namespace = node.split("|")[-1].lstrip(":").rpartition(":")[0]
    expected = str(general.get(roles[role.currentText()]) or "").strip(":")
    if namespace != expected:
        candidates = [name for name, key in roles.items()
                      if namespace and namespace == general.get(key)]
        hint = " Choose {} in the Namespace field.".format(candidates[0]) if len(candidates) == 1 else ""
        raise ValueError("Selected {} belongs to namespace {!r}, not {} ({!r}).{}".format(
            node, namespace, role.currentText(), expected, hint))


def _pick_ik_chain_object(field, role, group_id=""):
    node = _selected_pick_transform()
    _validate_scale_pick(node, role, group_id)
    field.setText(rt.leaf(node))


def _pick_scale_reference(field, role, group_id=""):
    """Pick a point only from the selected measurement namespace."""
    selected = cmds.ls(selection=True, long=True, flatten=True) or []
    if len(selected) != 1:
        raise ValueError(
            "Select exactly one transform, joint or mesh vertex for "
            "Match Scale Lowest/Highest.")
    node = str(selected[0])
    if ".vtx[" in node or ".cv[" in node:
        match = re.fullmatch(
            r"(.+)\.(vtx|cv)((?:\[\d+\]){1,2})", node)
        if match is None or (match.group(2) == "vtx" and
                             match.group(3).count("[") != 1):
            raise ValueError(
                "Pick one polygon vertex (mesh.vtx[index]) or NURBS CV.")
        _validate_scale_pick(match.group(1), role, group_id)
        field.setText("{}.{}{}".format(
            rt.leaf(match.group(1)), match.group(2), match.group(3)))
        return
    if cmds.nodeType(node) not in ("transform", "joint"):
        raise ValueError("Pick a transform/joint or a mesh vertex.")
    _validate_scale_pick(node, role, group_id)
    field.setText(rt.leaf(node))


def _pick_scale_vertex(field, role, group_id=""):
    """Pick one mesh vertex in the selected measurement namespace."""
    selected = cmds.ls(selection=True, long=True, flatten=True) or []
    if len(selected) != 1:
        raise ValueError("Select exactly one mesh vertex.")
    match = re.fullmatch(r"(.+)\.vtx\[(\d+)\]", str(selected[0]))
    if not match:
        raise ValueError("Select exactly one mesh vertex.")
    mesh, index = match.groups()
    _validate_scale_pick(mesh, role, group_id)
    field.setText("{}.vtx[{}]".format(rt.leaf(mesh), index))


def _pick_offset_element(field):
    """Pick one DAG transform/joint or supported geometric component."""
    selected = cmds.ls(selection=True, long=True, flatten=True) or []
    if len(selected) != 1:
        raise ValueError(
            "Select exactly one transform, vertex, edge, face, "
            "CV or curve edit point for Offset Position.")
    node = str(selected[0])
    if "." in node:
        match = re.fullmatch(
            r"(.+)\.(vtx|e|f|cv|ep)((?:\[\d+\]){1,2})", node)
        if match is None or (
                match.group(2) != "cv" and
                match.group(3).count("[") != 1):
            raise ValueError(
                "Pick one mesh vertex/edge/face, NURBS CV or curve EP.")
        field.setText("{}.{}{}".format(
            rt.leaf(match.group(1)), match.group(2), match.group(3)))
        return
    if cmds.nodeType(node) not in ("transform", "joint"):
        raise ValueError("Pick one transform/joint or geometric element.")
    field.setText(rt.leaf(node))


def _pick_scale_destination(role_widget, object_widget):
    """Pick a scale object and its Rig/Anim/REF namespace from Maya."""
    selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    if len(selected) != 1:
        raise ValueError("Select one Maya transform for Match Scale.")
    node = selected[0]
    if cmds.nodeType(node) not in ("transform", "joint"):
        raise ValueError("Pick a transform or joint to scale.")

    leaf = str(node).split("|")[-1]
    root_ns = leaf.split(":", 1)[0] if ":" in leaf else ""
    field_keys = (
        ("Rig", "new_namespace"),
        ("Anim", "old_animations_namespace"),
        ("REF", "reference_pose_namespace"),
    )
    general = _effective_general(_general_from_form(),
        _STATE.get("context", {}).get("animation_path"))
    matches = []
    for role, key in field_keys:
        namespace = str(general.get(key) or "").strip()
        if namespace and root_ns == namespace.strip(":"):
            matches.append(role)
    if len(matches) != 1:
        raise ValueError(
            "Selected object namespace {!r} does not match Rig/Anim/REF "
            "in General Settings.".format(root_ns))

    role_widget.setCurrentText(matches[0])
    object_widget.setText(rt.leaf(node))


def _pick_scale_axis_attribute(axis, role_widget, object_widget, field):
    """Copy exactly one Channel Box attribute into one X/Y/Z scale slot."""
    if axis not in "XYZ":
        raise ValueError("Invalid Match Scale axis: " + str(axis))
    object_name = object_widget.text().strip()
    if not object_name:
        raise ValueError("Pick the Apply Scale To object first.")
    selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
    if len(selected) != 1:
        raise ValueError("Select exactly one Maya object and one attribute.")
    node = selected[0]
    if rt.leaf(node) != rt.leaf(object_name):
        raise ValueError(
            "Selected Maya object does not match the Apply Scale To object.")

    role_keys = {"Rig": "new_namespace",
                 "Anim": "old_animations_namespace",
                 "REF": "reference_pose_namespace"}
    role = role_widget.currentText()
    if role not in role_keys:
        raise ValueError("Select Rig, Anim or REF for the scale object.")
    key = role_keys[role]
    namespace = str(_effective_general(_general_from_form(),
        _STATE.get("context", {}).get("animation_path")).get(key) or "").strip(":")
    selected_leaf = str(node).split("|")[-1]
    selected_namespace = (
        selected_leaf.rsplit(":", 1)[0] if ":" in selected_leaf else "")
    if not namespace or selected_namespace != namespace:
        raise ValueError(
            "Selected object namespace does not match the {} namespace "
            "in General Settings.".format(role))

    try:
        attrs = cmds.channelBox(
            "mainChannelBox", query=True,
            selectedMainAttributes=True) or []
    except (RuntimeError, ValueError) as exc:
        raise ValueError(
            "Cannot read Maya Channel Box selection.") from exc
    if len(attrs) != 1:
        raise ValueError(
            "Select exactly one attribute in the Maya Channel Box "
            "to Pick for Scale {}.".format(axis))
    attr = str(attrs[0]).strip()
    if not attr or "." in attr:
        raise ValueError("Channel Box must contain one attribute name.")
    field.setText(attr)


def _browse_path(field, kind):
    if kind == "folder":
        path = QtWidgets.QFileDialog.getExistingDirectory(
            UIs.get("widget"), "Select Folder", field.text().strip())
    else:
        file_filter = (
            "Python Files (*.py)" if kind == "python_file" else
            "Maya ASCII / FBX (*.ma *.fbx)" if kind == "ma_fbx" else
            "Maya / FBX (*.ma *.mb *.fbx)")
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            UIs.get("widget"), "Select Maya / FBX File", field.text().strip(),
            file_filter)
    if path:
        field.setText(path)


def _new_tool_button(text, tip, callback=None, arrow=None):
    button = QtWidgets.QToolButton()
    button.setToolTip(tip)
    button.setFixedSize(64 if text == "Ungroup" else 48 if text == "Run" else 29, 28)
    button.setAutoRaise(True)
    if arrow is not None:
        button.setArrowType(arrow)
    else:
        button.setText(text)
    if callback is not None:
        button.clicked.connect(lambda checked=False: _safe(callback))
    return button


def _mapping_item(pair):
    old = rt.leaf(pair.get("old", ""))
    new = rt.leaf(pair.get("new", ""))
    row = QtWidgets.QTreeWidgetItem([old, new, ""])
    row.setFlags(row.flags() | QtCore.Qt.ItemIsEditable |
                 QtCore.Qt.ItemIsUserCheckable)
    row.setCheckState(2, QtCore.Qt.Checked if pair.get("translate")
                      else QtCore.Qt.Unchecked)
    return row


def _module_field_columns(kind, descriptors):
    """Partition UI fields without changing their keys or JSON values."""
    if kind in ("SetValue", "Transform", "PoleVector", "MatchRotatePair", "MatchRotate", "MatchChain", "MatchTransform", "Constraint", "Connect", "Bake", "Clean", "CleanAnimation"):
        return "", [], "", [], descriptors
    paired = {
        "MatchIKToFK": (("source_role", "start", "middle", "end"), ("target_role", "ik", "pole"),
                        "Source - FK / Joint", "Affect - IK"),
        "CopyAttribute": (("source_role", "from"), ("target_role", "to"),
                          "From", "To"),
        "ScaleFromObjectDistance": (("source_role", "vertex1", "vertex2"),
                                    ("target_role", "vertex3", "vertex4"),
                                    "Namespace 1", "Namespace 2"),
        "Scale": (("source_role", "old_low", "old_high"),
                  ("target_role", "new_low", "new_high"),
                  "Scale Ref", "Scale Object"),
        "OffsetPosition": (("ref_role", "ref_root", "ref_object"),
                           ("affect_role", "affect_root", "affect_object"),
                           "Ref", "Affect"),
        "Rotate": (("old_anchor", "old_forward", "old_low"),
                   ("new_anchor", "new_forward", "new_low"),
                   "Old", "New"),
    }
    if kind in paired:
        left_keys, right_keys, left_title, right_title = paired[kind]
        left = [field for field in descriptors if field[1] in left_keys]
        right = [field for field in descriptors if field[1] in right_keys]
        shared = [field for field in descriptors
                  if field[1] not in left_keys + right_keys]
        return left_title, left, right_title, right, shared

    # Long editors (mapping, scripts, the additive TRS grid) need width.
    # Other modules use two balanced columns when they have paired fields.
    full_width_kinds = {"pairs", "script", "transform9", "scale_target"}
    narrow = [field for field in descriptors if field[2] not in full_width_kinds]
    shared = [field for field in descriptors if field[2] in full_width_kinds]
    if len(narrow) < 2:
        return "", [], "", [], narrow + shared
    halfway = (len(narrow) + 1) // 2
    return "", narrow[:halfway], "", narrow[halfway:], shared


_CARD_DRAG_MIME = "application/x-nlta-retarget-card"


class RetargetDragHandle(QtWidgets.QLabel):
    """Start a card move only from its dedicated grip."""

    def __init__(self, identifier, parent):
        super(RetargetDragHandle, self).__init__(parent)
        self.identifier = identifier
        self.press_position = None
        self.setText("\u283f")
        self.setAlignment(QtCore.Qt.AlignCenter)
        self.setFixedSize(20, 28)
        self.setCursor(QtCore.Qt.OpenHandCursor)
        self.setToolTip("Drag to reorder; drop onto a Group to join it")

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            self.press_position = event.pos()
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            event.accept()
        else:
            super(RetargetDragHandle, self).mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.press_position = None
        self.setCursor(QtCore.Qt.OpenHandCursor)
        super(RetargetDragHandle, self).mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if (self.press_position is None or
                not event.buttons() & QtCore.Qt.LeftButton):
            return
        if (event.pos() - self.press_position).manhattanLength() < QtWidgets.QApplication.startDragDistance():
            return
        self.press_position = None
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(_CARD_DRAG_MIME, self.identifier.encode("utf-8"))
        drag.setMimeData(mime)
        # A small header preview, not a potentially huge expanded card.
        preview = self.parentWidget().title.grab()
        if not preview.isNull():
            drag.setPixmap(preview)
            drag.setHotSpot(QtCore.QPoint(0, preview.height() // 2))
        try:
            execute = getattr(drag, "exec", None) or drag.exec_
            execute(QtCore.Qt.MoveAction)
        finally:
            self.setCursor(QtCore.Qt.OpenHandCursor)


class RetargetCardContainer(QtWidgets.QWidget):
    """Accept internal card drops and show the insertion line without relayout."""

    def __init__(self, scroll_area):
        super(RetargetCardContainer, self).__init__()
        self.scroll_area = scroll_area
        self.setAcceptDrops(True)
        self.indicator = QtWidgets.QFrame(self)
        self.indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.indicator.setStyleSheet("background-color: #58a6ff; border: none;")
        self.indicator.hide()
        self.scroll_timer = QtCore.QTimer(self)
        self.scroll_timer.setInterval(35)
        self.scroll_timer.timeout.connect(self._auto_scroll)

    def _accept_source(self, event):
        source = event.source()
        return (event.mimeData().hasFormat(_CARD_DRAG_MIME)
                and isinstance(source, RetargetDragHandle)
                and source.parentWidget().parentWidget() is self
                and source.identifier in UIs.get("cards", {}))

    def _slot(self, y, x=0, identifier=None):
        layout = self.layout()
        cards = [layout.itemAt(i).widget() for i in range(layout.count())]
        cards = [card for card in cards if isinstance(card, RetargetCard) and not card.isHidden()]
        steps = _sorted_steps()
        source = _get_step(identifier) if identifier else None
        group_drag = source is not None and source["kind"] == "Group"
        for card in cards:
            record = _get_step(card.identifier)
            rect = card.geometry()
            index = steps.index(record)
            group = record.get("group_id") or ""
            if rect.top() <= y <= rect.bottom() and not group_drag and record["kind"] == "Group":
                # Middle of header/details means insert into this group.
                if y >= rect.top() + 8 and y <= rect.bottom() - 5:
                    end = index + 1
                    while end < len(steps) and steps[end].get("group_id") == record["id"]:
                        end += 1
                    return end, rect.bottom() + 2, record["id"]
            if y < rect.center().y():
                if group and (group_drag or x < 28):
                    owner = _get_step(group)
                    return steps.index(owner), rect.top() - 3, ""
                return index, rect.top() - 3, group
            if y <= rect.bottom() and group and x >= 28 and not group_drag:
                return index + 1, rect.bottom() + 3, group
        return len(steps), cards[-1].geometry().bottom() + 3 if cards else 1, ""

    def _show_indicator(self, y, x=0, identifier=None):
        _, line_y, group = self._slot(y, x, identifier)
        left = 28 if group else 2
        self.indicator.setGeometry(left, max(0, min(line_y, self.height() - 3)),
                                   max(1, self.width() - left - 2), 3)
        self.indicator.raise_()
        self.indicator.show()

    def _clear_drag(self):
        self.scroll_timer.stop()
        self.indicator.hide()

    def _event_pos(self, event):
        return event.position().toPoint() if hasattr(event, "position") else event.pos()

    def _auto_scroll(self):
        viewport = self.scroll_area.viewport()
        cursor = viewport.mapFromGlobal(QtGui.QCursor.pos())
        if not viewport.rect().contains(cursor):
            return
        edge = 32
        bar = self.scroll_area.verticalScrollBar()
        if cursor.y() < edge:
            bar.setValue(bar.value() - 18)
        elif cursor.y() >= viewport.height() - edge:
            bar.setValue(bar.value() + 18)
        else:
            return
        pos = self.mapFromGlobal(QtGui.QCursor.pos())
        self._show_indicator(pos.y(), pos.x(), self.drag_id)

    def dragEnterEvent(self, event):
        if self._accept_source(event):
            event.setDropAction(QtCore.Qt.MoveAction)
            event.accept()
            self.drag_id = event.source().identifier
            pos = self._event_pos(event)
            self._show_indicator(pos.y(), pos.x(), self.drag_id)
            self.scroll_timer.start()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accept_source(event):
            event.setDropAction(QtCore.Qt.MoveAction)
            event.accept()
            self.drag_id = event.source().identifier
            pos = self._event_pos(event)
            self._show_indicator(pos.y(), pos.x(), self.drag_id)
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._clear_drag()
        event.accept()

    def dropEvent(self, event):
        accepted = self._accept_source(event)
        self._clear_drag()
        if not accepted:
            event.ignore()
            return
        identifier = event.source().identifier
        pos = self._event_pos(event)
        slot, _, group = self._slot(pos.y(), pos.x(), identifier)
        event.setDropAction(QtCore.Qt.MoveAction)
        event.accept()
        _safe(lambda: _drop_step(identifier, slot, group))


_PAIR_DRAG_MIME = "application/x-nlta-retarget-pair"
_MAPPING_DRAG_MIME = "application/x-nlta-retarget-mapping-pair"


def _pair_drop_index(old, slot):
    """Convert a boundary in the original list to an index after removal."""
    return slot - 1 if slot > old else slot


class RetargetPairDragHandle(RetargetDragHandle):
    """Drag a single pair, restricted to the list that owns it."""

    def __init__(self, owner, row, parent):
        super(RetargetPairDragHandle, self).__init__(uuid.uuid4().hex, parent)
        self.owner = owner
        self.row = row
        self.setFixedSize(18, 28)
        self.setToolTip("Drag to reorder this pair within this module")

    def mouseMoveEvent(self, event):
        if (self.press_position is None or
                not event.buttons() & QtCore.Qt.LeftButton):
            return
        if (event.pos() - self.press_position).manhattanLength() < QtWidgets.QApplication.startDragDistance():
            return
        self.press_position = None
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(_PAIR_DRAG_MIME, self.identifier.encode("utf-8"))
        drag.setMimeData(mime)
        preview = self.parentWidget().grab()
        if not preview.isNull():
            drag.setPixmap(preview)
            drag.setHotSpot(QtCore.QPoint(8, min(14, preview.height() // 2)))
        try:
            execute = getattr(drag, "exec", None) or drag.exec_
            execute(QtCore.Qt.MoveAction)
        finally:
            self.setCursor(QtCore.Qt.OpenHandCursor)
            self.owner._clear_drag()


class RetargetPairContainer(RetargetCardContainer):
    """Flat, same-module pair drops, independent of module-card drag/drop."""

    def __init__(self, card):
        # Find the containing scroll area for edge scrolling in long lists.
        ancestor = card.parentWidget()
        while ancestor is not None and not isinstance(ancestor, QtWidgets.QScrollArea):
            ancestor = ancestor.parentWidget()
        super(RetargetPairContainer, self).__init__(ancestor)
        self.card = card
        self.setAcceptDrops(True)

    def _accept_source(self, event):
        source = event.source()
        return (event.mimeData().hasFormat(_PAIR_DRAG_MIME)
                and isinstance(source, RetargetPairDragHandle)
                and source.owner is self
                and any(row is source.row for row in self.card.rotate_pair_rows))

    def _slot(self, y, x=0, identifier=None):
        rows = self.card.rotate_pair_rows
        for index, row in enumerate(rows):
            rect = row["frame"].geometry()
            if y < rect.center().y():
                return index, rect.top() - 2, ""
        return len(rows), rows[-1]["frame"].geometry().bottom() + 2 if rows else 0, ""

    def _auto_scroll(self):
        # The card may have been constructed before insertion into the scroll area.
        if self.scroll_area is None:
            ancestor = self.parentWidget()
            while ancestor is not None and not isinstance(ancestor, QtWidgets.QScrollArea):
                ancestor = ancestor.parentWidget()
            self.scroll_area = ancestor
        if self.scroll_area is not None:
            super(RetargetPairContainer, self)._auto_scroll()

    def dropEvent(self, event):
        accepted = self._accept_source(event)
        self._clear_drag()
        if not accepted:
            event.ignore()
            return
        row = event.source().row
        slot, _, _ = self._slot(self._event_pos(event).y())
        event.setDropAction(QtCore.Qt.MoveAction)
        event.accept()
        _safe(lambda: self.card._move_rotate_pair_row(row, slot))


class RetargetMappingTree(QtWidgets.QTreeWidget):
    """Reorder flat mapping rows without allowing nested or cross-module drops."""

    def __init__(self, parent=None):
        super(RetargetMappingTree, self).__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setDefaultDropAction(QtCore.Qt.MoveAction)
        self.setSortingEnabled(False)
        self._drag_item = None
        self._indicator = QtWidgets.QFrame(self.viewport())
        self._indicator.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._indicator.setStyleSheet("background-color: #58a6ff; border: none;")
        self._indicator.hide()
        self.setDropIndicatorShown(False)

    def startDrag(self, supported_actions):
        item = self.currentItem()
        if item is None or self.indexOfTopLevelItem(item) < 0:
            return
        self._drag_item = item
        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setData(_MAPPING_DRAG_MIME, b"mapping")
        drag.setMimeData(mime)
        try:
            execute = getattr(drag, "exec", None) or drag.exec_
            execute(QtCore.Qt.MoveAction)
        finally:
            self._drag_item = None
            self._indicator.hide()

    def _accept_source(self, event):
        return (event.source() is self and self._drag_item is not None
                and event.mimeData().hasFormat(_MAPPING_DRAG_MIME))

    def _slot(self, event):
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        item = self.itemAt(pos)
        if item is not None:
            rect = self.visualItemRect(item)
            index = self.indexOfTopLevelItem(item)
            if pos.y() < rect.center().y():
                return index, rect.top()
            return index + 1, rect.bottom() + 1
        first = self.topLevelItem(0)
        if first is not None and pos.y() < self.visualItemRect(first).top():
            return 0, self.visualItemRect(first).top()
        last = self.topLevelItem(self.topLevelItemCount() - 1)
        return self.topLevelItemCount(), self.visualItemRect(last).bottom() + 1 if last else 0

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if not self._accept_source(event):
            self._indicator.hide()
            event.ignore()
            return
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        bar = self.verticalScrollBar()
        if pos.y() < 18:
            bar.setValue(bar.value() - 1)
        elif pos.y() >= self.viewport().height() - 18:
            bar.setValue(bar.value() + 1)
        _, line_y = self._slot(event)
        viewport = self.viewport()
        self._indicator.setGeometry(1, max(0, min(line_y, viewport.height() - 2)),
                                    max(1, viewport.width() - 2), 2)
        self._indicator.raise_()
        self._indicator.show()
        event.setDropAction(QtCore.Qt.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._indicator.hide()
        event.accept()

    def dropEvent(self, event):
        self._indicator.hide()
        if not self._accept_source(event):
            event.ignore()
            return
        old = self.indexOfTopLevelItem(self._drag_item)
        if old < 0:
            event.ignore()
            return
        slot, _ = self._slot(event)
        index = _pair_drop_index(old, slot)
        if index != old:
            item = self.takeTopLevelItem(old)
            self.insertTopLevelItem(index, item)
            self.setCurrentItem(item)
            _queue_save()
        event.setDropAction(QtCore.Qt.MoveAction)
        event.accept()


class RetargetCard(QtWidgets.QFrame):
    """One collapsible submodule with local order arrows and inline settings."""

    def __init__(self, record, parent=None):
        super(RetargetCard, self).__init__(parent)
        self.identifier = record["id"]
        self.kind = record["kind"]
        self.widgets = {}
        self.setObjectName("RetargetCard_" + self.identifier)
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Preferred)
        self.setMinimumWidth(0)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 6)
        layout.setSpacing(3)
        if self.kind == "Group":
            self.setStyleSheet("QFrame#RetargetCard_" + self.identifier + " { border: 1px solid #708ca8; border-radius: 3px; }")

        header = QtWidgets.QHBoxLayout()
        header.setSpacing(2)
        self.drag_handle = RetargetDragHandle(self.identifier, self)
        header.addWidget(self.drag_handle)
        self.expand = QtWidgets.QToolButton()
        self.expand.setCheckable(True)
        self.expand.setFixedSize(24, 28)
        header.addWidget(self.expand)

        self.enabled = None
        if self.kind != "Note":
            self.enabled = QtWidgets.QCheckBox()
            self.enabled.setChecked(bool(record.get("enabled", True)))
            self.enabled.setToolTip("Enable this module in the ordered pipeline")
            header.addWidget(self.enabled)

        self.title = QtWidgets.QLabel()
        self.title.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                 QtWidgets.QSizePolicy.Preferred)
        self.title.setMinimumWidth(0)
        self.title.setToolTip(record["name"])
        self.title.setWordWrap(False)
        header.addWidget(self.title, 1)

        # Keep execution order with Mute / Up / Down / Run / Delete.
        order_label = QtWidgets.QLabel("Order")
        header.addWidget(order_label)
        self.order = QtWidgets.QSpinBox()
        self.order.setRange(0, 100000)
        self.order.setValue(int(record["order"]))
        self.order.setFixedWidth(64)
        self.order.setToolTip("Execution order; press Enter to reorder cards")
        header.addWidget(self.order)
        self.order.editingFinished.connect(
            lambda: _safe(_apply_manual_order))

        index = _sorted_steps().index(record)
        self.up = _new_tool_button("", "Move module up", lambda: _move_step(
            self.identifier, -1), arrow=QtCore.Qt.UpArrow)
        self.down = _new_tool_button("", "Move module down", lambda: _move_step(
            self.identifier, 1), arrow=QtCore.Qt.DownArrow)
        self.up.setEnabled(index > 0)
        self.down.setEnabled(index < len(_STATE["steps"]) - 1)
        header.addWidget(self.up)
        header.addWidget(self.down)
        if self.kind != "Note":
            header.addWidget(_new_tool_button(
                "Run", "Test only this module using current form values",
                lambda: _run_card(self.identifier)))
        header.addWidget(_new_tool_button("Ungroup" if self.kind == "Group" else "X",
                                          "Remove group and keep children" if self.kind == "Group" else "Delete this module",
                                          lambda: _delete_step(self.identifier)))
        layout.addLayout(header)

        if self.kind == "Group":
            # Keep the stage note visible even when the group is collapsed.
            note_row = QtWidgets.QHBoxLayout()
            note_row.setSpacing(4)
            note_row.addWidget(QtWidgets.QLabel("Note"))
            self._add_field(note_row, "", "text", "note", record["data"].get("text"), ())
            note_row.setStretch(1, 1)
            layout.addLayout(note_row)

        self.details = QtWidgets.QWidget(self)
        detail = QtWidgets.QVBoxLayout(self.details)
        detail.setContentsMargins(7, 5, 5, 3)
        detail.setSpacing(6)
        self.name = None
        if self.kind not in ("Note", "MatchTransform", "MatchRotate", "MatchChain", "MatchIKToFK", "CreateJoint", "MatchSavedMatrix", "PoleVector", "Connect", "Constraint", "Bake", "Clean", "CleanAnimation"):
            name_label = QtWidgets.QLabel("Group Name" if self.kind == "Group" else "Module Name")
            detail.addWidget(name_label)
            self.name = QtWidgets.QLineEdit(record["name"])
            detail.addWidget(self.name)
            self.name.textChanged.connect(_queue_save)

        self.apply_files = None
        if self.kind == "Group":
            self._build_group_source(detail, record)

        fields = [] if self.kind == "Group" else list(_module(self.kind).Fields())
        left_title, left, right_title, right, shared = (
            _module_field_columns(self.kind, fields))
        if left or right:
            columns = QtWidgets.QGridLayout()
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setHorizontalSpacing(8)
            columns.setColumnStretch(0, 1)
            columns.setColumnStretch(1, 1)
            for column, (heading, descriptors) in enumerate(
                    ((left_title, left), (right_title, right))):
                panel = QtWidgets.QGroupBox(heading) if heading else (
                    QtWidgets.QWidget())
                field_layout = QtWidgets.QVBoxLayout(panel)
                field_layout.setContentsMargins(7, 6, 7, 6)
                field_layout.setSpacing(5)
                for descriptor in descriptors:
                    label, key, kind = descriptor[:3]
                    options = descriptor[3] if len(descriptor) > 3 else ()
                    self._add_field(
                        field_layout, label, key, kind,
                        record["data"].get(key), options)
                field_layout.addStretch(1)
                columns.addWidget(panel, 0, column)
            detail.addLayout(columns)
        for descriptor in shared:
            label, key, kind = descriptor[:3]
            options = descriptor[3] if len(descriptor) > 3 else ()
            self._add_field(
                detail, label, key, kind, record["data"].get(key), options)

        layout.addWidget(self.details)

        expanded = _STATE.get("expanded", {}).get(
            self.identifier, False)
        self.expand.setChecked(bool(expanded))
        self._set_expanded(bool(expanded))
        self.expand.toggled.connect(self._set_expanded)
        if self.enabled is not None:
            self.enabled.toggled.connect(_queue_save)
        self.refresh_title(record)

    def _build_group_source(self, layout, record):
        data = dict(_module("Group").DefaultSetting(), **record["data"])
        layout.addWidget(QtWidgets.QLabel("Old Animations (optional)"))
        row = QtWidgets.QHBoxLayout()
        self.group_mode = QtWidgets.QComboBox()
        self.group_mode.addItems(["File", "Folder"])
        self.group_mode.setCurrentText(data["old_animations_mode"])
        row.addWidget(self.group_mode)
        self.group_path = QtWidgets.QLineEdit(data["old_animations_path"])
        self.group_path.setPlaceholderText("Empty: run once as a normal Group")
        self.group_path.setMinimumWidth(0)
        row.addWidget(self.group_path, 1)
        browse = QtWidgets.QPushButton("Browse")
        browse.clicked.connect(lambda checked=False: _safe(lambda:
            _browse_path(self.group_path, self.group_mode.currentText().lower())))
        row.addWidget(browse)
        layout.addLayout(row)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Namespace"))
        self.group_namespace = QtWidgets.QLineEdit(data["old_animations_namespace"])
        self.group_namespace.setPlaceholderText("Auto: each filename")
        row.addWidget(self.group_namespace, 1)
        layout.addLayout(row)

        self.group_file_panel = QtWidgets.QWidget()
        box = QtWidgets.QVBoxLayout(self.group_file_panel)
        box.setContentsMargins(0, 0, 0, 0)
        tools = QtWidgets.QHBoxLayout()
        tools.addWidget(QtWidgets.QLabel("Animation Files"))
        tools.addStretch(1)
        self.group_count = QtWidgets.QLabel("0 / 0 selected")
        tools.addWidget(self.group_count)
        for name, callback in (
            ("All", lambda checked=False: self._group_check_all(True)),
            ("None", lambda checked=False: self._group_check_all(False)),
            ("Refresh", lambda checked=False: self._refresh_group_files()),
        ):
            button = QtWidgets.QPushButton(name)
            button.clicked.connect(callback)
            tools.addWidget(button)
        box.addLayout(tools)
        self.group_files = QtWidgets.QListWidget()
        self.group_files.setFixedHeight(110)
        self.group_files.setAlternatingRowColors(True)
        box.addWidget(self.group_files)
        layout.addWidget(self.group_file_panel)
        self.group_folder_key = ""
        self.group_legacy_filter = list(record.get("apply_files") or [])
        self._refresh_group_files(excluded=data["old_animations_excluded"])
        self.group_path.textChanged.connect(self._group_path_changed)
        self.group_mode.currentIndexChanged.connect(self._group_mode_changed)
        self.group_namespace.textChanged.connect(_queue_save)
        self.group_files.itemChanged.connect(self._group_count_changed)

    def _group_mode_changed(self, *args):
        self.group_path.clear()
        self.group_namespace.clear()
        self._refresh_group_files()
        _queue_save()

    def _group_path_changed(self, path):
        self.group_namespace.setText(rt.filename_namespace(path, "")
                                     if self.group_mode.currentText() == "File" else "")
        self.group_legacy_filter = []
        self._refresh_group_files()
        _queue_save()

    def _group_exclusions(self):
        return [self.group_files.item(i).text() for i in range(self.group_files.count())
                if self.group_files.item(i).checkState() != QtCore.Qt.Checked]

    def _group_count_changed(self, *args):
        total = self.group_files.count()
        self.group_count.setText("{} / {} selected".format(
            total - len(self._group_exclusions()), total))
        _queue_save()

    def _group_check_all(self, checked):
        blocked = self.group_files.blockSignals(True)
        try:
            self.group_legacy_filter = []
            for i in range(self.group_files.count()):
                self.group_files.item(i).setCheckState(
                    QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
        finally:
            self.group_files.blockSignals(blocked)
        self._group_count_changed()

    def _refresh_group_files(self, excluded=None):
        folder = self.group_mode.currentText() == "Folder"
        path = self.group_path.text().strip()
        key = _animation_folder_key(path) if folder else ""
        if excluded is None:
            excluded = self._group_exclusions() if key == self.group_folder_key else []
        excluded = {name.casefold() for name in excluded}
        self.group_folder_key = key
        self.group_file_panel.setVisible(folder)
        blocked = self.group_files.blockSignals(True)
        try:
            self.group_files.clear()
            if folder and os.path.isdir(path):
                try:
                    files = rt.animation_files(path)
                except (ValueError, OSError):
                    files = []
                for clip in files:
                    name = _animation_filename(clip)
                    item = QtWidgets.QListWidgetItem(name)
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    selected = name.casefold() not in excluded and _applies_to_clip(
                        {"apply_files": self.group_legacy_filter}, clip)
                    item.setCheckState(QtCore.Qt.Checked if selected else QtCore.Qt.Unchecked)
                    item.setToolTip(clip)
                    self.group_files.addItem(item)
                if files:
                    self.group_legacy_filter = []
        finally:
            self.group_files.blockSignals(blocked)
        self._group_count_changed()

    def _group_source_settings(self):
        return {"old_animations_path": self.group_path.text().strip(),
                "old_animations_mode": self.group_mode.currentText(),
                "old_animations_namespace": self.group_namespace.text().strip(),
                "old_animations_excluded": self._group_exclusions()
                    if self.group_mode.currentText() == "Folder" else []}

    def refresh_title(self, record):
        # The visible name stays unchanged. The unique instance ID is in the tooltip.
        self.title.setText(("Group: " if self.kind == "Group" else "") + record["name"])
        self.title.setToolTip("{}\nID: {}".format(record["name"], record["id"]))
        self.title.setEnabled(self.kind == "Note" or record.get("enabled", True))

    def _set_expanded(self, expanded):
        self.details.setVisible(expanded)
        self.expand.setArrowType(QtCore.Qt.DownArrow if expanded
                                 else QtCore.Qt.RightArrow)
        _STATE.setdefault("expanded", {})[self.identifier] = bool(expanded)
        if self.kind == "Group" and not UIs.get("building"):
            _refresh_group_cards()

    def _add_field(self, parent, label, key, kind, value, options):
        if kind == "fbx_namespace_roles":
            rows = []
            namespace_list = QtWidgets.QVBoxLayout()
            namespace_list.setSpacing(3)
            roles = tuple(options)
            def add_namespace(selected=None):
                line = QtWidgets.QWidget(self.details)
                layout = QtWidgets.QHBoxLayout(line)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.setSpacing(4)
                role = QtWidgets.QComboBox()
                role.addItems(list(roles))
                used = {row[1].currentText() for row in rows}
                role.setCurrentText(selected or next((r for r in roles if r not in used), roles[0]))
                role.currentIndexChanged.connect(_queue_save)
                delete = QtWidgets.QPushButton("X")
                delete.setFixedWidth(24)
                layout.addWidget(QtWidgets.QLabel("Namespace"))
                layout.addWidget(role, 1)
                layout.addWidget(delete)
                row = (line, role)
                rows.append(row)
                namespace_list.addWidget(line)
                def remove_namespace(checked=False):
                    rows.remove(row)
                    namespace_list.removeWidget(line)
                    line.deleteLater()
                    _queue_save()
                delete.clicked.connect(remove_namespace)
                _queue_save()
            for selected in value or []:
                add_namespace(selected)
            parent.addLayout(namespace_list)
            add = QtWidgets.QPushButton("+ Add Namespace")
            add.clicked.connect(lambda checked=False: add_namespace())
            parent.addWidget(add)
            self.widgets[key] = (kind, rows)
            return
        if kind == "note":
            widget = QtWidgets.QPlainTextEdit()
            widget.setPlainText(str(value or ""))
            widget.setPlaceholderText("Stage notes...")
            widget.setFixedHeight(widget.fontMetrics().lineSpacing() * 2
                                  + int(widget.document().documentMargin() * 2)
                                  + widget.frameWidth() * 2 + 2)
            widget.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
            widget.textChanged.connect(_queue_save)
            parent.addWidget(widget)
            self.widgets[key] = (kind, widget)
            return
        if kind == "clean_namespaces":
            data = _get_step(self.identifier)["data"]
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(6)
            for role, field_key in (("Rig", "rig"), ("Anim", "anim"), ("REF", "ref")):
                check = QtWidgets.QCheckBox(role)
                check.setChecked(bool(data.get(field_key, False)))
                check.setToolTip("Delete the " + role + " namespace and its contents from the scene")
                check.toggled.connect(_queue_save)
                line.addWidget(check)
                self.widgets[field_key] = ("bool", check)
            line.addStretch(1)
            parent.addLayout(line)
            return
        if kind == "bake_settings":
            data = _module("Bake").NormalizeSettings(_get_step(self.identifier)["data"])
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(4)
            target = QtWidgets.QComboBox()
            target.addItems(["Rig", "Anim", "REF"])
            target.setCurrentText(data["namespace_role"])
            target.currentIndexChanged.connect(_queue_save)
            line.addWidget(QtWidgets.QLabel("Bake"))
            line.addWidget(target)
            source = QtWidgets.QComboBox()
            source.addItems(["Rig", "Anim", "REF"])
            source.setCurrentText(data["range_role"])
            source.currentIndexChanged.connect(_queue_save)
            line.addWidget(QtWidgets.QLabel("Range"))
            line.addWidget(source)
            field = QtWidgets.QLineEdit(data["range_object"])
            field.setMinimumWidth(0)
            field.setPlaceholderText("Animation range object")
            field.setToolTip("Start / End are calculated from this object's animation keys only")
            field.textChanged.connect(_queue_save)
            pick = QtWidgets.QPushButton("Pick")
            pick.clicked.connect(lambda checked=False: _safe(
                lambda: _pick_pair_object(field, source)))
            line.addWidget(field, 1)
            line.addWidget(pick)
            parent.addLayout(line)
            self.widgets["namespace_role"] = ("choice", target)
            self.widgets["range_role"] = ("choice", source)
            self.widgets["range_object"] = ("text", field)
            return
        if kind == "copy_attributes":
            self.copy_attribute_rows = []
            self.copy_attribute_list = QtWidgets.QVBoxLayout()
            self.copy_attribute_list.setSpacing(3)
            for attribute in value or []:
                self._add_copy_attribute(attribute)
            parent.addLayout(self.copy_attribute_list)
            add = QtWidgets.QPushButton("+ Add Attribute")
            add.clicked.connect(lambda checked=False: self._add_copy_attribute())
            parent.addWidget(add)
            self.widgets[key] = (kind, self.copy_attribute_rows)
            return
        if kind == "pole_vector_items":
            self.pole_rows = []
            self.pole_list = QtWidgets.QVBoxLayout()
            self.pole_list.setSpacing(5)
            for item in value or []:
                self._add_pole_item(item)
            parent.addLayout(self.pole_list)
            add = QtWidgets.QPushButton("+ Add Item")
            add.clicked.connect(lambda checked=False: self._add_pole_item())
            parent.addWidget(add)
            self.widgets[key] = (kind, self.pole_rows)
            return
        if kind == "transform_items":
            self.transform_rows = []
            self.transform_list = QtWidgets.QVBoxLayout()
            self.transform_list.setSpacing(5)
            data = _module("Transform").NormalizeSettings(_get_step(self.identifier)["data"])
            for item in data["items"]:
                self._add_transform_item(item)
            parent.addLayout(self.transform_list)
            add = QtWidgets.QPushButton("+ Add Item")
            add.clicked.connect(lambda checked=False: self._add_transform_item())
            parent.addWidget(add)
            self.widgets[key] = (kind, self.transform_rows)
            return
        if kind == "constraint_pairs":
            data = _module(self.kind).NormalizeSettings(_get_step(self.identifier)["data"])
            namespace_row = QtWidgets.QHBoxLayout()
            namespace_row.setSpacing(4)
            self.constraint_roles = {}
            for role_key, role_label in (("from_role", "From"), ("to_role", "To")):
                roles = ["Rig", "Anim", "REF"]
                role = QtWidgets.QComboBox()
                role.addItems(roles)
                role.setCurrentText(data[role_key])
                role.currentIndexChanged.connect(_queue_save)
                namespace_row.addWidget(QtWidgets.QLabel(role_label))
                namespace_row.addWidget(role, 1)
                self.constraint_roles[role_key] = role
                self.widgets[role_key] = ("choice", role)
            if self.kind == "Connect":
                maintain = QtWidgets.QCheckBox("Maintain")
                maintain.setToolTip("Maintain Offset for all constraints in this module")
                maintain.setChecked(data["maintain_offset"])
                maintain.toggled.connect(_queue_save)
                namespace_row.addWidget(maintain)
                self.widgets["maintain_offset"] = ("bool", maintain)
            if self.kind == "Constraint":
                extra = QtWidgets.QCheckBox("Extra Joint")
                extra.setToolTip("Create an aligned intermediate joint; otherwise constrain From directly to To")
                extra.setChecked(data["use_extra_joint"])
                extra.toggled.connect(_queue_save)
                namespace_row.addWidget(extra)
                self.widgets["use_extra_joint"] = ("bool", extra)
            parent.addLayout(namespace_row)
            if self.kind == "Connect":
                roots = QtWidgets.QHBoxLayout()
                for root_key, role_key, label in (("source_root", "from_role", "Source Root"),
                                                   ("target_root", "to_role", "Target Root")):
                    field = QtWidgets.QLineEdit(data[root_key])
                    field.setPlaceholderText(label)
                    field.setToolTip(label)
                    field.setMinimumWidth(0)
                    field.textChanged.connect(_queue_save)
                    pick = QtWidgets.QPushButton("Pick")
                    pick.setFixedWidth(36)
                    role = self.constraint_roles[role_key]
                    pick.clicked.connect(lambda checked=False, f=field, r=role:
                                         _safe(lambda: _pick_constraint_object(f, r)))
                    roots.addWidget(field, 1)
                    roots.addWidget(pick)
                    self.widgets[root_key] = ("text", field)
                parent.addLayout(roots)
            self._make_rotate_pairs(parent, data["pairs"])
            self.widgets[key] = (kind, self.rotate_pair_rows)
            return
        if kind in ("rotate_pairs", "match_rotate_pairs"):
            self._make_rotate_pairs(parent, value)
            self.widgets[key] = (kind, self.rotate_pair_rows)
            return
        if kind in ("create_joint_items", "saved_matrix_items"):
            self.create_joint_rows = []
            self.create_joint_list = QtWidgets.QVBoxLayout()
            self.create_joint_list.setSpacing(4)
            data = _module(self.kind).NormalizeSettings(_get_step(self.identifier)["data"])
            for item in data["items"]:
                self._add_create_joint_item(item)
            parent.addLayout(self.create_joint_list)
            add = QtWidgets.QPushButton("+ Add Item")
            add.clicked.connect(lambda checked=False: self._add_create_joint_item())
            parent.addWidget(add)
            self.widgets[key] = (kind, self.create_joint_rows)
            return
        if kind == "set_values":
            self._make_set_values(parent, value)
            self.widgets[key] = (kind, self.set_value_rows)
            return
        if kind == "pairs":
            self._make_mapping(parent, value or [])
            self.widgets[key] = (kind, self.pairs_tree)
            return
        if kind == "scale_target":
            group = QtWidgets.QGroupBox(label)
            layout = QtWidgets.QGridLayout(group)
            layout.setContentsMargins(7, 8, 7, 7)
            layout.setHorizontalSpacing(5)
            data = value if isinstance(value, dict) else {}
            role = QtWidgets.QComboBox()
            role.addItems(["Rig", "Anim", "REF"])
            role.setCurrentText(str(data.get("role") or "Rig"))
            role.currentIndexChanged.connect(_queue_save)
            object_field = QtWidgets.QLineEdit(str(data.get("object") or ""))
            object_field.setMinimumWidth(0)
            object_field.setPlaceholderText("Pick scale object")
            object_field.textChanged.connect(_queue_save)
            pick_button = QtWidgets.QPushButton("Pick Object")
            pick_button.setToolTip(
                "Pick a transform or joint to capture its namespace and "
                "object name. Assign X/Y/Z attributes independently below.")
            pick_button.clicked.connect(
                lambda checked=False: _safe(
                    lambda: _pick_scale_destination(role, object_field)))

            layout.addWidget(QtWidgets.QLabel("Namespace"), 0, 0)
            layout.addWidget(role, 0, 1)
            layout.addWidget(pick_button, 0, 2)
            layout.addWidget(QtWidgets.QLabel("Object"), 1, 0)
            layout.addWidget(object_field, 1, 1, 1, 2)

            previous = data.get("attributes")
            if not isinstance(previous, dict):
                # A saved single-channel Match Scale must keep its behavior.
                legacy_attr = str(data.get("attribute") or "").strip()
                previous = ({"X": legacy_attr, "Y": "-", "Z": "-"}
                            if legacy_attr else {})
            attribute_widgets = {}
            for index, axis in enumerate("XYZ", start=2):
                field = QtWidgets.QLineEdit(
                    str(previous.get(axis) or ""))
                field.setMinimumWidth(0)
                field.setPlaceholderText("scale" + axis)
                field.setToolTip(
                    "If ALL Scale X/Y/Z fields are empty, use native "
                    "scaleX/scaleY/scaleZ. If ANY custom channel is filled, "
                    "other blank fields are ignored. Duplicate channels "
                    "(including GlobalScale) are applied only once. "
                    "'-' explicitly skips an axis.")
                field.textChanged.connect(_queue_save)
                pick_axis = QtWidgets.QPushButton("Pick")
                pick_axis.setFixedWidth(50)
                pick_axis.setToolTip(
                    "Select exactly one attribute of the scale object "
                    "in the Maya Channel Box, then Pick Scale {}.".format(
                        axis))
                pick_axis.clicked.connect(
                    lambda checked=False, current_axis=axis, target=field:
                    _safe(lambda: _pick_scale_axis_attribute(
                        current_axis, role, object_field, target)))
                layout.addWidget(QtWidgets.QLabel("Scale " + axis), index, 0)
                layout.addWidget(field, index, 1)
                layout.addWidget(pick_axis, index, 2)
                attribute_widgets[axis] = field
            hint = QtWidgets.QLabel(
                "All empty = scale XYZ. Custom channel(s) = apply each "
                "unique attribute once; blank axes are ignored.")
            hint.setWordWrap(True)
            layout.addWidget(hint, 5, 0, 1, 3)
            parent.addWidget(group)
            self.widgets[key] = (
                kind, (role, object_field, attribute_widgets))
            return
        if kind == "transform9":
            parent.addWidget(QtWidgets.QLabel(label))
            grid = QtWidgets.QGridLayout()
            grid.setHorizontalSpacing(5)
            grid.setVerticalSpacing(4)
            for column, axis in enumerate(("X", "Y", "Z"), start=1):
                grid.addWidget(QtWidgets.QLabel(axis), 0, column)
            mapping = {}
            stored = value if isinstance(value, dict) else {}
            for row_number, group in enumerate(
                    ("translate", "rotate", "scale"), start=1):
                grid.addWidget(QtWidgets.QLabel(group.capitalize()),
                               row_number, 0)
                numbers = stored.get(group, [0.0, 0.0, 0.0])
                if not isinstance(numbers, (list, tuple)) or len(numbers) != 3:
                    numbers = [0.0, 0.0, 0.0]
                controls = []
                for column in range(3):
                    # Plain numeric text field: no spin buttons and no
                    # wheel-driven value changes while hovering the form.
                    field = QtWidgets.QLineEdit(str(numbers[column]))
                    validator = QtGui.QDoubleValidator(field)
                    validator.setLocale(QtCore.QLocale.c())
                    field.setValidator(validator)
                    field.setAlignment(QtCore.Qt.AlignRight)
                    field.setToolTip(
                        "Type a numeric offset for local {} {}. "
                        "Mouse wheel does not change this field.".format(
                            group, ("X", "Y", "Z")[column]))
                    field.textChanged.connect(_queue_save)
                    field.setMinimumWidth(0)
                    grid.addWidget(field, row_number, column + 1)
                    controls.append(field)
                mapping[group] = controls
            parent.addLayout(grid)
            self.widgets[key] = (kind, mapping)
            return
        if kind == "animation_source":
            # A single picker with a persistent mode and a shared path edit.
            parent.addWidget(QtWidgets.QLabel(label))
            row = QtWidgets.QHBoxLayout()
            mode = QtWidgets.QComboBox()
            mode.addItems(["File", "Folder"])
            saved_mode = str(_get_step(self.identifier)["data"].get(
                "old_animations_mode", "File")).title()
            index = mode.findText(saved_mode)
            mode.setCurrentIndex(max(index, 0))
            mode.setToolTip("File: one animation; Folder: every supported file")
            row.addWidget(mode)
            field = QtWidgets.QLineEdit(str(value or ""))
            field.setMinimumWidth(0)
            field.textChanged.connect(_queue_save)
            row.addWidget(field, 1)
            browse = QtWidgets.QPushButton("Browse")
            browse.clicked.connect(
                lambda checked=False: _safe(
                    lambda: _browse_path(field, mode.currentText().lower())))
            row.addWidget(browse)
            parent.addLayout(row)
            self.widgets[key] = ("text", field)
            self.widgets["old_animations_mode"] = ("choice", mode)
            # A path selected for the previous mode is no longer valid.
            mode.currentIndexChanged.connect(lambda _: field.clear())
            mode.currentIndexChanged.connect(_queue_save)
            return
        if kind == "bool":
            widget = QtWidgets.QCheckBox(label)
            widget.setChecked(bool(value))
            widget.toggled.connect(_queue_save)
            parent.addWidget(widget)
            self.widgets[key] = (kind, widget)
            return

        compact_scale_field = self.kind == "Scale" and key in (
            "source_role", "old_low", "old_high",
            "target_role", "new_low", "new_high")
        if not compact_scale_field:
            caption = QtWidgets.QLabel(label)
            caption.setWordWrap(True)
            parent.addWidget(caption)
        if kind == "script":
            widget = QtWidgets.QPlainTextEdit()
            widget.setPlainText(str(value or ""))
            widget.setMinimumHeight(130)
            widget.setMaximumHeight(360)
            widget.textChanged.connect(_queue_save)
            parent.addWidget(widget)
            self.widgets[key] = (kind, widget)
            return

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        if kind == "int":
            widget = QtWidgets.QSpinBox()
            widget.setRange(-100000, 100000)
            widget.setValue(int(value or 0))
            widget.valueChanged.connect(_queue_save)
        elif kind == "float":
            widget = QtWidgets.QDoubleSpinBox()
            widget.setDecimals(5)
            widget.setRange(-100000.0, 100000.0)
            widget.setValue(float(value or 0.0))
            widget.valueChanged.connect(_queue_save)
        elif kind == "choice":
            widget = QtWidgets.QComboBox()
            widget.addItems([str(x) for x in options])
            current = widget.findText(str(value or ""))
            if current >= 0:
                widget.setCurrentIndex(current)
            widget.currentIndexChanged.connect(_queue_save)
        else:
            widget = QtWidgets.QLineEdit(str(value or ""))
            widget.setMinimumWidth(0)
            widget.textChanged.connect(_queue_save)
        if compact_scale_field:
            widget.setToolTip(label)
        widget.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                             QtWidgets.QSizePolicy.Fixed)
        row.addWidget(widget, 1)

        modes = []
        if kind == "pick":
            modes = [("Pick", "pick")]
        elif kind == "copy_object":
            modes = [("Pick", "copy_object")]
        elif kind == "ik_chain_pick":
            modes = [("Pick", "ik_chain_pick")]
        elif kind == "pick_vertex":
            modes = [("Pick", "pick_vertex")]
        elif kind == "pick_ref":
            modes = [("Pick", "pick_ref")]
        elif kind == "pick_element":
            modes = [("Pick", "pick_element")]
        elif kind == "pick_attr":
            modes = [("Pick", "pick_attr")]
        elif kind in ("file", "ma_fbx", "folder", "python_file"):
            modes = [("Browse", kind)]
        elif kind == "file_or_folder":
            modes = [("File", "file"), ("Folder", "folder")]
        for caption, mode in modes:
            button = QtWidgets.QPushButton(caption)
            button.setFixedWidth(58 if caption == "Browse" else
                                 52 if caption == "Folder" else 46)
            button.clicked.connect(
                lambda checked=False, target=widget, way=mode, field_key=key: _safe(
                    lambda: _pick_constraint_object(target, self.widgets[
                        "source_role" if field_key == "from" else "target_role"][1])
                    if way == "copy_object"
                    else _pick_constraint_object(target, self.widgets["source_role"][1])
                    if way == "pick" and self.kind == "PoleVector"
                    else _pick_transform(target) if way == "pick"
                    else _pick_ik_chain_object(target, self.widgets[
                        "target_role" if field_key in ("ik", "pole") else "source_role"][1],
                        _get_step(self.identifier).get("group_id", "")) if way == "ik_chain_pick"
                    else _pick_scale_vertex(target, self.widgets[
                        "source_role" if field_key in ("vertex1", "vertex2") else "target_role"][1],
                        _get_step(self.identifier).get("group_id", ""))
                    if way == "pick_vertex"
                    else _pick_scale_reference(target, self.widgets[
                        "source_role" if field_key in ("old_low", "old_high") else "target_role"][1],
                        _get_step(self.identifier).get("group_id", "")) if way == "pick_ref"
                    else _pick_offset_element(target) if way == "pick_element"
                    else _pick_channel_attribute(
                        target, self.widgets["object"][1])
                    if way == "pick_attr"
                    else _browse_path(target, way)))
            row.addWidget(button)
        parent.addLayout(row)
        self.widgets[key] = (kind, widget)

    def _add_copy_attribute(self, value=""):
        line = QtWidgets.QWidget(self.details)
        layout = QtWidgets.QHBoxLayout(line)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        attribute = QtWidgets.QLineEdit(str(value or ""))
        attribute.setMinimumWidth(0)
        attribute.setPlaceholderText("Attribute")
        attribute.textChanged.connect(_queue_save)
        pick = QtWidgets.QPushButton("Pick")
        pick.setFixedWidth(44)
        pick.setToolTip("Pick one Channel Box attribute from Object From")
        pick.clicked.connect(lambda checked=False: _safe(
            lambda: _pick_copy_source_attribute(attribute, self.widgets["from"][1],
                                                self.widgets["source_role"][1])))
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        layout.addWidget(attribute, 1)
        layout.addWidget(pick)
        layout.addWidget(delete)
        row = {"frame": line, "attribute": attribute}
        self.copy_attribute_rows.append(row)
        self.copy_attribute_list.addWidget(line)
        delete.clicked.connect(lambda checked=False: self._remove_copy_attribute(row))
        _queue_save()

    def _remove_copy_attribute(self, row):
        self.copy_attribute_rows.remove(row)
        self.copy_attribute_list.removeWidget(row["frame"])
        row["frame"].deleteLater()
        _queue_save()

    def _add_create_joint_item(self, data=None):
        saved_matrix = self.kind == "MatchSavedMatrix"
        data = (_module(self.kind).ItemData(data or {}) if saved_matrix
                else _module("CreateJoint").JointData(data or {}))
        frame = QtWidgets.QFrame(self.details)
        frame.setFrameShape(QtWidgets.QFrame.StyledPanel)
        parent = QtWidgets.QVBoxLayout(frame)
        parent.setContentsMargins(4, 3, 4, 3)
        parent.setSpacing(3)
        fields = {"frame": frame}
        if saved_matrix:
            root_line = QtWidgets.QHBoxLayout()
            root_line.setSpacing(4)
            root_role = QtWidgets.QComboBox()
            root_role.addItems(["Rig", "Anim", "REF"])
            root_role.setCurrentText(data["root_role"])
            root_role.currentIndexChanged.connect(_queue_save)
            root_field = QtWidgets.QLineEdit(data["root"])
            root_field.setMinimumWidth(0)
            root_field.setPlaceholderText("Reference Root (optional)")
            root_field.setToolTip("Pick the reference root before Pick Matrix. Leave empty for world space.")
            root_field.textChanged.connect(_queue_save)
            root_pick = QtWidgets.QPushButton("Pick Root")
            root_pick.clicked.connect(lambda checked=False: _safe(
                lambda: _pick_pair_object(root_field, root_role)))
            root_line.addWidget(root_role)
            root_line.addWidget(root_field, 1)
            root_line.addWidget(root_pick)
            parent.addLayout(root_line)
            fields.update(root_role=root_role, root=root_field,
                          matrix_space=data["matrix_space"])
        matrix_row = QtWidgets.QHBoxLayout()
        matrix_row.setSpacing(4)
        matrix_field = QtWidgets.QLineEdit()
        matrix_field.setReadOnly(True)
        matrix_field.setMinimumWidth(0)
        matrix_field.setPlaceholderText("World Matrix")
        def show_matrix(values):
            text = json.dumps(values, separators=(",", ":")) if values else ""
            matrix_field.setText(text)
            if saved_matrix:
                space = fields["matrix_space"]
                label = "Root Relative Matrix" if space == "root" else "World Matrix"
                matrix_field.setPlaceholderText(label)
                matrix_field.setToolTip(label + ("\n" + text if text else "\nSelect an object and Pick Matrix"))
            else:
                matrix_field.setToolTip(text or "Select an object and Pick Matrix")
        show_matrix(data["matrix"])
        def pick_matrix():
            selected = cmds.ls(selection=True, long=True, objectsOnly=True) or []
            if len(selected) != 1 or cmds.nodeType(selected[0]) not in ("transform", "joint"):
                raise ValueError("Select exactly one Maya transform or joint.")
            if saved_matrix:
                root_name = root_field.text().strip()
                root_node = None
                if root_name:
                    owner = _get_step(self.identifier).get("group_id")
                    general = _general_from_form(owner)
                    namespace = _constraint_role_namespace(root_role.currentText(), general)
                    if not namespace:
                        raise ValueError("Reference Root namespace is unavailable.")
                    root_node = rt.resolve(namespace, root_name)
                values = _module("MatchSavedMatrix").CaptureMatrix(selected[0], root_node)
                fields["matrix_space"] = "root" if root_node else "world"
                show_matrix(values)
                _queue_save()
            else:
                show_matrix(cmds.xform(selected[0], query=True, worldSpace=True, matrix=True))
        matrix_field.textChanged.connect(_queue_save)
        matrix_pick = QtWidgets.QPushButton("Pick Matrix")
        matrix_pick.clicked.connect(lambda checked=False: _safe(pick_matrix))
        matrix_row.addWidget(matrix_field, 1)
        matrix_row.addWidget(matrix_pick)
        parent.addLayout(matrix_row)
        fields["matrix"] = matrix_field

        line = QtWidgets.QHBoxLayout()
        line.setSpacing(4)
        role = QtWidgets.QComboBox()
        role.addItems(["Rig", "Anim", "REF"])
        role.setCurrentText(data["target_role" if saved_matrix else "parent_role"])
        role.currentIndexChanged.connect(_queue_save)
        field = QtWidgets.QLineEdit(data["target" if saved_matrix else "parent"])
        field.setMinimumWidth(0)
        field.setPlaceholderText("Affect Object" if saved_matrix else "Parent")
        field.textChanged.connect(_queue_save)
        pick = QtWidgets.QPushButton("Pick")
        pick.setFixedWidth(44)
        pick.clicked.connect(lambda checked=False: _safe(
            lambda: _pick_pair_object(field, role)))
        line.addWidget(role)
        line.addWidget(field, 1)
        line.addWidget(pick)
        parent.addLayout(line)
        fields["parent_role"] = role
        fields["parent"] = field

        if saved_matrix:
            options = QtWidgets.QHBoxLayout()
            options.setSpacing(4)
            for key, short, tooltip in (
                    ("position", "P", "Match saved world position"),
                    ("rotate", "R", "Match saved world rotation"),
                    ("scale", "S", "Match saved world scale magnitudes; off preserves local scale")):
                check = QtWidgets.QCheckBox(short)
                check.setChecked(data[key])
                check.setToolTip(tooltip)
                check.toggled.connect(_queue_save)
                options.addWidget(check)
                fields[key] = check
            mirror = QtWidgets.QCheckBox("Mirror")
            mirror.setToolTip("Mirror across YZ in saved matrix space; swap L/R Affect and sided Root names")
            mirror.setChecked(data["mirror"])
            mirror.toggled.connect(_queue_save)
            options.addWidget(mirror)
            options.addStretch(1)
            delete = QtWidgets.QPushButton("X")
            delete.setFixedWidth(24)
            options.addWidget(delete)
            parent.addLayout(options)
            fields["mirror"] = mirror
            self.create_joint_rows.append(fields)
            self.create_joint_list.addWidget(frame)
            delete.clicked.connect(lambda checked=False: self._remove_create_joint_item(fields))
            _queue_save()
            return

        name = QtWidgets.QLineEdit(data["name"])
        name.setMinimumWidth(0)
        name.setToolTip("Leave empty to use ParentName_extraJoint")
        def update_placeholder(*args):
            parent_name = rt.leaf(fields["parent"].text().strip())
            name.setPlaceholderText(parent_name + "_extraJoint" if parent_name
                                    else "Name (ParentName_extraJoint)")
        fields["parent"].textChanged.connect(update_placeholder)
        name.textChanged.connect(_queue_save)
        update_placeholder()
        options = QtWidgets.QHBoxLayout()
        options.setSpacing(4)
        options.addWidget(name, 1)
        mirror = QtWidgets.QCheckBox("Mirror")
        mirror.setToolTip("Mirror world matrix across YZ and swap L/R parent and joint names")
        mirror.setChecked(data["mirror"])
        mirror.toggled.connect(_queue_save)
        options.addWidget(mirror)
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        options.addWidget(delete)
        parent.addLayout(options)
        fields.update(name=name, mirror=mirror)
        self.create_joint_rows.append(fields)
        self.create_joint_list.addWidget(frame)
        delete.clicked.connect(lambda checked=False: self._remove_create_joint_item(fields))
        _queue_save()

    def _remove_create_joint_item(self, row):
        self.create_joint_rows.remove(row)
        self.create_joint_list.removeWidget(row["frame"])
        row["frame"].deleteLater()
        _queue_save()

    def _add_pole_item(self, data=None):
        data = _module("PoleVector").ItemData(data)
        frame = QtWidgets.QFrame(self.details)
        frame.setFrameShape(QtWidgets.QFrame.StyledPanel)
        grid = QtWidgets.QGridLayout(frame)
        grid.setContentsMargins(5, 4, 5, 4)
        grid.setSpacing(4)
        role = QtWidgets.QComboBox()
        role.addItems(["Rig", "Anim", "REF"])
        role.setCurrentText(data["source_role"])
        role.currentIndexChanged.connect(_queue_save)
        grid.addWidget(role, 0, 0, 1, 2)
        mirror = QtWidgets.QCheckBox("Mirror")
        mirror.setChecked(bool(data["mirror"]))
        mirror.toggled.connect(_queue_save)
        grid.addWidget(mirror, 0, 2)
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        grid.addWidget(delete, 0, 3)
        row = {"frame": frame, "source_role": role, "mirror": mirror}
        for index, (key, label) in enumerate(
                (("start", "Start Joint"), ("middle", "Middle Joint"), ("end", "End Joint")), 1):
            field = QtWidgets.QLineEdit(data[key])
            field.setPlaceholderText(label)
            field.setMinimumWidth(0)
            field.textChanged.connect(_queue_save)
            pick = QtWidgets.QPushButton("Pick")
            pick.setFixedWidth(40)
            pick.clicked.connect(lambda checked=False, f=field, r=role:
                                 _safe(lambda: _pick_constraint_object(f, r)))
            grid.addWidget(field, index, 0)
            grid.addWidget(pick, index, 1)
            row[key] = field
        name = QtWidgets.QLineEdit(data["name"])
        name.setPlaceholderText("Locator Name (optional)")
        name.setMinimumWidth(0)
        name.textChanged.connect(_queue_save)
        grid.addWidget(name, 1, 2, 1, 2)
        ratio = QtWidgets.QDoubleSpinBox()
        ratio.setDecimals(5)
        ratio.setRange(0.00001, 100000.0)
        ratio.setValue(float(data["distance_ratio"]))
        ratio.valueChanged.connect(_queue_save)
        grid.addWidget(QtWidgets.QLabel("Distance Ratio"), 2, 2, 1, 2)
        grid.addWidget(ratio, 3, 2, 1, 2)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(2, 1)
        row.update(name=name, distance_ratio=ratio)
        self.pole_rows.append(row)
        self.pole_list.addWidget(frame)
        delete.clicked.connect(lambda checked=False: self._remove_pole_item(row))
        _queue_save()

    def _remove_pole_item(self, row):
        self.pole_rows.remove(row)
        self.pole_list.removeWidget(row["frame"])
        row["frame"].deleteLater()
        _queue_save()

    def _add_transform_item(self, data=None):
        data = _module("Transform").ItemData(data or {})
        frame = QtWidgets.QFrame(self.details)
        frame.setFrameShape(QtWidgets.QFrame.StyledPanel)
        content = QtWidgets.QVBoxLayout(frame)
        content.setContentsMargins(5, 4, 5, 4)
        content.setSpacing(3)
        header = QtWidgets.QHBoxLayout()
        role = QtWidgets.QComboBox()
        role.addItems(["Rig", "Anim", "REF"])
        role.setCurrentText(data["source"])
        role.currentIndexChanged.connect(_queue_save)
        field = QtWidgets.QLineEdit(data["object"])
        field.setPlaceholderText("Object")
        field.setMinimumWidth(0)
        field.textChanged.connect(_queue_save)
        pick = QtWidgets.QPushButton("Pick")
        pick.setFixedWidth(40)
        pick.clicked.connect(lambda checked=False: _safe(
            lambda: _pick_pair_object(field, role)))
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        header.addWidget(role)
        header.addWidget(field, 1)
        header.addWidget(pick)
        mirror = QtWidgets.QCheckBox("Mirror")
        mirror.setChecked(data.get("mirror", False))
        mirror.setToolTip("Apply the same local XYZ offsets to the opposite-side object")
        mirror.toggled.connect(_queue_save)
        header.addWidget(mirror)
        header.addWidget(delete)
        content.addLayout(header)
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(2)
        offsets = {}
        for index, group in enumerate(("translate", "rotate", "scale")):
            label = QtWidgets.QLabel(group.title())
            label.setAlignment(QtCore.Qt.AlignCenter)
            label.setToolTip(group.title() + " offsets: X, Y, Z")
            grid.addWidget(label, 0, index * 3, 1, 3)
            offsets[group] = []
            for column, (axis, number) in enumerate(zip("XYZ", data["offsets"][group])):
                control = QtWidgets.QLineEdit(str(number))
                validator = QtGui.QDoubleValidator(control)
                validator.setLocale(QtCore.QLocale.c())
                control.setValidator(validator)
                control.setAlignment(QtCore.Qt.AlignRight)
                control.setMinimumWidth(0)
                control.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                      QtWidgets.QSizePolicy.Fixed)
                control.textChanged.connect(_queue_save)
                control.setToolTip("Additive local {} {}".format(group, axis))
                grid.addWidget(control, 1, index * 3 + column)
                grid.setColumnStretch(index * 3 + column, 1)
                offsets[group].append(control)
        content.addLayout(grid)
        row = {"frame": frame, "source": role, "object": field,
               "offsets": offsets, "mirror": mirror}
        self.transform_rows.append(row)
        self.transform_list.addWidget(frame)
        delete.clicked.connect(lambda checked=False: self._remove_transform_item(row))
        _queue_save()

    def _remove_transform_item(self, row):
        self.transform_rows.remove(row)
        self.transform_list.removeWidget(row["frame"])
        row["frame"].deleteLater()
        _queue_save()

    def _make_rotate_pairs(self, parent, pairs):
        """Editable pairs; mapped Match Transform owns shared asset roles."""
        self.rotate_pair_rows = []
        if self.kind in ("MatchRotate", "MatchChain"):
            module = _module(self.kind)
            data = module.NormalizeSettings(_get_step(self.identifier)["data"])
            pairs = data["pairs"]
            self.match_roles = {}
            namespace_row = QtWidgets.QHBoxLayout()
            namespace_row.setSpacing(6)
            for key, title in (("from_role", "Control Namespace" if self.kind == "MatchChain" else "Source Namespace"),
                               ("to_role", "Joint / FK Namespace" if self.kind == "MatchChain" else "Affect Namespace")):
                column = QtWidgets.QVBoxLayout()
                column.setSpacing(3)
                label = QtWidgets.QLabel(title)
                label.setStyleSheet("font-weight: bold;")
                column.addWidget(label)
                role = QtWidgets.QComboBox()
                role.addItems(list(module.ROLES))
                if data[key] == module.MIXED_ROLE:
                    role.addItem(module.MIXED_ROLE)
                    role.setToolTip("Legacy pairs use different namespaces. Choose Rig, Anim or REF to use a shared namespace for this column.")
                role.setCurrentText(data[key])
                role.currentIndexChanged.connect(lambda index, k=key:
                                                 self._match_role_changed(k))
                self.match_roles[key] = role
                self.widgets[key] = ("choice", role)
                column.addWidget(role)
                namespace_row.addLayout(column, 1)
            parent.addLayout(namespace_row)
            if self.kind == "MatchChain":
                label = QtWidgets.QLabel("Root to End | Last Source = IK Goal | Joint / FK Control Affect | Rotation Only")
                label.setWordWrap(True)
                parent.addWidget(label)
        self.rotate_pair_container = RetargetPairContainer(self)
        self.rotate_pair_layout = QtWidgets.QVBoxLayout(self.rotate_pair_container)
        self.rotate_pair_layout.setContentsMargins(0, 0, 0, 0)
        self.rotate_pair_layout.setSpacing(5)
        for item in pairs if isinstance(pairs, list) else []:
            self._add_rotate_pair_row(item)
        parent.addWidget(self.rotate_pair_container)
        add = QtWidgets.QPushButton("+ Add Pair")
        add.clicked.connect(
            lambda checked=False: self._add_rotate_pair_row())
        if self.kind in ("Constraint", "Connect"):
            buttons = QtWidgets.QHBoxLayout()
            buttons.addWidget(add, 1)
            match = QtWidgets.QPushButton("Match by Name")
            match.setToolTip("Add unique matching joint/control names from From and To namespaces")
            match.clicked.connect(lambda checked=False: _safe(self._constraint_match_by_name))
            buttons.addWidget(match, 1)
            check = QtWidgets.QPushButton("Check Duplicate")
            check.setToolTip("Highlight repeated To objects, including mirror pairs and enabled Constraint modules")
            check.clicked.connect(lambda checked=False: _safe(self._constraint_check_duplicates))
            buttons.addWidget(check, 1)
            parent.addLayout(buttons)
        else:
            parent.addWidget(add)

    def _match_role_changed(self, key):
        mixed = self.match_roles[key].currentText() == "Mixed (legacy)"
        for row in self.rotate_pair_rows:
            row[key].setVisible(mixed)
        _queue_save()

    def _pick_mapped_transform_object(self, field, key, pair_role):
        role = self.match_roles[key]
        if role.currentText() == "Mixed (legacy)":
            role = pair_role
        # A Pick must not change the shared namespace for every other pair.
        owner = _get_step(self.identifier).get("group_id", "")
        general = _group_general(_root_general_from_form(), _live_group(owner))
        clip = (_STATE.get("context", {}).get("animation_path")
                if _STATE.get("context", {}).get("animation_group_id") == owner else None)
        general = _effective_general(general, clip)
        role_key = {"Rig": "new_namespace", "Anim": "old_animations_namespace",
                    "REF": "reference_pose_namespace"}[role.currentText()]
        namespace = str(general.get(role_key) or "").strip(":")
        node = _selected_pick_transform().split("|")[-1]
        if node.rpartition(":")[0].lstrip(":") != namespace:
            raise ValueError("Pick an object in {} namespace ({}) for {}.".format(
                role.currentText(), namespace, "Source" if key == "from_role" else "Affect"))
        field.setText(rt.leaf(node))

    def _constraint_match_by_name(self):
        settings = self.settings()["data"]
        context = _general_context(_general_from_form(_get_step(self.identifier).get("group_id")), {})
        pairs = _module("Constraint").MatchByName(settings, context)
        if self.kind == "Connect":
            pairs = [dict(pair, translate=True, rotate=True) for pair in pairs]
        if pairs:
            for row in list(self.rotate_pair_rows):
                if not row["from"].text().strip() and not row["to"].text().strip():
                    self._remove_rotate_pair_row(row)
            for pair in pairs:
                self._add_rotate_pair_row(pair)
        _status("Constraint: added {} matching name pair(s).".format(len(pairs)))

    def _constraint_rows_data(self):
        return {"from_role": self.constraint_roles["from_role"].currentText(),
                "to_role": self.constraint_roles["to_role"].currentText(),
                "pairs": [dict({key: row[key].text().strip() for key in ("from", "to")},
                               **{key: row[key].isChecked() for key in
                                  ("translate", "rotate", "scale", "mirror")})
                          for row in self.rotate_pair_rows]}

    def _constraint_check_duplicates(self, picked=None):
        cards = {self.identifier: self}
        all_cards = UIs.get("cards", {})
        for identifier, card in all_cards.items():
            if card.kind in ("Constraint", "Connect") and card is not self and card.enabled.isChecked():
                cards[identifier] = card
        settings = [(identifier, card._constraint_rows_data())
                    for identifier, card in cards.items()]
        groups = _constraint_duplicate_groups(
            settings, _general_from_form(), _module("Constraint")._mirror_name)
        marks = {}
        for (side, namespace, name), members in groups.items():
            label = "{}: {}:{}".format(side.title(), namespace, name)
            for member in members:
                marks.setdefault(member, {}).setdefault(side, []).append(label)
        for identifier, card in all_cards.items():
            if card.kind not in ("Constraint", "Connect"):
                continue
            for index, row in enumerate(card.rotate_pair_rows):
                flags = marks.get((identifier, index), {})
                row["frame"].setStyleSheet(
                    "QFrame#ConstraintPairRow { border: 1px solid #d99b42; border-radius: 3px; }"
                    if flags else "")
                for side in ("from", "to"):
                    field = row[side]
                    field.setStyleSheet("QLineEdit { border: 1px solid #e0a14a; background: #503821; color: #fff1d6; }"
                                        if side in flags else "")
                    field.setToolTip("\n".join(flags.get(side, [])) or side.title())
        if picked is not None:
            row, side = picked
            index = self.rotate_pair_rows.index(row)
            labels = marks.get((self.identifier, index), {}).get(side, [])
            if labels and side == "to":
                QtWidgets.QMessageBox.warning(
                    self, "Duplicate Constraint Object",
                    "Repeated object:\n" + "\n".join(labels)
                    + "\n\nThe value is kept. Check highlighted pairs.")
        else:
            _status("Constraint: {} repeated object(s), {} highlighted pair(s).".format(
                len(groups), len(marks)))
        return groups

    def _constraint_pick(self, row, side, field, role):
        if _pick_constraint_object(field, role):
            self._constraint_check_duplicates(picked=(row, side))

    def _add_rotate_pair_row(self, data=None):
        vector = self.kind == "MatchRotatePair"
        pair_mirror = self.kind in ("MatchRotatePair", "MatchTransform")
        mapped_transform = self.kind in ("MatchRotate", "MatchChain")
        constraint = self.kind in ("Constraint", "Connect")
        data = _module(self.kind).PairData(
            data if isinstance(data, dict) else {})
        frame = QtWidgets.QFrame(self.rotate_pair_container)
        frame.setFrameShape(QtWidgets.QFrame.StyledPanel)
        if constraint:
            frame.setObjectName("ConstraintPairRow")
        outer = QtWidgets.QHBoxLayout(frame)
        outer.setContentsMargins(3, 3, 4, 3)
        outer.setSpacing(3)
        row = {"frame": frame}
        grip = RetargetPairDragHandle(self.rotate_pair_container, row, frame)
        outer.addWidget(grip, 0, QtCore.Qt.AlignTop)
        content = QtWidgets.QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(3)
        outer.addLayout(content, 1)
        if pair_mirror:
            header = QtWidgets.QHBoxLayout()
            title = QtWidgets.QLabel()
            row["title"] = title
            header.addWidget(title)
            header.addStretch(1)
            mirror = QtWidgets.QCheckBox("Mirror")
            mirror.setChecked(data["mirror"])
            mirror.setToolTip("Also match the opposite-side From and To objects")
            mirror.toggled.connect(_queue_save)
            header.addWidget(mirror)
            row["mirror"] = mirror
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        delete.setToolTip("Delete this pair")
        if pair_mirror:
            header.addWidget(delete)
            content.addLayout(header)

        columns = QtWidgets.QHBoxLayout()
        columns.setSpacing(6)
        for side in ("from", "to"):
            column = QtWidgets.QVBoxLayout()
            column.setSpacing(3)
            if self.kind in ("MatchRotatePair", "MatchTransform"):
                title = QtWidgets.QLabel("Source (From)" if side == "from" else "Affect (To)")
                title.setStyleSheet("font-weight: bold;")
                title.setToolTip("Read transform from this object" if side == "from"
                                 else "Apply selected transform channels to this object")
                column.addWidget(title)
            fields = [(side, ("Control" if side == "from" else "Joint / FK Control") if self.kind == "MatchChain" else side.title())]
            if vector:
                fields.append((side + "_child", side.title() + " Child"))
            for key, placeholder in fields:
                if constraint:
                    role = self.constraint_roles[key + "_role"]
                else:
                    role = QtWidgets.QComboBox()
                    role.addItems(["Rig", "Anim", "REF"])
                    role.setCurrentText(data[key + "_role"])
                    role.currentIndexChanged.connect(_queue_save)
                field = QtWidgets.QLineEdit(data[key])
                field.setPlaceholderText(placeholder)
                field.setToolTip(placeholder)
                field.setMinimumWidth(0)
                field.textChanged.connect(_queue_save)
                pick = QtWidgets.QPushButton("Pick")
                pick.setFixedWidth(36)
                if constraint:
                    pick.clicked.connect(lambda checked=False, f=field, r=role, k=key, item=row:
                                         _safe(lambda: self._constraint_pick(item, k, f, r)))
                elif mapped_transform:
                    pick.clicked.connect(lambda checked=False, f=field, r=role, k=key + "_role":
                                         _safe(lambda: self._pick_mapped_transform_object(f, k, r)))
                else:
                    pick.clicked.connect(lambda checked=False, f=field, r=role:
                                         _safe(lambda: _pick_pair_object(f, r)))
                line = QtWidgets.QHBoxLayout()
                line.setSpacing(3)
                if not constraint:
                    line.addWidget(role)
                    if mapped_transform:
                        role.setVisible(self.match_roles[key + "_role"].currentText() == "Mixed (legacy)")
                line.addWidget(field, 1)
                line.addWidget(pick)
                column.addLayout(line)
                row[key + "_role"] = role
                row[key] = field
            columns.addLayout(column, 1)
        if mapped_transform:
            content.addLayout(columns)
            options = QtWidgets.QHBoxLayout()
            options.setSpacing(6)
            for channel, short, tooltip in (
                    ("position", "P", "Match world position"),
                    ("rotate", "R", "Match world rotation with automatic axis mapping"),
                    ("scale", "S", "Match world scale magnitudes using mapped axes")):
                if self.kind == "MatchChain":
                    continue
                check = QtWidgets.QCheckBox(short)
                check.setChecked(data[channel])
                check.setToolTip(tooltip)
                check.toggled.connect(_queue_save)
                options.addWidget(check)
                row[channel] = check
            options.addStretch(1)
            options.addWidget(delete)
            content.addLayout(options)
        elif self.kind == "Constraint":
            content.addLayout(columns)
            options = QtWidgets.QHBoxLayout()
            options.setSpacing(6)
            for channel, short in (("translate", "T"), ("rotate", "R"), ("scale", "S"), ("mirror", "Mirror"), ("maintain_offset", "Maintain Offset")):
                check = QtWidgets.QCheckBox(short)
                check.setToolTip("Keep To pose; when off, map From axes to To if Extra Joint is enabled" if channel == "maintain_offset" else channel.title())
                check.setChecked(data[channel])
                check.toggled.connect(_queue_save)
                options.addWidget(check)
                row[channel] = check
            options.addStretch(1)
            options.addWidget(delete)
            content.addLayout(options)
        else:
            if constraint:
                for channel, short in (("translate", "T"), ("rotate", "R"), ("scale", "S"), ("mirror", "M")):
                    check = QtWidgets.QCheckBox(short)
                    check.setToolTip(channel.title())
                    check.setChecked(data[channel])
                    check.toggled.connect(_queue_save)
                    columns.addWidget(check)
                    if self.kind == "Connect" and channel == "scale":
                        check.hide()
                    row[channel] = check
            if not pair_mirror:
                columns.addWidget(delete)
            content.addLayout(columns)
        delete.clicked.connect(
            lambda checked=False, selected=row:
            self._remove_rotate_pair_row(selected))
        self.rotate_pair_rows.append(row)
        self.rotate_pair_layout.addWidget(frame)
        self._number_rotate_pairs()
        _queue_save()

    def _move_rotate_pair_row(self, row, slot):
        rows = self.rotate_pair_rows
        old = next((i for i, item in enumerate(rows) if item is row), None)
        if old is None:
            return
        index = _pair_drop_index(old, max(0, min(slot, len(rows))))
        if index == old:
            return
        # Preserve the list object stored in self.widgets and move live editors.
        rows.insert(index, rows.pop(old))
        frame = row["frame"]
        self.rotate_pair_layout.removeWidget(frame)
        self.rotate_pair_layout.insertWidget(index, frame)
        self._number_rotate_pairs()
        _queue_save()
        _status("{}: Pair moved {} -> {}. Click Save to keep it.".format(
            self.kind, old + 1, index + 1))

    def _remove_rotate_pair_row(self, row):
        self.rotate_pair_rows.remove(row)
        self.rotate_pair_layout.removeWidget(row["frame"])
        row["frame"].deleteLater()
        self._number_rotate_pairs()
        _queue_save()

    def _number_rotate_pairs(self):
        for index, row in enumerate(self.rotate_pair_rows, start=1):
            if "title" in row:
                row["title"].setText("Pair {:02d}".format(index))

    def _make_set_values(self, parent, value):
        """Build editable, ordered values inside one Set Value module."""
        self.set_value_rows = []
        self.set_value_list = QtWidgets.QVBoxLayout()
        self.set_value_list.setSpacing(5)
        saved = _get_step(self.identifier)["data"]
        items = value if isinstance(value, list) else (
            [saved] if any(key in saved for key in (
                "source", "object", "attribute", "value")) else [])
        for item in items:
            self._add_set_value_row(item)
        parent.addLayout(self.set_value_list)

        add = QtWidgets.QPushButton("+ Add Sub Item")
        add.clicked.connect(lambda checked=False: self._add_set_value_row())
        parent.addWidget(add)

    def _add_set_value_row(self, data=None):
        data = _module("SetValue").ItemData(data if isinstance(data, dict) else {})
        frame = QtWidgets.QFrame(self.details)
        frame.setFrameShape(QtWidgets.QFrame.StyledPanel)
        content = QtWidgets.QVBoxLayout(frame)
        content.setContentsMargins(6, 5, 6, 6)
        content.setSpacing(4)

        header = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel()
        header.addWidget(title)
        header.addStretch(1)
        mirror = QtWidgets.QCheckBox("Mirror")
        mirror.setChecked(bool(data.get("mirror", False)))
        mirror.setToolTip("Set the same attribute and value on the opposite-side object")
        mirror.toggled.connect(_queue_save)
        header.addWidget(mirror)
        delete = QtWidgets.QPushButton("X")
        delete.setToolTip("Remove this Set Value sub-item")
        delete.setFixedWidth(28)
        header.addWidget(delete)
        content.addLayout(header)

        namespace = QtWidgets.QComboBox()
        namespace.addItems(["Rig", "Anim", "REF"])
        namespace.setCurrentText(str(data.get("source") or "Rig"))
        namespace.currentIndexChanged.connect(_queue_save)
        obj = QtWidgets.QLineEdit(str(data.get("object") or ""))
        obj.setMinimumWidth(0)
        obj.setPlaceholderText("Object")
        obj.textChanged.connect(_queue_save)
        pick_obj = QtWidgets.QPushButton("Pick")
        pick_obj.setFixedWidth(44)
        pick_obj.clicked.connect(
            lambda checked=False: _safe(lambda: _pick_pair_object(obj, namespace)))

        first = QtWidgets.QHBoxLayout()
        first.setSpacing(4)
        first.addWidget(QtWidgets.QLabel("Namespace"))
        first.addWidget(namespace)
        first.addWidget(QtWidgets.QLabel("Object"))
        first.addWidget(obj, 1)
        first.addWidget(pick_obj)
        content.addLayout(first)

        attributes = QtWidgets.QVBoxLayout()
        attributes.setSpacing(3)
        content.addLayout(attributes)
        row = {"frame": frame, "title": title, "source": namespace,
               "object": obj, "mirror": mirror, "attributes": [],
               "attribute_layout": attributes}
        for entry in data["attributes"]:
            self._add_set_value_attribute(row, entry)
        add_attribute = QtWidgets.QPushButton("+ Add Attribute")
        add_attribute.clicked.connect(
            lambda checked=False: self._add_set_value_attribute(row))
        content.addWidget(add_attribute)
        delete.clicked.connect(
            lambda checked=False, selected=row:
            self._remove_set_value_row(selected))
        self.set_value_rows.append(row)
        self.set_value_list.addWidget(frame)
        self._number_set_value_rows()
        _queue_save()

    def _add_set_value_attribute(self, row, data=None):
        data = data or {}
        line = QtWidgets.QWidget(row["frame"])
        layout = QtWidgets.QHBoxLayout(line)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        attribute = QtWidgets.QLineEdit(str(data.get("attribute") or ""))
        attribute.setMinimumWidth(0)
        attribute.setPlaceholderText("Attribute")
        attribute.textChanged.connect(_queue_save)
        pick = QtWidgets.QPushButton("Pick")
        pick.setFixedWidth(44)
        pick.setToolTip("Pick a Channel Box attribute and capture its current value")
        value = QtWidgets.QLineEdit(str(data.get("value", "0")))
        pick.clicked.connect(lambda checked=False: _safe(
            lambda: _pick_channel_attribute(attribute, row["object"], value,
                                            row["source"], _get_step(self.identifier).get("group_id"))))
        value.setMinimumWidth(75)
        value.setPlaceholderText("Value / X, Y, Z")
        value.setToolTip("For translate, rotate or scale, enter three values: X, Y, Z")
        value.textChanged.connect(_queue_save)
        delete = QtWidgets.QPushButton("X")
        delete.setFixedWidth(24)
        delete.setToolTip("Remove this attribute")
        layout.addWidget(attribute, 1)
        layout.addWidget(pick)
        layout.addWidget(value, 1)
        layout.addWidget(delete)
        entry = {"frame": line, "attribute": attribute, "value": value}
        row["attributes"].append(entry)
        row["attribute_layout"].addWidget(line)
        delete.clicked.connect(lambda checked=False: self._remove_set_value_attribute(row, entry))
        _queue_save()

    def _remove_set_value_attribute(self, row, entry):
        row["attributes"].remove(entry)
        row["attribute_layout"].removeWidget(entry["frame"])
        entry["frame"].deleteLater()
        _queue_save()

    def _remove_set_value_row(self, row):
        self.set_value_rows.remove(row)
        self.set_value_list.removeWidget(row["frame"])
        row["frame"].deleteLater()
        self._number_set_value_rows()
        _queue_save()

    def _number_set_value_rows(self):
        for index, row in enumerate(self.set_value_rows, start=1):
            row["title"].setText("Sub Item {:02d}".format(index))

    def _make_mapping(self, parent, pairs):
        parent.addWidget(QtWidgets.QLabel(
            "Mapping pairs  |  drag to reorder; double-click to edit; T = translation"))
        self.pairs_tree = RetargetMappingTree()
        self.pairs_tree.setObjectName("RetargetMappingPairs")
        self.pairs_tree.setHeaderLabels(["Old Source", "New Driven", "T"])
        self.pairs_tree.setRootIsDecorated(False)
        self.pairs_tree.setAlternatingRowColors(True)
        self.pairs_tree.setMinimumHeight(165)
        self.pairs_tree.setMaximumHeight(280)
        self.pairs_tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SingleSelection)
        header = self.pairs_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.Fixed)
        header.resizeSection(2, 32)
        for pair in pairs:
            self.pairs_tree.addTopLevelItem(_mapping_item(pair))
        self.pairs_tree.itemChanged.connect(_queue_save)
        parent.addWidget(self.pairs_tree)

        for which, caption in (("old", "Old Source"),
                               ("new", "New Driven")):
            parent.addWidget(QtWidgets.QLabel(caption))
            row = QtWidgets.QHBoxLayout()
            edit = QtWidgets.QLineEdit()
            edit.setMinimumWidth(0)
            row.addWidget(edit, 1)
            pick = QtWidgets.QPushButton("Pick")
            pick.setFixedWidth(46)
            pick.clicked.connect(lambda checked=False, field=edit: _safe(
                lambda: _pick_transform(field)))
            row.addWidget(pick)
            parent.addLayout(row)
            self.widgets["mapping_" + which] = ("text", edit)

        self.pair_translate = QtWidgets.QCheckBox(
            "Transfer Translate for new pair (root motion)")
        parent.addWidget(self.pair_translate)
        row = QtWidgets.QHBoxLayout()
        for name, action in (("Add Pair", self._pair_add),
                             ("Update Pair", self._pair_update),
                             ("Remove", self._pair_remove),
                             ("Auto Map", self._pair_auto_map)):
            button = QtWidgets.QPushButton(name)
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                 QtWidgets.QSizePolicy.Fixed)
            button.clicked.connect(lambda checked=False, fn=action:
                                   _safe(fn))
            row.addWidget(button)
        parent.addLayout(row)
        self.pairs_tree.itemSelectionChanged.connect(self._show_pair)

    def _pairs(self):
        result = []
        for i in range(self.pairs_tree.topLevelItemCount()):
            entry = self.pairs_tree.topLevelItem(i)
            old = rt.leaf(entry.text(0).strip())
            new = rt.leaf(entry.text(1).strip())
            if not old or not new:
                raise ValueError("Mapping pairs require both Old and New.")
            result.append({"old": old, "new": new,
                           "translate": entry.checkState(2) ==
                                        QtCore.Qt.Checked})
        if len({item["new"] for item in result}) != len(result):
            raise ValueError("Each target control can be mapped only once.")
        return result

    def _new_pair(self):
        old = rt.leaf(self.widgets["mapping_old"][1].text().strip())
        new = rt.leaf(self.widgets["mapping_new"][1].text().strip())
        if not old or not new:
            raise ValueError("Pick or type both mapping controls.")
        return {"old": old, "new": new,
                "translate": self.pair_translate.isChecked()}

    def _show_pair(self):
        selected = self.pairs_tree.currentItem()
        if selected is None:
            return
        self.widgets["mapping_old"][1].setText(selected.text(0))
        self.widgets["mapping_new"][1].setText(selected.text(1))
        self.pair_translate.setChecked(
            selected.checkState(2) == QtCore.Qt.Checked)

    def _pair_add(self):
        pair = self._new_pair()
        if pair["new"] in {item["new"] for item in self._pairs()}:
            raise ValueError("Target already mapped: " + pair["new"])
        self.pairs_tree.addTopLevelItem(_mapping_item(pair))
        _save_editor()

    def _pair_update(self):
        selected = self.pairs_tree.currentItem()
        if selected is None:
            raise ValueError("Select a pair to update.")
        pair = self._new_pair()
        if pair["new"] in {item["new"] for item in self._pairs()
                           if item["new"] != rt.leaf(selected.text(1))}:
            raise ValueError("Target already mapped: " + pair["new"])
        selected.setText(0, pair["old"])
        selected.setText(1, pair["new"])
        selected.setCheckState(2, QtCore.Qt.Checked if pair["translate"]
                               else QtCore.Qt.Unchecked)
        _save_editor()

    def _pair_remove(self):
        selected = self.pairs_tree.currentItem()
        if selected is None:
            return
        index = self.pairs_tree.indexOfTopLevelItem(selected)
        self.pairs_tree.takeTopLevelItem(index)
        _save_editor()

    def _pair_auto_map(self):
        source = {}
        target = {}
        for obj in rt.mapping_candidates(rt.OLD_NS):
            source.setdefault(rt.leaf(obj), []).append(obj)
        for obj in rt.mapping_candidates(rt.NEW_NS):
            target.setdefault(rt.leaf(obj), []).append(obj)
        existing = {item["new"] for item in self._pairs()}
        added = 0
        for name in sorted(set(source) & set(target)):
            if (len(source[name]) == len(target[name]) == 1
                    and name not in existing):
                self.pairs_tree.addTopLevelItem(_mapping_item(
                    {"old": name, "new": name, "translate": False}))
                added += 1
        _save_editor()
        _status("{} mapping pair(s) added.".format(added))

    def settings(self):
        """Return JSON-compatible data collected from this card."""
        record = _get_step(self.identifier)
        values = copy.deepcopy(record["data"])
        name = self.name.text().strip() if self.name is not None else _module(self.kind).LABEL
        if not name:
            raise ValueError("Module Name cannot be empty.")
        for key, (kind, widget) in self.widgets.items():
            if key.startswith("mapping_"):
                continue
            if kind == "pairs":
                value = self._pairs()
            elif kind == "fbx_namespace_roles":
                value = list(dict.fromkeys(role.currentText() for _, role in widget))
            elif kind == "saved_matrix_items":
                value = [{"matrix": json.loads(row["matrix"].text()) if row["matrix"].text() else [],
                          "matrix_space": row["matrix_space"],
                          "root_role": row["root_role"].currentText(),
                          "root": row["root"].text().strip(),
                          "target_role": row["parent_role"].currentText(),
                          "target": row["parent"].text().strip(),
                          "position": row["position"].isChecked(),
                          "rotate": row["rotate"].isChecked(),
                          "scale": row["scale"].isChecked(),
                          "mirror": row["mirror"].isChecked()} for row in widget]
            elif kind == "create_joint_items":
                value = [{"matrix": json.loads(row["matrix"].text()) if row["matrix"].text() else [],
                          "parent_role": row["parent_role"].currentText(),
                          "parent": row["parent"].text().strip(),
                          "name": row["name"].text().strip(),
                          "mirror": row["mirror"].isChecked()} for row in widget]
            elif kind == "constraint_pairs":
                value = [
                    dict({key: row[key].text().strip() for key in ("from", "to")},
                         **{key: row[key].isChecked()
                            for key in ("translate", "rotate", "scale", "mirror", "maintain_offset") if key in row})
                    for row in widget]
            elif kind == "match_rotate_pairs":
                value = [
                    dict({key: (row[key].currentText() if key.endswith("_role")
                                else row[key].text().strip())
                          for key in ("from_role", "from", "to_role", "to")},
                         **{key: row[key].isChecked()
                            for key in ("position", "rotate", "scale", "mirror") if key in row})
                    for row in widget]
            elif kind == "rotate_pairs":
                value = [
                    dict({key: (row[key].currentText() if key.endswith("_role")
                                else row[key].text().strip())
                          for key in ("from_role", "from", "from_child_role",
                                      "from_child", "to_role", "to",
                                      "to_child_role", "to_child")},
                         mirror=row["mirror"].isChecked())
                    for row in widget]
            elif kind == "set_values":
                value = [
                    {"source": row["source"].currentText(),
                     "object": row["object"].text().strip(),
                     "attributes": [
                         {"attribute": entry["attribute"].text().strip(),
                          "value": entry["value"].text()}
                         for entry in row["attributes"]],
                     "mirror": row["mirror"].isChecked()}
                    for row in widget]
            elif kind == "bool":
                value = widget.isChecked()
            elif kind in ("script", "note"):
                value = widget.toPlainText()
            elif kind in ("int", "float"):
                value = widget.value()
            elif kind == "copy_attributes":
                value = [row["attribute"].text().strip() for row in widget]
            elif kind == "pole_vector_items":
                value = [dict({key: row[key].text().strip()
                               for key in ("start", "middle", "end", "name")},
                              source_role=row["source_role"].currentText(),
                              distance_ratio=row["distance_ratio"].value(),
                              mirror=row["mirror"].isChecked()) for row in widget]
            elif kind == "transform_items":
                value = [
                    {"source": row["source"].currentText(),
                     "object": row["object"].text().strip(),
                     "mirror": row["mirror"].isChecked(),
                     "offsets": {group: [
                         _transform_number(control.text(), "{} {}".format(group, "XYZ"[index]))
                         for index, control in enumerate(controls)]
                         for group, controls in row["offsets"].items()}}
                    for row in widget]
            elif kind == "transform9":
                value = {
                    group: [
                        _transform_number(control.text(),
                                          "{} {}".format(group, "XYZ"[index]))
                        for index, control in enumerate(controls)
                    ]
                    for group, controls in widget.items()
                }
            elif kind == "scale_target":
                role, obj, attrs = widget
                value = {
                    "role": role.currentText(),
                    "object": obj.text().strip(),
                    "attributes": {axis: field.text().strip()
                                   for axis, field in attrs.items()},
                }
            elif kind == "choice":
                value = widget.currentText()
            else:
                value = widget.text()
            values[key] = value
        if self.kind == "Group":
            values.update(self._group_source_settings())
            values.pop("old_animations_load_mode", None)
        elif self.kind == "Import":
            values = _module("Import").NormalizeSettings(values)
        if self.kind == "Bake":
            values = _module("Bake").NormalizeSettings(values)
        elif self.kind in ("SetValue", "Transform", "PoleVector", "CreateJoint", "MatchSavedMatrix"):
            values = {"items": values.get("items", [])}
        elif self.kind == "MatchRotatePair":
            values = {"pairs": values.get("pairs", [])}
        elif self.kind == "Connect":
            values = _module("Connect").NormalizeSettings(values)
        elif self.kind == "Constraint":
            values = _module("Constraint").NormalizeSettings(values)
        elif self.kind == "MatchTransform":
            values = {"pairs": values.get("pairs", [])}
        elif self.kind in ("MatchRotate", "MatchChain", "MatchIKToFK"):
            values = _module(self.kind).NormalizeSettings(values)
        return {"name": name, "order": self.order.value(),
                "enabled": self.enabled.isChecked() if self.enabled is not None else False,
                "group_id": record.get("group_id", ""),
                "apply_files": list(self.group_legacy_filter) if self.kind == "Group" else [],
                "data": values}


def _fit_form_to_contents():
    """Update the embedded form and Maya window height when General changes."""
    widget = UIs.get("widget")
    if widget is None:
        return
    layout = widget.layout()
    layout.invalidate()
    layout.activate()
    widget.setMinimumHeight(widget.sizeHint().height())
    widget.updateGeometry()
    top_level = widget.window()
    if top_level is not None:
        top_level.adjustSize()


def _update_filename_namespace(path_key, path):
    if UIs.get("building"):
        return
    ns_key = {"new_path": "new_namespace",
              "old_animations_path": "old_animations_namespace",
              "reference_pose_path": "reference_pose_namespace"}[path_key]
    field = UIs.get("general_fields", {}).get(ns_key)
    if field is None:
        return
    selector = UIs.get("general_mode")
    folder = (path_key == "old_animations_path" and selector is not None
              and selector.currentText() == "Folder")
    if folder:
        field.clear()
        field.setPlaceholderText("Auto: each animation filename")
    else:
        fallback = _general_defaults()[ns_key]
        field.setText(rt.filename_namespace(path, fallback))


def _animation_folder_key(path):
    return os.path.normcase(os.path.abspath(os.path.expanduser(path))) if path else ""


def _manual_load_asset(path, namespace, prefer_reference, animation=False):
    """Load one configured asset into the current scene, outside Batch."""
    path = str(path or "").strip()
    if not path:
        raise ValueError("Choose an asset file first.")
    namespace = str(namespace or "").strip() or rt.filename_namespace(path, "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", namespace):
        raise ValueError("Invalid Retarget namespace: " + namespace)
    if namespace == rt.CLIP_NS:
        raise ValueError("Namespace reserved for clips: " + namespace)
    loader = rt.load_animation_asset if animation else rt.load_asset
    loader(path, namespace, prefer_reference=prefer_reference)
    _status("{} complete: {} | {}".format(
        "Reference" if prefer_reference else "Import", namespace, path))


def _manual_load_general(path_key, namespace_key, prefer_reference):
    def work():
        fields = UIs["general_fields"]
        return _manual_load_asset(fields[path_key].text(),
                                  fields[namespace_key].text(),
                                  prefer_reference, animation=(path_key == "old_animations_path"))
    return _run_exclusive(work)


def _manual_asset_buttons(callback, object_prefix):
    row = QtWidgets.QHBoxLayout()
    for label, as_reference in (("Import", False), ("Reference", True)):
        button = QtWidgets.QPushButton(label)
        button.setObjectName(object_prefix + label)
        button.setToolTip(
            label + " the selected file into its configured namespace in the "
            "current scene. Does not run Retarget or change Load As.")
        button.clicked.connect(
            lambda checked=False, ref=as_reference: callback(ref))
        row.addWidget(button, 1)
    return row


def _reset_fbx_import(*_):
    """Reset Maya's FBX import preset on demand, without loading a scene."""
    def work():
        rt.reset_fbx_import(quiet=True)
        _status("FBX Import Settings reset; File Content=Add.")
    return _run_exclusive(work)


def _build_general_form(parent):
    """Create scene-level fields above the scrollable module list."""
    section = QtWidgets.QGroupBox("General Settings")
    section.setObjectName("RetargetGeneralSettings")
    section_layout = QtWidgets.QVBoxLayout(section)
    section_layout.setContentsMargins(9, 11, 9, 9)
    section_layout.setSpacing(7)
    UIs["general_fields"] = {}
    UIs["general_load_modes"] = {}

    groups = (
        ("New Rig", (
            ("New Rig (.ma / .mb / .fbx)", "new_path", "file"),
            ("New Rig Namespace", "new_namespace", "namespace"),
            ("Load As", "new_load_mode", "load_mode"))),
        ("Reference Pose", (
            ("Reference Pose (.ma / .mb / .fbx)", "reference_pose_path",
             "file"),
            ("Reference Pose Namespace", "reference_pose_namespace", "namespace"),
            ("Load As", "reference_pose_load_mode", "load_mode"))),
        ("Output", (
            ("Output Folder", "output_folder", "folder"),)),
    )
    for title, descriptors in groups:
        if title == "Output":
            # Keep Output Folder without a separate Output heading.
            group = QtWidgets.QWidget()
            layout = QtWidgets.QVBoxLayout(group)
            layout.setContentsMargins(10, 4, 10, 4)
        else:
            group = QtWidgets.QFrame()
            group.setFrameShape(QtWidgets.QFrame.StyledPanel)
            layout = QtWidgets.QVBoxLayout(group)
            layout.setContentsMargins(10, 8, 10, 8)
        group.setObjectName("RetargetGeneral_" + title.replace(" ", ""))
        layout.setSpacing(5)
        for label, key, kind in descriptors:
            if kind == "load_mode":
                line = QtWidgets.QHBoxLayout()
                line.addWidget(QtWidgets.QLabel(label))
                load_mode = QtWidgets.QComboBox()
                load_mode.addItems(["Import", "Reference"])
                load_mode.currentIndexChanged.connect(_queue_save)
                line.addWidget(load_mode, 1)
                UIs["general_load_modes"][key] = load_mode
                layout.addLayout(line)
                continue
            layout.addWidget(QtWidgets.QLabel(label))
            line = QtWidgets.QHBoxLayout()
            field = QtWidgets.QLineEdit()
            if kind == "namespace":
                field.setPlaceholderText("Auto: filename")
            if key in ("new_path", "old_animations_path", "reference_pose_path"):
                field.textChanged.connect(
                    lambda value, path_key=key: _update_filename_namespace(path_key, value))
            field.setMinimumWidth(0)
            field.textChanged.connect(_queue_save)
            line.addWidget(field, 1)
            if kind in ("file", "folder", "animation_source"):
                button = QtWidgets.QPushButton("Browse")
                button.setFixedWidth(62)
                button.clicked.connect(
                    lambda checked=False, editor=field, source=kind:
                    _safe(lambda: _browse_path(editor, source)))
                line.addWidget(button)
            layout.addLayout(line)
            UIs["general_fields"][key] = field
        if title in ("New Rig", "Reference Pose"):
            prefix = "new" if title == "New Rig" else "reference_pose"
            layout.addLayout(_manual_asset_buttons(
                lambda ref, p=prefix: _manual_load_general(
                    p + "_path", p + "_namespace", ref),
                "RetargetManual" + title.replace(" ", "")))
        section_layout.addWidget(group)
    reset_import = QtWidgets.QPushButton("Reset FBX Import")
    reset_import.setObjectName("RetargetResetFBXImport")
    reset_import.setToolTip(
        "Reset Maya's FBX import settings to defaults and set File Content to Add. "
        "Does not load assets or change Retarget JSON.")
    reset_import.clicked.connect(_reset_fbx_import)
    section_layout.addWidget(reset_import)
    parent.addWidget(section)
    _set_general_form()
    return section


def _root_general_from_form():
    values = {key: widget.text().strip()
              for key, widget in UIs.get("general_fields", {}).items()}
    values.update({key: widget.currentText()
                   for key, widget in UIs.get("general_load_modes", {}).items()})
    return _root_general(values)


def _live_group(identifier):
    group = _get_step(identifier)
    if group is None or group["kind"] != "Group":
        return None
    card = UIs.get("cards", {}).get(identifier)
    return dict(group, data=dict(group["data"], **card._group_source_settings())) if card else group


def _general_from_form(group_id=None):
    """For object pickers, use the active/selected group's animation namespace."""
    group = _live_group(group_id or _STATE.get("context", {}).get("animation_group_id"))
    if group is None:
        groups = [_live_group(item["id"]) for item in _STATE["steps"] if item["kind"] == "Group"]
        group = next((item for item in groups if item and item["data"].get("old_animations_path")), None)
    return _group_general(_root_general_from_form(), group)


def _set_general_form():
    general = _root_general(_STATE.get("general"))
    prior = UIs.get("building", False)
    UIs["building"] = True
    try:
        for key, widget in UIs.get("general_fields", {}).items():
            widget.setText(str(general.get(key) or ""))
        for key, widget in UIs.get("general_load_modes", {}).items():
            widget.setCurrentText(general[key])
    finally:
        UIs["building"] = prior


def _rebuild_cards(focus=None):
    """Stack modules vertically; each expanded module owns its own columns."""
    area = UIs.get("cards_layout")
    if area is None:
        return
    UIs["building"] = True
    try:
        while area.count():
            child = area.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        UIs["cards"] = {}
        if focus is not None:
            _STATE.setdefault("expanded", {})[focus] = True
        for record in _sorted_steps():
            card = RetargetCard(record, UIs["cards_container"])
            UIs["cards"][record["id"]] = card
            area.addWidget(card)
        area.addStretch(1)
    finally:
        UIs["building"] = False
    _refresh_group_cards()


def _collect_card_orders():
    """Read only order fields; leave all other unsaved edits in their widgets."""
    cards = UIs.get("cards", {})
    for record in _STATE["steps"]:
        card = cards.get(record["id"])
        if card is not None:
            record["order"] = card.order.value()


def _refresh_group_cards():
    cards = UIs.get("cards", {})
    steps = _sorted_steps()
    for record in steps:
        card = cards.get(record["id"])
        if card is None:
            continue
        group = record.get("group_id") or ""
        card.setContentsMargins(20 if group else 0, 0, 0, 0)
        card.setVisible(not group or _STATE.get("expanded", {}).get(group, False))
        siblings = [item for item in steps if (item.get("group_id") or "") == group]
        index = siblings.index(record)
        card.up.setEnabled(index > 0)
        card.down.setEnabled(index < len(siblings) - 1)


def _sync_card_order():
    """Move existing cards and keep their unsaved widgets intact."""
    area = UIs.get("cards_layout")
    if area is None:
        return
    cards = UIs.get("cards", {})
    steps = _sorted_steps()
    container = UIs["cards_container"]
    was_building = UIs.get("building", False)
    updates = container.updatesEnabled()
    UIs["building"] = True
    container.setUpdatesEnabled(False)
    try:
        for index, record in enumerate(steps):
            card = cards[record["id"]]
            if area.indexOf(card) != index:
                if area.indexOf(card) >= 0:
                    area.removeWidget(card)
                area.insertWidget(index, card)
            record["order"] = (index + 1) * 10
            blocked = card.order.blockSignals(True)
            try:
                card.order.setValue(record["order"])
            finally:
                card.order.blockSignals(blocked)
            card.up.setEnabled(index > 0)
            card.down.setEnabled(index < len(steps) - 1)
        if any(record.get("kind") == "Group" for record in steps):
            _refresh_group_cards()
        else:
            for card in cards.values():
                if hasattr(card, "setContentsMargins"):
                    card.setContentsMargins(0, 0, 0, 0)
                    card.show()
    finally:
        container.setUpdatesEnabled(updates)
        UIs["building"] = was_building


def _move_step(identifier, direction):
    def work():
        _collect_card_orders()
        steps = _sorted_steps()
        record = _get_step(identifier)
        group = record.get("group_id") or ""
        siblings = [item for item in steps if (item.get("group_id") or "") == group]
        index = siblings.index(record)
        target = index + int(direction)
        if target < 0 or target >= len(siblings):
            return
        other = siblings[target]
        slot = steps.index(other)
        if direction > 0:
            slot += 1
            while slot < len(steps) and steps[slot].get("group_id") == other["id"]:
                slot += 1
        _drop_step(identifier, slot, group)
    return _safe(work)


def _drop_step(identifier, slot, group_id=None):
    """Move an entire group block, or one module between sibling lists."""
    _collect_card_orders()
    steps = _sorted_steps()
    record = _get_step(identifier)
    if record is None:
        return
    old_group = record.get("group_id") or ""
    group = old_group if group_id is None else group_id
    if record.get("kind") == "Group":
        group = ""
    if group:
        owner = _get_step(group)
        if owner is None or owner.get("kind") != "Group":
            return
    moving = [record] + [item for item in steps if item.get("group_id") == identifier]
    slot = max(0, min(int(slot), len(steps)))
    target = slot - sum(item in moving for item in steps[:slot])
    rest = [item for item in steps if item not in moving]
    if group:
        first = rest.index(_get_step(group)) + 1
        last = first
        while last < len(rest) and rest[last].get("group_id") == group:
            last += 1
        target = max(first, min(target, last))
    elif target < len(rest) and rest[target].get("group_id"):
        # A root card never splits a group block.
        owner = _get_step(rest[target]["group_id"])
        target = rest.index(owner)
    new_order = rest[:target] + moving + rest[target:]
    if new_order == steps and old_group == group:
        return
    record["group_id"] = group
    if group:
        _STATE.setdefault("expanded", {})[group] = True
        card = UIs.get("cards", {}).get(group)
        if card is not None:
            card.expand.setChecked(True)
    for number, item in enumerate(new_order, 1):
        item["order"] = number * 10
    _STATE["dirty"] = True
    _sync_card_order()
    _status("Module/group moved. Click Save to keep it.")

def _apply_manual_order():
    if UIs.get("building"):
        return
    _collect_card_orders()
    _sync_card_order()
    _STATE["dirty"] = True
    _status("Order changed. Click Save to keep it.")


def _delete_step(identifier):
    def work():
        step = _get_step(identifier)
        if step is None:
            return
        _save_editor(write=False)
        if step["kind"] == "Group":
            for child in _STATE["steps"]:
                if child.get("group_id") == identifier:
                    child["group_id"] = ""
        _STATE["steps"].remove(step)
        _STATE.get("expanded", {}).pop(identifier, None)
        if _default_path() and not _STATE.get("folder_profile"):
            # Deleting is an explicit persistent action. Update the manifest
            # and module JSON now; the last instance removes its JSON file.
            _write_profile()
            message = "Deleted module and saved JSON data: " + step["name"]
        else:
            _STATE["dirty"] = True
            message = "Removed module from form: " + step["name"]
            if _STATE.get("folder_profile"):
                message += ". Click Save to keep changes beside the current scene."
        _rebuild_cards()
        _status(message)
    return _safe(work)


def _append_card(record):
    """Build only the newly added module, retaining all existing cards."""
    area = UIs.get("cards_layout")
    if area is None:
        return
    identifier = record["id"]
    was_building = UIs.get("building", False)
    UIs["building"] = True
    try:
        _STATE.setdefault("expanded", {})[identifier] = True
        card = RetargetCard(record, UIs["cards_container"])
        UIs["cards"][identifier] = card
        area.insertWidget(max(0, area.count() - 1), card)
    finally:
        UIs["building"] = was_building
    _sync_card_order()


def _add_step(*args):
    def work():
        _collect_card_orders()
        kind = UIs["step_type"].currentData()
        record = _new_step(kind, max(
            (s["order"] for s in _STATE["steps"]), default=0) + 10)
        _STATE["steps"].append(record)
        _STATE["dirty"] = True
        _append_card(record)
        _status("Added module " + record["name"] + ". Click Save to keep it.")
    return _safe(work)


def _add_group(*args):
    def work():
        _collect_card_orders()
        record = _new_step("Group", max((s["order"] for s in _STATE["steps"]), default=0) + 10)
        _STATE["steps"].append(record)
        _STATE["dirty"] = True
        _append_card(record)
        _status("Added Group. Drag modules onto its header; drag left to move them out.")
    return _safe(work)


def _reload_current_scene(*args):
    """Force-open the current scene file, discarding unsaved scene edits."""
    def work():
        scene = cmds.file(query=True, sceneName=True) or ""
        if not scene:
            raise ValueError("Current Maya scene has no file path to reopen.")
        if not os.path.isfile(scene):
            raise FileNotFoundError("Current Maya scene file not found: " + scene)
        # This is intentionally destructive: the owner explicitly requested
        # a force reload with no confirmation or modified-scene check.
        cmds.file(scene, open=True, force=True)
        _STATE["context"] = {}
        _status("Reopened current Maya scene: " + scene)
        return scene
    return _run_exclusive(lambda: _quiet_file_run(work))


def _load_profile_into_editor(path, from_folder=False):
    """Rebuild the current form only after every selected profile file is read."""
    previous = {
        key: copy.deepcopy(_STATE.get(key))
        for key in ("steps", "general", "expanded", "path", "folder_profile",
                    "context", "selected_id", "dirty")
    }
    rebuilding = False
    try:
        loaded = _read_profile(path)
        if loaded is None:
            if from_folder:
                raise FileNotFoundError("Retarget.json not found: " + path)
            _status("No RetargetData found beside the current Maya scene.")
            return None
        loaded = _migrate_animation_source(loaded)
        _STATE.update({"steps": loaded, "path": path,
                       "folder_profile": path if from_folder else "",
                       "context": {}, "selected_id": None, "dirty": False,
                       "expanded": {step["id"]: step["kind"] == "Group"
                                    for step in loaded}})
        rebuilding = True
        _set_general_form()
        _rebuild_cards()
    except Exception:
        # Reading can temporarily set general/expanded. Do not rebuild or
        # discard live unsaved widgets when the file read itself failed.
        _STATE.update(previous)
        if rebuilding:
            _set_general_form()
            _rebuild_cards()
        raise
    if from_folder:
        _status("Loaded RetargetData from folder: " + path +
                " | Run uses this folder; Save writes beside the current scene.")
    else:
        _status("Loaded RetargetData: " + path)
    return path


def _load_all(*args):
    """Load RetargetData next to the current Maya scene."""
    return _safe(lambda: _load_profile_into_editor(_default_path()))


def _load_from_folder(*args):
    """Choose a Retarget project without opening or modifying Maya's scene."""
    def work():
        current = _active_profile_path()
        initial = os.path.dirname(current) if current else ""
        if not os.path.isdir(initial):
            initial = os.path.dirname(initial)
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            UIs.get("widget"), "Load Retarget From Folder", initial)
        if not folder:
            return None
        return _load_profile_into_editor(_folder_profile_path(folder), from_folder=True)
    return _safe(work)


def _collect_editor_snapshot():
    """Collect all live cards exactly once without changing saved _STATE."""
    # Commit a typed spin-box text edit still in progress when Save is pressed.
    focused = QtWidgets.QApplication.focusWidget()
    while focused is not None:
        if isinstance(focused, QtWidgets.QAbstractSpinBox):
            focused.interpretText()
            break
        focused = focused.parentWidget()

    records = copy.deepcopy(_STATE["steps"])
    by_id = {record["id"]: record for record in records}
    if len(by_id) != len(records):
        raise ValueError("Duplicate Retarget module ID in the editor.")
    cards = UIs.get("cards", {})
    if "cards" not in UIs or set(cards) != set(by_id):
        raise ValueError(
            "Retarget UI cards and module records are out of sync. "
            "Reload Retarget before saving.")
    for identifier, card in list(cards.items()):
        if identifier not in by_id:
            raise ValueError("Unknown Retarget module card: " + identifier)
        # Read each module once, including hidden/collapsed card widgets.
        settings = card.settings()
        if not isinstance(settings, dict) or not isinstance(
                settings.get("data"), dict):
            raise ValueError("Invalid Retarget card data: " + identifier)
        by_id[identifier].update(settings)

    general = _root_general_from_form()
    _general_context(general, {})  # Validate rig/pose without importing anything.
    for record in records:
        if record["kind"] == "Group":
            _general_context(_group_general(general, record), {})
    snapshot = {
        "steps": records,
        "general": general,
        "expanded": copy.deepcopy(_STATE.get("expanded", {})),
    }
    # Detect unsupported values before changing any JSON files.
    json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    return snapshot


def _verify_saved_profile(path, snapshot):
    """Compare persisted JSON with the exact in-memory UI snapshot."""
    with open(path, "r", encoding="utf-8") as stream:
        saved = json.load(stream)
    steps = snapshot["steps"]
    expected_manifest = [
        {"id": item["id"], "kind": item["kind"],
         "name": item["name"], "order": int(item["order"]),
         "enabled": bool(item["enabled"]), "group_id": str(item.get("group_id") or ""),
         "apply_files": list(item.get("apply_files") or []) if item["kind"] == "Group" else []}
        for item in steps
    ]
    expected_expanded = {
        item["id"]: bool(snapshot.get("expanded", {}).get(
            item["id"], item["kind"] == "Scale"))
        for item in steps
    }
    if (saved.get("version") != 7 or
            saved.get("steps") != expected_manifest or
            saved.get("general") != _root_general(snapshot["general"]) or
            saved.get("expanded") != expected_expanded):
        raise ValueError("Retarget.json does not match saved form settings.")

    folder = os.path.dirname(path)
    for item in steps:
        instance = _instance_data_path(folder, item["kind"], item["id"])
        with open(instance, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        expected = {"version": 3, "id": item["id"],
                    "kind": item["kind"], "data": item["data"]}
        if data != expected:
            raise ValueError("Saved module data mismatch: " + instance)


def _save_all(*args):
    """Single main Save for all cards, general settings and order."""
    def work():
        snapshot = _collect_editor_snapshot()
        path = _write_profile(snapshot, verify=_verify_saved_profile)
        _STATE.update({
            "steps": snapshot["steps"],
            "general": snapshot["general"],
            "expanded": snapshot["expanded"],
            "path": path,
            "folder_profile": "",
            "dirty": False,
        })
        # Editing Name/Order/Enabled must update the card header immediately,
        # without reconstructing every Qt widget and losing edit focus.
        for item in snapshot["steps"]:
            card = UIs.get("cards", {}).get(item["id"])
            if card is not None:
                card.refresh_title(item)
        _status("Saved and verified Retarget form and modules: " + path)
        return path
    return _safe(work)


def _validate_sequence(batch, records=None, clip=None):
    """Validate the execution sequence sorted by each module's saved order."""
    ordered = (_sorted_steps() if records is None else
               sorted(records, key=lambda item: int(item["order"])))
    steps = [step for step in ordered if step.get("enabled") and step["kind"] not in ("Note", "Group")
             and (clip is None or _applies_to_clip(step, clip))]
    seen = set()
    for item in steps:
        kind = item["kind"]
        if kind in ("Scale", "Rotate") and (
                "Mapping" in seen or "Animation" in seen):
            raise ValueError(kind + " must run before Mapping / Animation.")
        if "Save" in seen:
            raise ValueError("Save Retarget must be the last enabled step.")
        seen.add(kind)
    # The runner loads rig/pose; animation import is an explicit module.
    return steps


def _saved_execution_steps(batch):
    """Sort using Retarget.json alone; defer instance JSON until needed."""
    manifest = _read_manifest(_active_profile_path())
    if manifest is None:
        raise ValueError(
            "No saved RetargetData at the active path. Click Save on the "
            "Retarget form before running.")
    steps = _execution_records(manifest)
    _status("Retarget.json candidate run order: " + " -> ".join(
        "{}({})".format(item["kind"], item["order"]) for item in steps))
    return steps


def _run_step(item, context):
    if item["kind"] in ("Note", "Group"):
        return None
    if item.get("apply_files"):
        clip = context.get("animation_path_override") or context.get("animation_path")
        if not clip and context.get("old_animations_mode") == "File":
            clip = context.get("old_animations_path")
        if not clip and item["kind"] in ("Import", "Animation"):
            clips = rt.selected_animation_files(context.get("old_animations_path") or "",
                                                context.get("old_animations_excluded", []))
            if not clips:
                raise ValueError("No animation files are checked.")
            clip = clips[0]
        if not _applies_to_clip(item, clip):
            _status("Skip {}: {}".format(item["name"], _animation_filename(clip) or "No active animation file; load an animation first"))
            return None
    result = _module(item["kind"]).Run(copy.deepcopy(item["data"]), context)
    _status("{} [{}]: {}".format(item["name"], item["id"][:8], result))
    return result


def _load_retarget_assets(general, clip, context):
    """Load rig, optional bind pose and clip with either RetargetV2 engine.

    Some installed Maya machines still import an older NLTA_RetargetV2
    which has load_asset() but not load_retarget_assets().  Reuse the new
    engine helper when present; otherwise perform the same three imports
    with the existing load_asset() API.
    """
    loader = getattr(rt, "load_retarget_assets", None)
    if callable(loader):
        return loader(general, clip, context)

    load_asset = getattr(rt, "load_asset", None)
    if not callable(load_asset):
        raise RuntimeError(
            "NLTA_RetargetV2 is missing load_asset(). Update the engine "
            "at: {}".format(getattr(rt, "__file__", "<unknown>")))

    target_ns = str(general["new_namespace"]).strip(":")
    clip_ns = str(general["old_animations_namespace"]).strip(":")
    pose_ns = str(general["reference_pose_namespace"]).strip(":")
    pose_path = str(general.get("reference_pose_path") or "").strip()

    load_asset(general["new_path"], target_ns,
               prefer_reference=general.get("new_load_mode") == "Reference")
    if pose_path:
        load_asset(pose_path, pose_ns,
                   prefer_reference=general.get("reference_pose_load_mode") == "Reference")
    animation_loader = getattr(rt, "load_animation_asset", load_asset)
    animation_loader(clip, clip_ns,
                     prefer_reference=general.get("old_animations_load_mode") == "Reference")

    context.update({
        "source_namespace": pose_ns if pose_path else clip_ns,
        "target_namespace": target_ns,
        "source_namespace_animation": clip_ns,
        "animation_path": clip,
        "animation_loaded": True,
        "new_rig_loaded": True,
        "reference_pose_loaded": bool(pose_path),
        "references_loaded": True,
    })
    return {
        "new_rig": target_ns,
        "reference_pose": pose_ns if pose_path else None,
        "animation": clip_ns,
        "animation_path": clip,
    }


def _import_assets_with_fbx_mode(general, clip, context):
    """Force FBX File Content=Add so pose/clip objects get new namespaces.

    Maya may retain FBX import mode 'merge' / 'exmerge' from an earlier UI
    import, which updates existing animation and produces no new transform
    nodes. Restore the exact previous mode, including if an import fails.
    """
    paths = (general.get("new_path", ""),
             general.get("reference_pose_path", ""), clip)
    if not any(os.path.splitext(str(path))[1].lower() == ".fbx"
               for path in paths):
        return _load_retarget_assets(general, clip, context)

    if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
        cmds.loadPlugin("fbxmaya", quiet=True)
    previous = str(mel.eval("FBXImportMode -q;")).strip().lower()
    mel.eval('FBXImportMode -v "add";')
    try:
        return _load_retarget_assets(general, clip, context)
    finally:
        if previous in ("add", "merge", "exmerge"):
            mel.eval('FBXImportMode -v "{}";'.format(previous))


def _process_clip(general, clip, steps):
    """Process one clip inside the Maya scene that is already open."""
    steps = _validate_sequence(True, steps, clip=clip)
    general = _effective_general(general, clip)
    context = _general_context(
        general, {"batch": True, "animation_path_override": clip,
                  "pre_bake": True})
    _status("Loading rig and REF: " + str(clip))
    _load_setup_assets(general, context)
    context.update(animation_path=clip,
                   source_namespace_animation=context["reference_namespaces"]["old_animations"])

    # Alignment stages need a unique top-level controller in the new rig.
    if any(item["kind"] == "Rotate" or
           (item["kind"] == "Scale" and (
               "scale_target" not in (item.get("data") or {}) or
               (item.get("data") or {}).get("legacy_root_scale")))
           for item in steps):
        # Only older Set Scale configurations require auto-detected roots.
        context["target_root"] = rt.auto_root(context["target_namespace"])

    for item in steps:
        _run_step(item, context)
    if any(item["kind"] == "Save" for item in steps):
        if not context.get("output_path"):
            raise ValueError("Save Retarget did not create an output.")
    return context.get("output_path")


def _quiet_file_run(action):
    """Run without file prompts or noisy Maya warnings; keep real errors.

    Both Maya file prompt state and Script Editor warning suppression are
    global settings, so they must be restored after every Retarget run.
    """
    previous_prompt = bool(cmds.file(query=True, prompt=True))
    cmds.file(prompt=False)
    info = getattr(cmds, "scriptEditorInfo", None)
    previous_warnings = None
    try:
        if callable(info):
            try:
                previous_warnings = bool(
                    info(query=True, suppressWarnings=True))
                info(suppressWarnings=True)
            except (RuntimeError, TypeError):
                # Older/headless Maya builds may lack this Script Editor API.
                previous_warnings = None
        return action()
    finally:
        try:
            if previous_warnings is not None:
                info(suppressWarnings=previous_warnings)
        finally:
            cmds.file(prompt=previous_prompt)


def _current_scene_objects():
    """Return user DAG objects, ignoring Maya's four built-in cameras."""
    roots = cmds.ls(assemblies=True, long=True) or []
    default_cameras = {"persp", "top", "front", "side"}
    return [node for node in roots
            if str(node).split("|")[-1] not in default_cameras]


def _confirm_scene_objects(objects):
    """Warn only when the current scene already contains user objects."""
    if not objects:
        return True
    sample = ", ".join(str(node) for node in objects[:5])
    if len(objects) > 5:
        sample += ", ..."
    answer = cmds.confirmDialog(
        title="Retarget - Scene Contains Objects",
        message=("The current Maya scene already contains {} object(s):\n"
                 "{}\n\nRun Retarget using this scene anyway? "
                 "Existing objects will remain in the scene.").format(
                     len(objects), sample),
        button=["Continue", "Cancel"], defaultButton="Cancel",
        cancelButton="Cancel", dismissString="Cancel")
    return answer == "Continue"


def _scene_template(original, needed):
    """Find a reusable scene base; snapshot modified/unnamed scenes if needed.

    The snapshot is an export, not an opened new scene. It preserves the
    current Maya scene, including unsaved edits, for folder processing.
    """
    if not needed:
        return "", None
    # The original file may have been authored by a newer Maya version.
    # Always capture the scene actually in memory in this Maya version, even
    # if it is marked unmodified. Never reopen the foreign-version file as
    # the batch rollback or clip base.
    temporary = tempfile.TemporaryDirectory(prefix="nlta_retarget_")
    template = os.path.join(temporary.name, "current_scene.mb")
    try:
        cmds.file(template, exportAll=True, type="mayaBinary", force=True,
                  preserveReferences=True)
    except Exception:
        temporary.cleanup()
        raise
    if not os.path.isfile(template):
        temporary.cleanup()
        raise RuntimeError("Unable to snapshot the current Maya scene.")
    return template, temporary


def _open_scene_template(template, original):
    """Reopen the exact original scene state, even from a temporary snapshot."""
    cmds.file(template, open=True, force=True)
    if template != original:
        # A temporary snapshot must not become the user's scene filename.
        cmds.file(rename=original if original else "untitled")


def _copy_context(value):
    # Maya API rotation values are not necessarily deepcopy/pickle compatible.
    if isinstance(value, dict):
        return {key: _copy_context(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_context(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_copy_context(item) for item in value)
    return value


def _load_setup_assets(general, context):
    """Load rig and optional reference pose exactly once before any modules."""
    rt.load_asset(general["new_path"], context["target_namespace"],
                  prefer_reference=general.get("new_load_mode") == "Reference")
    pose = str(general.get("reference_pose_path") or "").strip()
    if pose:
        rt.load_asset(pose, context["reference_pose_namespace"],
                      prefer_reference=general.get("reference_pose_load_mode") == "Reference")
        context["source_namespace"] = context["reference_pose_namespace"]
    context.update(new_rig_loaded=True, reference_pose_loaded=bool(pose),
                   references_loaded=True, animation_loaded=False)


def _prepare_target_root(steps, context):
    if any(item["kind"] == "Rotate" or
           (item["kind"] == "Scale" and (
               "scale_target" not in (item.get("data") or {}) or
               (item.get("data") or {}).get("legacy_root_scale")))
           for item in steps):
        context["target_root"] = rt.auto_root(context["target_namespace"])


def _run_animation_group(group, children, general, context, clips, keep_last=False):
    """Each checked clip starts from the same scene/context at group entry."""
    settings = _group_general(general, group)
    plans = [_validate_sequence(True, children, clip=clip) for clip in clips]
    original = cmds.file(query=True, sceneName=True) or ""
    snapshot, temporary = _scene_template(original, needed=True)
    baseline = _copy_context(context)
    results = []
    success = False
    try:
        for index, (clip, plan) in enumerate(zip(clips, plans)):
            if index:
                _open_scene_template(snapshot, original)
            local = _copy_context(baseline)
            local["animation_path_override"] = clip
            _general_context(settings, local)
            local.update(animation_group_id=group["id"], animation_path=clip,
                         source_namespace_animation=local["reference_namespaces"]["old_animations"],
                         source_namespace=(local["reference_pose_namespace"]
                                           if local.get("reference_pose_loaded")
                                           else local["reference_namespaces"]["old_animations"]),
                         animation_loaded=False, references_loaded=True)
            local.pop("output_path", None)
            local.pop("baked", None)
            local.pop("imported_animation_path", None)
            _status("{} | Clip {}/{}: {}".format(group["name"], index + 1, len(clips), clip))
            _prepare_target_root(plan, local)
            for child in plan:
                _run_step(child, local)
            if any(child["kind"] == "Save" for child in plan) and not local.get("output_path"):
                raise ValueError("Save Retarget did not create an output.")
            results.append(local.get("output_path") or clip)
        success = True
        if keep_last:
            context.clear()
            context.update(local)
        return results
    finally:
        try:
            if not success or not keep_last:
                _open_scene_template(snapshot, original)
                context.clear()
                context.update(baseline)
        finally:
            if temporary is not None:
                temporary.cleanup()


def _run_retarget(*args):
    """Execute root stages once, and each animation group as its own loop."""
    def work():
        profile_path = _active_profile_path()
        manifest = _read_manifest(profile_path)
        if manifest is None:
            raise ValueError("No saved RetargetData at the active path. Load a folder or click Save before Run Retarget.")
        records = _migrate_animation_source(_validate_entries([
            _read_instance(item, profile_path) for item in manifest]))
        general = _root_general(_STATE["general"])
        context = _general_context(general, {"batch": True, "pre_bake": True})
        rt.ensure_file(general["new_path"])
        pose = general.get("reference_pose_path")
        if pose:
            rt.ensure_file(pose)

        stages = []
        save_enabled = False
        output_enabled = bool(context.get("output_folder"))
        # Report the saved plan, including muted cards, so a skipped animation
        # group cannot be mistaken for a failed FBX import.
        _status("Execution plan (saved profile): " + profile_path)
        for record in records:
            owner = next((group for group in records
                          if group["id"] == record.get("group_id")), None)
            location = ("Group " + owner["name"] if owner else "Root")
            state = ("MUTED" if not record.get("enabled") else
                     "SKIP (parent muted)" if owner and not owner.get("enabled")
                     else "SKIP (no Output Folder)" if record["kind"] == "Save" and not output_enabled
                     else "ENABLED")
            _status("PLAN {} | {} | {} [{}]".format(
                state, location, record["name"], record["id"][:8]))
        for item in records:
            if item.get("group_id") or not item.get("enabled") or item["kind"] == "Note":
                continue
            if item["kind"] != "Group":
                if item["kind"] == "Save" and not output_enabled:
                    continue
                stages.append((item, None, None))
                save_enabled |= item["kind"] == "Save"
                continue
            # Module order and source path are saved; live checkboxes for the
            # same folder can be changed without rewriting the profile.
            live = _live_group(item["id"])
            if live:
                saved_data, live_data = item["data"], live["data"]
                if (saved_data.get("old_animations_mode") != live_data.get("old_animations_mode")
                    or _animation_folder_key(saved_data.get("old_animations_path", "")) !=
                       _animation_folder_key(live_data.get("old_animations_path", ""))):
                    raise ValueError("Save the changed animation source in Group " + item["name"])
                item = dict(item, data=dict(saved_data,
                            old_animations_excluded=live_data.get("old_animations_excluded", [])))
            children = [child for child in records if child.get("group_id") == item["id"]
                        and child.get("enabled")]
            if not output_enabled:
                original_children = children
                children = [child for child in children if child["kind"] != "Save"]
                if original_children and not children:
                    _status("Skip Group {}: no executable modules without Output Folder.".format(item["name"]))
                    continue
            clips = _group_clips(item)
            _status("PLAN Group {} | source={} | clips={} | enabled modules={}".format(
                item["name"], item["data"].get("old_animations_path") or "(empty)",
                len(clips) if clips is not None else "no loop",
                ", ".join(child["name"] for child in children) or "(none)"))
            if clips is not None:
                if not clips:
                    _status("Skip Group {}: no checked animations".format(item["name"]))
                    continue
                for clip in clips:
                    _general_context(_group_general(general, item),
                                     {"animation_path_override": clip})
                    _validate_sequence(True, children, clip=clip)
                save_enabled |= any(child["kind"] == "Save" for child in children)
            else:
                _validate_sequence(True, children)
                save_enabled |= any(child["kind"] == "Save" for child in children)
            stages.append((item, children, clips))
        if not stages:
            _status("No enabled Retarget stages or checked animations.")
            return []
        # Validate explicit animation imports before touching the Maya scene.
        for item, children, clips in stages:
            for step in children if children is not None else [item]:
                if step["kind"] != "Import" or not step.get("enabled"):
                    continue
                path = str((step.get("data") or {}).get("path") or "").strip()
                if path:
                    rt.ensure_file(path)
                elif clips is None:
                    location = ("Group " + item["name"] if children is not None
                                else "Root (outside any Group)")
                    raise ValueError(
                        "{} [{}] is at {} with an empty Animation File. "
                        "Move it into a Group with an animation source, or choose a file, "
                        "then click Save. No scene assets have been loaded."
                        .format(step["name"], step["id"][:8], location))
            if clips is None and (item["kind"] == "Save" or
                    any(child["kind"] == "Save" for child in children or [])):
                raise ValueError("Move Save Retarget inside a Group with an animation source.")

        original = cmds.file(query=True, sceneName=True) or ""
        if not _confirm_scene_objects(_current_scene_objects()):
            return []
        template, temporary = _scene_template(original, needed=True)
        completed = []
        success = False
        try:
            _load_setup_assets(general, context)
            for index, (item, children, clips) in enumerate(stages):
                if children is None:
                    _prepare_target_root([item], context)
                    _run_step(item, context)
                elif clips is None:
                    _prepare_target_root(children, context)
                    for child in _validate_sequence(True, children):
                        _run_step(child, context)
                else:
                    # Intermediate groups restore their entry scene. The last
                    # no-save group leaves its last clip visible for inspection.
                    keep_last = index == len(stages) - 1 and not save_enabled
                    completed.extend(_run_animation_group(
                        item, children, general, context, clips, keep_last=keep_last))
            success = True
        finally:
            try:
                if save_enabled or not success:
                    _open_scene_template(template, original)
            finally:
                if temporary is not None:
                    temporary.cleanup()
                _STATE["context"] = {} if save_enabled or not success else context
        _status("Retarget complete: {} animation file(s) processed.".format(len(completed)))
        return completed
    return _run_exclusive(lambda: _quiet_file_run(work))


def GetPairsName(*args):
    """Compatibility helper used by older scripts."""
    item = next((step for step in _STATE["steps"]
                 if step["kind"] == "Mapping"), None)
    return [[pair["old"], pair["new"]]
            for pair in item["data"].get("pairs", [])] if item else []


def BakeAnimation(*args):
    """Compatibility helper: explicitly confirmed ordered batch."""
    return _run_retarget(*args)


def CreateUI(data):
    """Embed a responsive PySide module-card editor into the existing NLTA Form."""
    UIs.clear()
    _STATE.update({"steps": [], "path": _default_path(), "folder_profile": "", "context": {},
                   "general": _general_defaults(),
                   "expanded": {}, "selected_id": None, "dirty": False})
    loaded = _read_profile()
    if loaded is not None:
        loaded = _migrate_animation_source(loaded)
    if loaded is None:
        defaults = _default_steps()
        owner = _new_step("Group", 0)
        owner["name"] = "Old Animations"
        loaded = [owner] + [dict(item, group_id=owner["id"]) for item in defaults]
    _STATE["steps"] = loaded
    _STATE["expanded"] = {
        step["id"]: step["kind"] == "Group" for step in _STATE["steps"]
    }

    parent = data["parent"]
    name = data.get("module", "Retarget")
    if cmds.layout(name, exists=True):
        cmds.deleteUI(name)
    root = cmds.rowColumnLayout(
        name, numberOfColumns=1, adjustableColumn=1, parent=parent)
    host = cmds.columnLayout(adjustableColumn=True, parent=root)

    widget = QtWidgets.QWidget()
    widget.setObjectName("NLTA_RetargetWidget")
    widget.setMinimumWidth(1060)
    widget.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                         QtWidgets.QSizePolicy.Preferred)
    main = QtWidgets.QVBoxLayout(widget)
    main.setContentsMargins(7, 7, 7, 7)
    main.setSpacing(6)

    columns = QtWidgets.QHBoxLayout()
    columns.setSpacing(9)
    general_column = QtWidgets.QVBoxLayout()
    general_column.setContentsMargins(0, 0, 0, 0)
    _build_general_form(general_column)
    general_column.addStretch(1)
    columns.addLayout(general_column, 2)

    module_column = QtWidgets.QVBoxLayout()
    module_column.setContentsMargins(0, 0, 0, 0)
    module_column.setSpacing(6)
    picker_row = QtWidgets.QHBoxLayout()
    UIs["step_type"] = QtWidgets.QComboBox()
    for kind, filename in STEP_FILES:
        if kind != "Group":
            UIs["step_type"].addItem(_module(kind).LABEL, kind)
    # The display name is descriptive; Add uses the stable kind ID.
    picker_row.addWidget(UIs["step_type"], 1)
    add = QtWidgets.QPushButton("+ Add Module")
    add.clicked.connect(_add_step)
    picker_row.addWidget(add)
    group_button = QtWidgets.QPushButton("+ Add Group")
    group_button.clicked.connect(_add_group)
    picker_row.addWidget(group_button)
    module_column.addLayout(picker_row)

    area = QtWidgets.QScrollArea()
    area.setFixedHeight(500)
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    area.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    area.setFrameShape(QtWidgets.QFrame.NoFrame)
    cards_container = RetargetCardContainer(area)
    cards_container.setMinimumWidth(580)
    cards_layout = QtWidgets.QVBoxLayout(cards_container)
    cards_layout.setContentsMargins(1, 1, 1, 1)
    cards_layout.setSpacing(6)
    area.setWidget(cards_container)
    module_column.addWidget(area)
    columns.addLayout(module_column, 3)
    main.addLayout(columns)

    # Scene-level actions sit below both General and the module list.
    action_row = QtWidgets.QHBoxLayout()
    action_row.setSpacing(6)
    for label, function in (("Save", _save_all),
                            ("Load", _load_all),
                            ("Load From Folder", _load_from_folder),
                            ("Reload Current Scene", _reload_current_scene),
                            ("Run Retarget", _run_retarget)):
        button = QtWidgets.QPushButton(label)
        if label == "Load From Folder":
            button.setObjectName("RetargetLoadFromFolder")
            button.setToolTip(
                "Load an existing Retarget.json and all its module data from a folder. "
                "Run uses the loaded folder; Save stores the setup beside the current scene.")
        elif label == "Reload Current Scene":
            button.setObjectName("RetargetReloadCurrentScene")
            button.setToolTip(
                "Force reopen the currently named Maya scene from disk; "
                "unsaved Maya scene changes are discarded.")
        elif label == "Run Retarget":
            button.setObjectName("RetargetRun")
            button.setToolTip(
                "Run root modules once; loop checked animation files inside each Group.")
        button.clicked.connect(function)
        action_row.addWidget(
            button, 2 if label in ("Reload Current Scene",
                                   "Run Retarget") else 1)
    main.addLayout(action_row)

    startup_message = (
        "Loaded scene RetargetData: " + _STATE["path"]
        if loaded is not None else
        "No saved RetargetData for this scene. Save the Maya scene first, "
        "then use Save to store all modules.")
    UIs["status"] = QtWidgets.QLabel(startup_message)
    UIs["status"].setWordWrap(True)
    main.addWidget(UIs["status"])
    UIs.update({"widget": widget, "root": root, "host": host, "area": area,
                "cards_container": cards_container,
                "cards_layout": cards_layout, "cards": {},
                "building": True})
    _rebuild_cards()

    maya_pointer = omui.MQtUtil.findLayout(host)
    if maya_pointer is None:
        widget.deleteLater()
        raise RuntimeError("Retarget cannot find its Maya host layout.")
    qt_pointer = int(getCppPointer(widget)[0])
    omui.MQtUtil.addWidgetToMayaLayout(qt_pointer, int(maya_pointer))

    # AutoInstall owns NLTA_Form; use a wider, resizable two-column form.
    window_name = data.get("windowName") or "NLTA_Form"
    if cmds.window(window_name, exists=True):
        cmds.window(window_name, edit=True, sizeable=True,
                    resizeToFitChildren=False)
    top_level = widget.window()
    if top_level is not None:
        top_level.setMinimumWidth(1080)
        top_level.resize(max(top_level.width(), 1180), top_level.height())
    _fit_form_to_contents()
    QtCore.QTimer.singleShot(0, _fit_form_to_contents)
    return root
