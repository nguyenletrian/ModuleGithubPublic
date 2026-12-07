"""Import an independent animation at this module's position in the pipeline."""
import os

import maya.cmds as cmds
import NLTA_RetargetV2 as rt

LABEL = "Import Animation"


def DefaultSetting():
    return {"path": ""}


def NormalizeSettings(settings):
    # Old Import cards targeted REF with FBX merge options. The new card
    # always loads the Anim namespace; preserve the optional file only.
    return {"path": str((settings or {}).get("path") or "").strip()}


def Fields():
    return [("Animation File (empty = Group clip)", "path", "file")]


def _path_key(path):
    return os.path.normcase(os.path.abspath(path))


def Run(settings, context):
    data = NormalizeSettings(settings)
    loop_clip = context.get("animation_path_override")
    path = data["path"] or loop_clip or context.get("animation_path") or ""
    if not path:
        source = str(context.get("old_animations_path") or "").strip()
        if os.path.isfile(source):
            path = source
        elif os.path.isdir(source):
            clips = rt.selected_animation_files(source, context.get("old_animations_excluded", []))
            if clips:
                path = clips[0]  # Manual card Run: first checked clip.
    if not path:
        raise ValueError("Import Animation: choose a file or run inside an animation Group.")
    path = rt.ensure_file(path)
    namespaces = context.get("reference_namespaces") or {}
    namespace = str(namespaces.get("old_animations")
                    or context.get("source_namespace_animation")
                    or rt.filename_namespace(path, rt.OLD_NS)).strip(":")
    if namespace in (context.get("reference_pose_namespace"), context.get("target_namespace")):
        raise ValueError("Import Animation: Anim must use a namespace different from REF and Rig.")

    loaded_path = context.get("imported_animation_path") or (
        context.get("animation_path") if context.get("animation_loaded") else None)
    already_loaded = bool(context.get("animation_loaded") and loaded_path
                          and _path_key(loaded_path) == _path_key(path)
                          and context.get("source_namespace_animation") == namespace
                          and rt.namespace_nodes(namespace))
    if not already_loaded:
        # Maya and FBX FillTimeline may change the scene's playback range.
        # Keep the user's range and current frame, including on import failure.
        flags = ("minTime", "maxTime", "animationStartTime", "animationEndTime")
        playback = {flag: cmds.playbackOptions(q=True, **{flag: True}) for flag in flags}
        current = cmds.currentTime(q=True)
        try:
            # Never merge into or replace an existing skeleton.
            rt.load_animation_asset(path, namespace, prefer_reference=False)
        finally:
            cmds.playbackOptions(**playback)
            cmds.currentTime(current)
    nodes = rt.namespace_nodes(namespace)
    keyed = sum(bool(cmds.keyframe(node + "." + attr, q=True, kc=True))
                for node in nodes
                for attr in ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz"))
    if not keyed:
        raise RuntimeError("Import Animation: no TRS keys in " + namespace)
    context.update(animation_path=loop_clip or path, imported_animation_path=path,
                   source_namespace_animation=namespace, animation_loaded=True)
    if not context.get("reference_pose_loaded") and not rt.namespace_nodes(
            context.get("reference_pose_namespace") or ""):
        context["source_namespace"] = namespace
    return {"path": path, "namespace": namespace, "keyed_channels": keyed,
            "already_loaded": already_loaded}
