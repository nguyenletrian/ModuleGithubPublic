"""Backup world transforms with optional reference position and world offset."""
import os
import json
import hashlib
import inspect
from datetime import datetime
from functools import partial

import maya.cmds as cmds
import NLTA_General, NLTA_UI

ITEMS = {"items": {}, "order": []}
SCENE_FOLDER = ""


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


def _objects(record):
    return list(dict.fromkeys(obj.strip() for obj in record.get("objects", "").splitlines()
                              if obj.strip()))


def _backup_path(record, folder):
    key = [sorted(_objects(record)), record.get("ref", "").strip(), bool(record.get("offset", False))]
    file_id = hashlib.sha1(json.dumps(key, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
    return os.path.join(folder, file_id + "_transform_advance.json")


def _ref_position(ref):
    # Transform origin or the center of selected component positions.
    if "." not in ref:
        return cmds.xform(ref, q=True, ws=True, t=True)
    components = cmds.ls(ref, l=True, fl=True) or []
    points = []
    for component in components:
        if ".e[" in component or ".f[" in component:
            vertices = cmds.polyListComponentConversion(component, tv=True)
            points.extend(cmds.ls(vertices, l=True, fl=True) or [])
        else:
            points.append(component)
    positions = [cmds.pointPosition(point, w=True) for point in dict.fromkeys(points)]
    return [sum(position[i] for position in positions) / len(positions) for i in range(3)]


def _backup(record, folder):
    ref = record.get("ref", "").strip()
    offset = bool(record.get("offset", False))
    ref_position = _ref_position(ref) if ref else None
    saved = {}
    for obj in _objects(record):
        matrix = cmds.xform(obj, q=True, ws=True, m=True)
        if ref_position is not None:
            # Store either the reference position or a world-space delta.
            matrix[12:15] = ([matrix[12 + i] - ref_position[i] for i in range(3)]
                             if offset else list(ref_position))
        saved[obj] = matrix
    with open(_backup_path(record, folder), "w", encoding="utf-8") as writer:
        json.dump(saved, writer, separators=(",", ":"))
    return len(saved)


def _restore(record, folder):
    ref = record.get("ref", "").strip()
    offset = bool(record.get("offset", False))
    with open(_backup_path(record, folder), encoding="utf-8") as reader:
        saved = json.load(reader)
    ref_position = _ref_position(ref) if ref and offset else None
    # Restore parents before children; do not change the hierarchy.
    targets = sorted(((cmds.ls(obj, l=True)[0], matrix) for obj, matrix in saved.items()),
                     key=lambda item: item[0].count("|"))
    for obj, matrix in targets:
        if ref_position is not None:
            matrix[12:15] = [ref_position[i] + matrix[12 + i] for i in range(3)]
        cmds.xform(obj, ws=True, m=matrix)
    return len(targets)


def BuildBackupTransformAdvance(records, folder):
    for record in records:
        if not _objects(record):
            continue
        if record.get("operation", "export") == "import":
            _restore(record, folder)
        else:
            _backup(record, folder)


def Run(data, *args):
    return BuildBackupTransformAdvance(NLTA_General.readJsonFile(_data_path(data)) or [],
                                       data["sceneDataPath"])


def ExportPython(data, *args):
    path = _data_path(data)
    records = NLTA_General.readJsonFile(path) or []
    helpers = (_objects, _backup_path, _ref_position, _backup, _restore, BuildBackupTransformAdvance)
    source = "\n\n".join(inspect.getsource(fn).rstrip() for fn in helpers)
    source = "\n".join("    " + line if line else "" for line in source.splitlines())
    script = (
        "def main():\n"
        "    import os, json, hashlib\n"
        "    import maya.cmds as cmds\n\n"
        "    # Saved backup and restore operations.\n"
        "    BACKUP_DATA = " + repr(records) + "\n"
        "    BACKUP_FOLDER = " + repr(data["sceneDataPath"]) + "\n\n"
        + source + "\n\n"
        + "    BuildBackupTransformAdvance(BACKUP_DATA, BACKUP_FOLDER)\n\n"
        + 'if __name__ == "__main__":\n    main()\n'
    )
    filename = "Python_" + os.path.splitext(os.path.basename(__file__))[0] + ".py"
    compile(script, filename, "exec")
    output = os.path.join(os.path.dirname(path), filename)
    with open(output, "w", encoding="utf-8") as writer:
        writer.write(script)
    return output


def OpenExportFolder(data, *args):
    os.startfile(os.path.dirname(_data_path(data)))


def _row_data(row):
    return {"objects": cmds.scrollField(row["objects"], q=True, text=True),
            "ref": cmds.textField(row["ref"], q=True, text=True).strip(),
            "offset": cmds.checkBox(row["offset"], q=True, v=True),
            "operation": cmds.optionMenu(row["operation"], q=True, v=True).lower()}


def Save(data, *args):
    records = [_row_data(ITEMS["items"][ui]) for ui in ITEMS["order"]]
    NLTA_General.writeJsonFile(_data_path(data), records)


def _pick_ref(field, *args):
    selected = cmds.ls(sl=True, l=True) or []
    if len(selected) != 1:
        cmds.warning("Select one transform, joint or component (a component range is also supported) for Ref.")
        return
    ref = selected[0]
    try:
        position = _ref_position(ref)
        if len(position) != 3:
            raise ValueError("Expected a world position.")
    except (RuntimeError, TypeError, ValueError, ZeroDivisionError):
        cmds.warning("Ref must be a transform, joint or a supported point, edge or face.")
        return
    cmds.textField(field, e=True, text=ref)


def Add(listUI, data, *args):
    row = {}
    item = cmds.columnLayout(adj=True, parent=listUI, bgc=(0.15, 0.15, 0.15))
    line = cmds.rowColumnLayout(nc=3, cw=[(1, 65), (2, 272), (3, 32)], parent=item)
    cmds.text(label="Objects", parent=line)
    row["objects"] = cmds.scrollField(wordWrap=True, h=110, text=data.get("objects", ""), parent=line)
    picks = cmds.columnLayout(adj=True, parent=line)
    cmds.button(label="->", c=partial(NLTA_UI.PickObject, row["objects"]), parent=picks)
    cmds.button(label="+", c=partial(NLTA_UI.PickObjectAdd, row["objects"]), parent=picks)

    line = cmds.rowColumnLayout(nc=3, cw=[(1, 65), (2, 272), (3, 32)], parent=item)
    cmds.text(label="Ref", parent=line)
    row["ref"] = cmds.textField(text=data.get("ref", ""),
                                ann="Transform, joint, vertex, edge, face, CV or other point component.", parent=line)
    cmds.button(label="->", c=partial(_pick_ref, row["ref"]), parent=line)
    options = cmds.rowColumnLayout(nc=2, cw=[(1, 120), (2, 240)], parent=item)
    row["offset"] = cmds.checkBox(label="Offset", v=bool(data.get("offset", False)),
                                  ann="Keep the world position difference from Ref.", parent=options)
    row["operation"] = cmds.optionMenu(label="Run", parent=options)
    cmds.menuItem(label="Export", parent=row["operation"])
    cmds.menuItem(label="Import", parent=row["operation"])
    cmds.optionMenu(row["operation"], e=True, v="Import" if data.get("operation") == "import" else "Export")

    def remove(*unused):
        ITEMS["order"].remove(item)
        del ITEMS["items"][item]
        cmds.deleteUI(item)

    def export(*unused):
        record = _row_data(row)
        count = _backup(record, SCENE_FOLDER)
        print("[Transform Backup Advance] Exported {} objects.".format(count))

    def restore(*unused):
        record = _row_data(row)
        count = _restore(record, SCENE_FOLDER)
        print("[Transform Backup Advance] Restored {} objects.".format(count))

    buttons = cmds.rowColumnLayout(nc=3, cw=[(1, 40), (2, 165), (3, 165)], parent=item)
    cmds.button(label="X", bgc=(0.5, 0.2, 0.2), c=remove, parent=buttons)
    cmds.button(label="Export", c=export, parent=buttons)
    cmds.button(label="Import", c=restore, parent=buttons)
    cmds.separator(h=8, style="none", parent=item)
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
    global SCENE_FOLDER
    SCENE_FOLDER = data["sceneDataPath"]
    form = NLTA_General.LoadModule("Scene_Form").Create(data)
    listUI = form["listUI"]
    buttons = cmds.rowColumnLayout(nc=4, parent=form["buttonUI"])
    cmds.button(label="Add", w=100, c=partial(Add, listUI, {}), parent=buttons)
    cmds.button(label="Save", w=100, c=partial(Save, data), parent=buttons)
    cmds.button(label="Run", w=100, c=partial(Run, data), parent=buttons)

    def save_export(*unused):
        Save(data)
        ExportPython(data)

    export = cmds.button(label="Export Py", w=105, c=save_export, parent=buttons)
    menu = cmds.popupMenu(parent=export, button=3)
    cmds.menuItem(label="Open Folder", c=partial(OpenExportFolder, data), parent=menu)
    Load(data, listUI)
