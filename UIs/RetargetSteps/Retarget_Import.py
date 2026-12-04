"""Import FBX at an explicit pipeline position, independently of Maya's dialog."""
import os
import re

import maya.cmds as cmds
import maya.mel as mel
import NLTA_RetargetV2 as rt

LABEL = "Import"

_MODES = {
    "Add": "add",
    "Add and update animation": "merge",
    "Update animation": "exmerge",
    "Update animation (keyed transforms)": "exmergekeyedxforms",
}
_RANGES = {"Maintain Original": "keep", "Override to Match Source": "override",
           "Combine to Include Source": "combine"}
_FPS = ("Maintain Original", "Override to Match Source")
_NAMESPACES = ("Merge into selected namespace", "Create new namespace")


def DefaultSetting():
    return {
        "path": "", "namespace": "",
        "file_content": "Update animation (keyed transforms)",
        "framerate": "Maintain Original",
        "animation_range": "Combine to Include Source",
        "namespace_option": "Merge into selected namespace",
        "animation": True,
    }


def Fields():
    return [
        ("FBX File (empty = current Old Animation)", "path", "file"),
        ("Namespace (empty = REF namespace)", "namespace", "text"),
        ("File Content", "file_content", "choice", list(_MODES)),
        ("Framerate Import", "framerate", "choice", _FPS),
        ("Animation Range", "animation_range", "choice", list(_RANGES)),
        ("Namespace Options", "namespace_option", "choice", _NAMESPACES),
        ("Animation", "animation", "bool"),
    ]


def _key_state(nodes):
    """Compare actual transform channel keys, not merely the returned new nodes."""
    result = {}
    for node in nodes:
        for attr in ("tx", "ty", "tz", "rx", "ry", "rz", "sx", "sy", "sz"):
            plug = node + "." + attr
            times = cmds.keyframe(plug, q=True, timeChange=True) or []
            if times:
                values = cmds.keyframe(plug, q=True, valueChange=True) or []
                result[plug] = (tuple(times), tuple(values))
    return result


def Run(settings, context):
    data = dict(DefaultSetting(), **settings)
    path = str(data["path"] or context.get("animation_path_override")
               or context.get("animation_path") or "").strip()
    if not path:
        source = str(context.get("old_animations_path") or "").strip()
        if os.path.isfile(source):
            path = source
    if not os.path.isfile(path) or not path.lower().endswith(".fbx"):
        raise ValueError("Import: choose an existing FBX file or an active FBX clip.")
    namespace = str(data["namespace"] or context.get("reference_pose_namespace")
                    or "").strip().strip(":")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", namespace):
        raise ValueError("Import: enter a valid target namespace.")
    mode = _MODES[data["file_content"]]
    time_range = _RANGES[data["animation_range"]]
    if data["framerate"] not in _FPS or data["namespace_option"] not in _NAMESPACES:
        raise ValueError("Import: invalid playback or namespace option.")
    merge = data["namespace_option"] == _NAMESPACES[0]
    update_only = mode in ("exmerge", "exmergekeyedxforms")
    exists = cmds.namespace(exists=":" + namespace)
    before = rt.namespace_nodes(namespace)
    if update_only and (not merge or not exists or not before):
        raise ValueError("Update animation requires an existing namespace with transforms "
                         "and Merge into selected namespace.")
    if not merge and exists:
        raise ValueError("Import: namespace already exists: " + namespace)
    if update_only and not data["animation"]:
        raise ValueError("Import: enable Animation for Update animation.")
    before_keys = _key_state(before) if update_only else {}
    before_ids = set(cmds.ls(dag=True, uuid=True, type="transform") or [])
    before_ids.update(cmds.ls(dag=True, uuid=True, type="joint") or [])
    rt.reset_fbx_import(quiet=True)
    fps = data["framerate"] == _FPS[1]
    try:
        mel.eval('FBXImportMode -v "{}";'.format(mode))
        actual = str(mel.eval("FBXImportMode -q;")).strip().lower()
        if actual != mode:
            raise RuntimeError("FBX plugin did not accept import mode: " + mode)
        mel.eval("FBXProperty Import|IncludeGrp|Animation -v {};".format(
            "true" if data["animation"] else "false"))
        mel.eval("FBXImportSetMayaFrameRate -v {};".format("true" if fps else "false"))
        # Let Maya's file command implement Keep / Override / Combine.
        mel.eval("FBXImportFillTimeline -v false;")
        nodes = cmds.file(path, i=True, type="FBX", namespace=namespace,
                          mergeNamespacesOnClash=merge, returnNewNodes=True,
                          importFrameRate=fps, importTimeRange=time_range) or []
    finally:
        mel.eval('FBXImportMode -v "add";')
    after = rt.namespace_nodes(namespace)
    if not after:
        raise RuntimeError("Import: no transforms in namespace " + namespace)
    result = {"path": path, "namespace": namespace, "mode": data["file_content"],
              "new_nodes": len(nodes), "transforms": len(after)}
    if update_only:
        after_ids = set(cmds.ls(dag=True, uuid=True, type="transform") or [])
        after_ids.update(cmds.ls(dag=True, uuid=True, type="joint") or [])
        if after_ids - before_ids:
            raise RuntimeError("Update animation unexpectedly created transforms. "
                               "Inspect the scene before continuing.")
        after_keys = _key_state(after)
        changed = sum(before_keys.get(plug) != after_keys.get(plug)
                      for plug in set(before_keys) | set(after_keys))
        result["changed_keyed_channels"] = changed
        if not changed:
            raise RuntimeError("Update animation: no changed transform keys in " +
                               namespace + ". Check matching names, hierarchy and existing keys; "
                               "the clip may also already be identical.")
    return result
