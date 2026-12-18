"""Backup world transforms with optional reference position and world offset."""
import os
import json
import hashlib
import inspect
from datetime import datetime
from functools import partial

import maya.cmds as cmds
import maya.api.OpenMaya as om
import NLTA_General, NLTA_UI

ITEMS = {"items": {}, "order": []}


def DefaultSetting(path, *args):
    module = os.path.splitext(os.path.basename(__file__))[0]
    name = "Transform Backup Advance"
    return {"ext": "json", "path": path + module + ".json",
            "moduleName": module, "order": 0, "title": name, "name": name,
            "id": datetime.now().strftime("%Y%m%d%H%M%S")}


def _data_path(data):
    entry = NLTA_General.JsonGetByID({
        "path": os.path.join(data["sceneDataPath"], "ScenePatternData.json"),
        "id": data["id"]})
    return os.path.normpath(entry["path"])


def _ref_names(value):
    """One reference per line; keep selection order and ignore exact duplicates."""
    lines = value if isinstance(value, (list, tuple)) else str(value or "").splitlines()
    return list(dict.fromkeys(str(name).strip() for name in lines if str(name).strip()))


def _ref_text(value):
    return "\n".join(_ref_names(value))


def _normalize(record):
    # Keep original source names; old Targets become fallback destinations.
    if "objs_backup" not in record and "ref_backup" not in record:
        return {"objects": record.get("objects", ""),
                "objs_backup": record.get("targets", ""),
                "ref": _ref_text(record.get("ref", "")), "ref_backup": "",
                "offset": bool(record.get("offset", True))}
    return {"objects": record.get("objects", ""),
            "objs_backup": record.get("objs_backup", ""),
            "ref": _ref_text(record.get("ref", "")),
            "ref_backup": _ref_text(record.get("ref_backup", "")),
            "offset": bool(record.get("offset", True))}


def _import_source(record):
    # Lookup the original backup by the primary names, not scene existence.
    return {"objects": record["objects"].strip() or record["objs_backup"],
            "ref": record["ref"].strip() or record["ref_backup"].strip(),
            "offset": record["offset"]}


def _objects(record):
    return list(dict.fromkeys(obj.strip() for obj in record.get("objects", "").splitlines()
                              if obj.strip()))


def _backup_path(data):
    # One stable backup file per Scene Pattern instance.
    return os.path.join(data["sceneDataPath"],
                        "TransformBackupAdvance_" + str(data["id"]) + ".json")


def _record_key(record):
    return (tuple(sorted(_objects(record))), tuple(sorted(_ref_names(record.get("ref", "")))),
            bool(record.get("offset", True)))


def _dag_leaf(name):
    # Maya may return a full DAG path on one export and a short name on another.
    # Keep namespaces and component indices intact.
    return name.rsplit("|", 1)[-1]


def _alias_key(record):
    objects, refs, offset = _record_key(record)
    return (tuple(sorted(_dag_leaf(name) for name in objects)),
            tuple(sorted(_dag_leaf(name) for name in refs)), offset)


def _saved_transforms(source, items):
    """Prefer exact settings, then an unambiguous object-group backup."""
    key = _record_key(source)
    alias = _alias_key(source)
    exact = [item for item in items if _record_key(item) == key]
    candidates = exact
    if not candidates:
        candidates = [item for item in items if _alias_key(item) == alias]
    if not candidates:
        # Reference selection is a restore-time anchor, not the identity of
        # the saved object matrices. Do not mix absolute/relative or Offset modes.
        candidates = [item for item in items
                      if _alias_key(item)[0] == alias[0]
                      and bool(_alias_key(item)[1]) == bool(alias[1])
                      and _alias_key(item)[2] == alias[2]]
    if len(candidates) != 1:
        reason = "ambiguous backup" if candidates else "no matching backup"
        raise ValueError("Transform Backup Advance: {} for Objects [{}], Ref [{}], "
                         "Offset {}. Check the saved backup or Export again from the original scene."
                         .format(reason, ", ".join(key[0]), ", ".join(key[1]), key[2]))
    item = candidates[0]
    saved = item["transforms"]
    mapped = {}
    for obj in _objects(source):
        if obj in saved:
            mapped[obj] = saved[obj]
            continue
        matches = [name for name in saved if _dag_leaf(name) == _dag_leaf(obj)]
        if len(matches) != 1:
            raise ValueError("Transform Backup Advance: missing or ambiguous saved matrix for " + obj)
        mapped[obj] = saved[matches[0]]
    if _record_key(item) != key:
        print("[Transform Backup Advance] Using saved Objects group; Ref at Export: {} | Ref at Import: {}"
              .format(item.get("ref", ""), source.get("ref", "")))
    return mapped


def _legacy_backup_path(record, folder):
    key = [sorted(_objects(record)), record.get("ref", "").strip(), bool(record.get("offset", True))]
    file_id = hashlib.sha1(json.dumps(key, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
    return os.path.join(folder, file_id + "_transform_advance.json")


def _ref_member_position(ref):
    # World matrices use internal centimeters, not the scene display unit.
    owner, separator, component = ref.partition(".")
    nodes = cmds.ls(owner, l=True) or []
    if len(nodes) != 1:
        raise ValueError("Transform Backup Advance: missing or ambiguous Ref: " + ref)
    if not separator:
        return cmds.xform(nodes[0], q=True, ws=True, m=True)[12:15]
    components = cmds.ls(nodes[0] + "." + component, l=True, fl=True) or []
    points = []
    for component in components:
        if ".e[" in component or ".f[" in component:
            vertices = cmds.polyListComponentConversion(component, tv=True)
            points.extend(cmds.ls(vertices, l=True, fl=True) or [])
        else:
            points.append(component)
    # pointPosition returns the current UI linear unit. Convert to cm.
    positions = [[om.MDistance.uiToInternal(value) for value in cmds.pointPosition(point, w=True)]
                 for point in dict.fromkeys(points)]
    if not positions:
        raise ValueError("Transform Backup Advance: no points found for Ref: " + ref)
    return [sum(position[i] for position in positions) / len(positions) for i in range(3)]


def _ref_position(ref):
    # Every selected reference contributes one world position; a component
    # range first contributes its own center. Never use a bounding box center.
    names = _ref_names(ref)
    if not names:
        return None
    positions = [_ref_member_position(name) for name in names]
    return [sum(position[i] for position in positions) / len(positions) for i in range(3)]


def _restore_reference(record):
    """Use the whole primary group, or the whole backup group, never a subset."""
    primary = _ref_text(record.get("ref", ""))
    fallback = _ref_text(record.get("ref_backup", ""))
    if not primary and not fallback:
        return "", None
    errors = []
    for label, refs in (("Ref", primary), ("Ref Backup", fallback)):
        if not refs:
            continue
        try:
            position = _ref_position(refs)
        except (RuntimeError, ValueError, TypeError) as error:
            errors.append("{}: {}".format(label, error))
            continue
        if label == "Ref Backup":
            print("[Transform Backup Advance] Ref fallback: {} -> {}".format(
                primary.replace("\n", ", ") or "(empty)", refs.replace("\n", ", ")))
        return refs, position
    raise ValueError("Transform Backup Advance: no complete reference group. " +
                     " | ".join(errors))


def _backup(record):
    ref = _ref_text(record.get("ref", ""))
    offset = bool(record.get("offset", True))
    ref_position = _ref_position(ref)
    saved = {}
    for obj in _objects(record):
        matrix = cmds.xform(obj, q=True, ws=True, m=True)
        if ref_position is not None:
            # Store either the reference position or a world-space delta.
            matrix[12:15] = ([matrix[12 + i] - ref_position[i] for i in range(3)]
                             if offset else list(ref_position))
        saved[obj] = matrix
    return {"objects": record.get("objects", ""), "ref": ref,
            "offset": offset, "transforms": saved}


def _target_pairs(record, source, saved):
    objects = _objects(source)
    backups = [name.strip() for name in record["objs_backup"].splitlines() if name.strip()]
    if backups and len(backups) != len(objects):
        raise ValueError("Transform Backup Advance: Objects and Objs Backup must have the same count "
                         "({} Objects, {} Objs Backup).".format(len(objects), len(backups)))
    pairs = []
    for index, obj in enumerate(objects):
        fallback = backups[index] if backups else ""
        if cmds.objExists(obj):
            target = obj
        elif fallback and cmds.objExists(fallback):
            target = fallback
            print("[Transform Backup Advance] Object fallback: {} -> {}".format(obj, target))
        else:
            raise ValueError("Transform Backup Advance: cannot find Object {} or Objs Backup {}."
                             .format(obj, fallback or "(empty)"))
        nodes = cmds.ls(target, l=True) or []
        if len(nodes) != 1:
            raise ValueError("Transform Backup Advance: ambiguous Object: " + target)
        pairs.append((nodes[0], saved[obj]))
    if len({target for target, _ in pairs}) != len(pairs):
        raise ValueError("Transform Backup Advance: duplicate resolved Objects.")
    return pairs


def _restore(record, pairs):
    offset = bool(record.get("offset", True))
    # Evaluate the current midpoint after earlier items have been restored.
    ref, ref_position = _restore_reference(record)
    if ref_position is not None:
        print("[Transform Backup Advance] Ref: {} | World Center (cm): {} | Offset: {}".format(
            ref.replace("\n", ", "), ref_position, offset))
    # Restore parents before children; do not change the hierarchy.
    targets = sorted(pairs,
                     key=lambda item: item[0].count("|"))
    for obj, matrix in targets:
        # Always evaluate the reference at restore time. Without Offset,
        # snap to the current reference; with Offset, add the saved world delta.
        matrix = list(matrix)
        if ref_position is not None:
            matrix[12:15] = ([ref_position[i] + matrix[12 + i] for i in range(3)]
                             if offset else list(ref_position))
        cmds.xform(obj, ws=True, m=matrix)
    return len(targets)


def BuildBackupTransformAdvance(records, backup_file, operation):
    records = [_normalize(record) for record in records]
    if operation == "export":
        items = [_backup(record) for record in records if _objects(record)]
        # Capture every item before replacing the shared backup file.
        with open(backup_file, "w", encoding="utf-8") as writer:
            json.dump({"version": 2, "linear_unit": "cm", "items": items}, writer, separators=(",", ":"))
        print("[Transform Backup Advance] Backup file: " + backup_file)
        return sum(len(item["transforms"]) for item in items)
    if operation != "import":
        raise ValueError("Unknown backup operation: " + str(operation))
    sources = [(record, _import_source(record)) for record in records]
    sources = [(record, source) for record, source in sources if _objects(source)]
    if os.path.isfile(backup_file):
        with open(backup_file, encoding="utf-8") as reader:
            payload = json.load(reader)
        if (payload.get("version") != 2 or payload.get("linear_unit") != "cm") and any(
                source["ref"].strip() and source["offset"] for _, source in sources):
            raise ValueError("Transform Backup Advance: old backup may contain mixed linear units. "
                             "Export again from the original scene before Import.")
        items = payload["items"]
        # Match saved object matrices, not row number or a mutable Ref path.
        pending = [(record, source, _saved_transforms(source, items))
                   for record, source in sources]
    else:
        # Legacy absolute matrices are safe; legacy reference offsets are not.
        if any(source["ref"].strip() and source["offset"] for _, source in sources):
            raise ValueError("Transform Backup Advance: legacy reference offsets require a new Export "
                             "from the original scene.")
        pending = []
        for record, source in sources:
            with open(_legacy_backup_path(source, os.path.dirname(backup_file)),
                      encoding="utf-8") as reader:
                pending.append((record, source, json.load(reader)))
    # Validate all positional mappings before restoring any item.
    mapped = [(record, _target_pairs(record, source, saved)) for record, source, saved in pending]
    return sum(_restore(record, pairs) for record, pairs in mapped)


def Run(data, *args):
    # No implicit backup or restore from the Scene Pattern run shortcut.
    cmds.warning("Transform Backup Advance: open the form and choose Export or Import.")


def ExportPython(data, *args, operation="export"):
    path = _data_path(data)
    records = [_normalize(row) for row in NLTA_General.readJsonFile(path) or []]
    helpers = (_ref_names, _ref_text, _normalize, _import_source, _objects,
               _record_key, _dag_leaf, _alias_key, _saved_transforms,
               _legacy_backup_path, _ref_member_position, _ref_position,
               _restore_reference, _backup, _target_pairs, _restore, BuildBackupTransformAdvance)
    source = "\n\n".join(inspect.getsource(fn).rstrip() for fn in helpers)
    source = "\n".join("    " + line if line else "" for line in source.splitlines())
    script = (
        "def main():\n"
        "    import os, json, hashlib\n"
        "    import maya.cmds as cmds\n"
        "    import maya.api.OpenMaya as om\n\n"
        "    # Apply the selected operation to all items.\n"
        "    BACKUP_DATA = " + repr(records) + "\n"
        "    BACKUP_FILE = " + repr(_backup_path(data)) + "\n\n"
        + source + "\n\n"
        + "    BuildBackupTransformAdvance(BACKUP_DATA, BACKUP_FILE, " + repr(operation) + ")\n\n"
        + 'if __name__ == "__main__":\n    main()\n'
    )
    filename = "Python_" + os.path.splitext(os.path.basename(__file__))[0] + ("_Import.py" if operation == "import" else ".py")
    compile(script, filename, "exec")
    output = os.path.join(os.path.dirname(path), filename)
    with open(output, "w", encoding="utf-8") as writer:
        writer.write(script)
    return output


def OpenExportFolder(data, *args):
    os.startfile(data["sceneDataPath"])


def _row_data(row):
    return {"objects": cmds.scrollField(row["objects"], q=True, text=True),
            "objs_backup": cmds.scrollField(row["objs_backup"], q=True, text=True),
            "ref": _ref_text(cmds.scrollField(row["ref"], q=True, text=True)),
            "ref_backup": _ref_text(cmds.scrollField(row["ref_backup"], q=True, text=True)),
            "offset": cmds.checkBox(row["offset"], q=True, v=True)}


def _live_records():
    return [_row_data(ITEMS["items"][ui]) for ui in ITEMS["order"]]


def Save(data, *args):
    NLTA_General.writeJsonFile(_data_path(data), _live_records())


def _apply_all(data, operation, *args):
    count = BuildBackupTransformAdvance(_live_records(), _backup_path(data), operation)
    print("[Transform Backup Advance] {}: {} objects.".format(operation.title(), count))
    return count


def _pick_ref(field, append=False, *args):
    selected = cmds.ls(sl=True, l=True) or []
    if not selected:
        cmds.warning("Select one or more transforms, joints or components for Ref.")
        return
    try:
        _ref_position(selected)
    except (RuntimeError, TypeError, ValueError) as error:
        cmds.warning("Ref selection is invalid: " + str(error))
        return
    names = _ref_names(cmds.scrollField(field, q=True, text=True)) if append else []
    cmds.scrollField(field, e=True, text=_ref_text(names + selected))


def Add(listUI, data, *args):
    data = _normalize(data)
    row = {}
    item = cmds.columnLayout(adj=True, parent=listUI, bgc=(0.15, 0.15, 0.15))
    for key, label, tip in (
            ("objects", "Objects", ""),
            ("ref", "Ref", "One reference per line. Use the mean world position of all references."),
            ("objs_backup", "Objs Backup", "Import only: fallback names in Objects order, used when the primary object is missing."),
            ("ref_backup", "Ref Backup", "Import only: use the center of this complete group if any primary Ref is missing.")):
        line = cmds.rowColumnLayout(nc=3, cw=[(1, 85), (2, 252), (3, 32)], parent=item)
        cmds.text(label=label, parent=line)
        row[key] = cmds.scrollField(wordWrap=True, h=52, text=data.get(key, ""), ann=tip, parent=line)
        picks = cmds.columnLayout(adj=True, parent=line)
        if key in ("ref", "ref_backup"):
            cmds.button(label="->", c=partial(_pick_ref, row[key], False), parent=picks)
            cmds.button(label="+", c=partial(_pick_ref, row[key], True), parent=picks)
        else:
            cmds.button(label="->", c=partial(NLTA_UI.PickObject, row[key]), parent=picks)
            cmds.button(label="+", c=partial(NLTA_UI.PickObjectAdd, row[key]), parent=picks)

    line = cmds.rowColumnLayout(nc=2, cw=[(1, 337), (2, 32)], parent=item)
    row["offset"] = cmds.checkBox(label="Offset", v=bool(data.get("offset", True)),
                                  ann="Keep the world position difference from the reference group center.", parent=line)

    def remove(*unused):
        ITEMS["order"].remove(item)
        del ITEMS["items"][item]
        cmds.deleteUI(item)

    cmds.button(label="X", bgc=(0.5, 0.2, 0.2), c=remove, parent=line)
    cmds.separator(h=4, style="none", parent=item)
    ITEMS["items"][item] = row
    ITEMS["order"].append(item)


def Load(data, listUI, *args):
    for child in cmds.layout(listUI, q=True, ca=True) or []:
        cmds.deleteUI(child)
    ITEMS["items"].clear()
    ITEMS["order"].clear()
    for record in NLTA_General.readJsonFile(_data_path(data)) or []:
        Add(listUI, record)


def Form(data, *args):
    form = NLTA_General.LoadModule("Scene_Form").Create(data)
    listUI = form["listUI"]
    buttons = cmds.rowColumnLayout(nc=4, parent=form["buttonUI"])
    cmds.button(label="Add", w=100, c=partial(Add, listUI, {}), parent=buttons)
    cmds.button(label="Save", w=100, c=partial(Save, data), parent=buttons)

    def save_export_python(operation, *unused):
        Save(data)
        ExportPython(data, operation=operation)

    for operation in ("export", "import"):
        button = cmds.button(label=operation.title(), w=100,
                             c=partial(_apply_all, data, operation), parent=buttons)
        menu = cmds.popupMenu(parent=button, button=3)
        cmds.menuItem(label="Export Py (" + operation.title() + ")",
                      c=partial(save_export_python, operation), parent=menu)
        cmds.menuItem(label="Open Folder", c=partial(OpenExportFolder, data), parent=menu)
    Load(data, listUI)
