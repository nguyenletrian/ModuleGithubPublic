"""Back up SDK offset groups. The first direct transform child is the control."""
import os
import json
import inspect
from datetime import datetime
from functools import partial

import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma
import NLTA_General

_CURVES = ("animCurveUA", "animCurveUL", "animCurveUU")
_GRAPH = _CURVES + ("blendWeighted", "unitConversion")
_TRS = tuple(p + a for p in ("translate", "rotate", "scale") for a in "XYZ")
_ATTRS = _TRS + ("shearXY", "shearXZ", "shearYZ", "rotateOrder",
    "inheritsTransform", "visibility") + tuple(p + a for p in
    ("rotateAxis", "rotatePivot", "rotatePivotTranslate", "scalePivot",
     "scalePivotTranslate") for a in "XYZ") + ("offsetParentMatrix",)
_CONTROL_ATTRS = tuple(a for a in _ATTRS if a != "visibility") + (
    "jointOrientX", "jointOrientY", "jointOrientZ")


def _leaf(node):
    return node.split("|")[-1].lstrip(":")


def _find(node, optional=False):
    matches = cmds.ls(node, long=True) or []
    if not matches:
        matches = cmds.ls(":" + _leaf(node), long=True) or []
    matches = list(dict.fromkeys(matches))
    if not matches and optional:
        return None
    if len(matches) != 1:
        raise ValueError("SDK Backup: missing or ambiguous node: " + node)
    return matches[0]


def _parent(node):
    return (cmds.listRelatives(node, parent=True, fullPath=True) or [""])[0]


def _children(node):
    return [child for child in cmds.listRelatives(node, children=True, fullPath=True) or []
            if cmds.nodeType(child) in ("transform", "joint")]


def _source(plug):
    src = cmds.connectionInfo(plug, sourceFromDestination=True)
    if not src:
        return ""
    node, attr = src.split(".", 1)
    return _find(node) + "." + attr


def _curve_fn(node):
    selection = om.MSelectionList()
    selection.add(node)
    return oma.MFnAnimCurve(selection.getDependNode(0))


def _curve_data(node):
    fn = _curve_fn(node)
    keys = []
    for i in range(fn.numKeys):
        keys.append({"input": fn.input(i), "value": fn.value(i),
                     "inType": int(fn.inTangentType(i)), "outType": int(fn.outTangentType(i)),
                     "inXY": list(fn.getTangentXY(i, True)), "outXY": list(fn.getTangentXY(i, False)),
                     "lock": fn.tangentsLocked(i), "weightLock": fn.weightsLocked(i),
                     "breakdown": fn.isBreakdown(i)})
    if not keys:
        raise ValueError("SDK Backup: empty SDK curve: " + node)
    return {"keys": keys, "weighted": fn.isWeighted,
            "preInfinity": int(fn.preInfinityType), "postInfinity": int(fn.postInfinityType)}


def _inputs(node, kind):
    if kind in _CURVES:
        return ["input"]
    if kind == "unitConversion":
        return ["input", "conversionFactor"]
    return [attr + "[{}]".format(i) for attr in ("input", "weight")
            for i in cmds.getAttr(node + "." + attr, multiIndices=True) or []]


def _has_sdk(plug, visited=()):
    if not plug:
        return False
    node = plug.split(".", 1)[0]
    if node in visited:
        return False
    kind = cmds.nodeType(node)
    if kind in _CURVES:
        return True
    if kind not in _GRAPH:
        return False
    return any(_has_sdk(_source(node + "." + attr), tuple(visited) + (node,))
               for attr in _inputs(node, kind))


def _capture_graph(plug, graph):
    node = plug.split(".", 1)[0]
    kind = cmds.nodeType(node)
    if node in graph or kind not in _GRAPH:
        return
    record = {"type": kind, "inputs": {}}
    graph[node] = record
    if kind in _CURVES:
        record["curve"] = _curve_data(node)
    for attr in _inputs(node, kind):
        dest = node + "." + attr
        src = _source(dest)
        if src:
            record["inputs"][attr] = {"source": src}
            _capture_graph(src, graph)
        else:
            record["inputs"][attr] = {"value": cmds.getAttr(dest)}


def _values(node, attrs):
    return {attr: cmds.getAttr(node + "." + attr) for attr in attrs
            if cmds.objExists(node + "." + attr)}


def _units():
    return {"linear": cmds.currentUnit(q=True, linear=True),
            "angle": cmds.currentUnit(q=True, angle=True)}


def CaptureSDK(offsets):
    graph = {}
    records = []
    for offset in dict.fromkeys(_find(item) for item in offsets):
        if cmds.nodeType(offset) != "transform":
            raise ValueError("SDK Backup: select offset transforms: " + offset)
        children = _children(offset)
        if not children:
            raise ValueError("SDK Backup: offset has no control child: " + offset)
        control = children[0]
        values = _values(offset, _ATTRS)
        outputs = {}
        for attr in values:
            source = _source(offset + "." + attr)
            if not source:
                continue
            if not _has_sdk(source):
                raise ValueError("SDK Backup: non-SDK offset connection: " + offset + "." + attr)
            outputs[attr] = source
            _capture_graph(source, graph)
        for attr in cmds.listAttr(offset, userDefined=True, scalar=True) or []:
            if _has_sdk(_source(offset + "." + attr)):
                raise ValueError("SDK Backup: custom driven offset attribute is not supported: " + attr)
        if not outputs:
            raise ValueError("SDK Backup: no SDK on " + offset)
        records.append({"offset": offset, "control": control,
                        "values": values, "outputs": outputs,
                        "controlValues": _values(control, _CONTROL_ATTRS)})
    if not records:
        raise ValueError("SDK Backup: select SDK offsets.")
    return {"version": 1, "units": _units(), "offsets": records, "graph": graph}


def _set_value(node, attr, value):
    plug = node + "." + attr
    current = cmds.getAttr(plug)
    if attr == "offsetParentMatrix":
        if len(value) == 1 and isinstance(value[0], (tuple, list)):
            value = value[0]
        if len(current) == 1 and isinstance(current[0], (tuple, list)):
            current = current[0]
        if tuple(current) != tuple(value):
            cmds.setAttr(plug, *value, type="matrix")
    elif current != value:
        cmds.setAttr(plug, value)


def _build_curve(node, data):
    fn = _curve_fn(node)
    fn.setIsWeighted(data["weighted"])
    for key in data["keys"]:
        fn.addKey(key["input"], key["value"], key["inType"], key["outType"])
    for i, key in enumerate(data["keys"]):
        fn.setTangentsLocked(i, False)
        fn.setWeightsLocked(i, False)
        for side, field in ((True, "inType"), (False, "outType")):
            if key[field] == oma.MFnAnimCurve.kTangentFixed:
                xy = key["inXY" if side else "outXY"]
                fn.setTangent(i, xy[0], xy[1], side, convertUnits=False)
        fn.setIsBreakdown(i, key["breakdown"])
        fn.setWeightsLocked(i, key["weightLock"])
        fn.setTangentsLocked(i, key["lock"])
    fn.setPreInfinityType(data["preInfinity"])
    fn.setPostInfinityType(data["postInfinity"])


def _mapped_plug(plug, nodes, offsets):
    node, attr = plug.split(".", 1)
    return (nodes.get(node) or offsets.get(node) or _find(node)) + "." + attr


def BuildSDK(data):
    if data["version"] != 1 or not data["offsets"]:
        raise ValueError("SDK Backup: invalid or empty backup.")
    if data["units"] != _units():
        raise ValueError("SDK Backup: use the same linear and angle units as the backup.")
    records = data["offsets"]
    graph = data["graph"]
    saved_offsets = {record["offset"] for record in records}
    # Resolve the existing controls, and never replace an unrelated connection.
    for record in records:
        control = _find(record["control"])
        offset = _find(record["offset"], optional=True)
        if cmds.referenceQuery(control, isNodeReferenced=True):
            raise ValueError("SDK Backup: import the referenced control before restoring: " + control)
        if offset:
            if cmds.nodeType(offset) != "transform" or _parent(control) != offset:
                raise ValueError("SDK Backup: offset name already in use: " + offset)
            for attr in record["values"]:
                if _source(offset + "." + attr):
                    raise ValueError("SDK Backup: offset already has an input: " + offset + "." + attr)
        else:
            for attr, value in record["controlValues"].items():
                plug = control + "." + attr
                if _source(plug) or cmds.getAttr(plug, lock=True):
                    current = cmds.getAttr(plug)
                    if json.dumps(current) != json.dumps(value):
                        raise ValueError("SDK Backup: control channel cannot be restored: " + plug)
    for record in graph.values():
        if record["type"] not in _GRAPH:
            raise ValueError("SDK Backup: unsupported graph type.")
        for item in record["inputs"].values():
            if "source" in item:
                node, attr = item["source"].split(".", 1)
                if node not in graph and node not in saved_offsets:
                    if not cmds.objExists(_find(node) + "." + attr):
                        raise ValueError("SDK Backup: missing driver: " + item["source"])

    # Insert the saved offset above its original control in the current hierarchy.
    offsets = {}
    for record in records:
        old = record["offset"]
        control = _find(record["control"])
        offset = _find(old, optional=True)
        if not offset:
            parent = _parent(control)
            kwargs = {"name": ":" + _leaf(old)}
            if parent:
                kwargs["parent"] = parent
            offset = _find(cmds.createNode("transform", **kwargs))
            if _leaf(offset) != _leaf(old):
                raise ValueError("SDK Backup: unexpected offset name: " + offset)
            control = _find(cmds.parent(control, offset, relative=True)[0])
            for attr, value in record["controlValues"].items():
                _set_value(control, attr, value)
        offsets[old] = offset
        for attr, value in record["values"].items():
            _set_value(offset, attr, value)

    nodes = {}
    for old, record in graph.items():
        nodes[old] = cmds.createNode(record["type"], name=":" + _leaf(old))
        if "curve" in record:
            _build_curve(nodes[old], record["curve"])
    for old, record in graph.items():
        for attr, item in record["inputs"].items():
            dest = nodes[old] + "." + attr
            if "source" in item:
                cmds.connectAttr(_mapped_plug(item["source"], nodes, offsets), dest)
            else:
                cmds.setAttr(dest, item["value"])
    for record in records:
        for attr, source in record["outputs"].items():
            cmds.connectAttr(_mapped_plug(source, nodes, offsets), offsets[record["offset"]] + "." + attr)
    result = {"offsets": len(records), "curves": sum(item["type"] in _CURVES for item in graph.values())}
    print("[SDK Backup] Restored {offsets} offsets, {curves} curves.".format(**result))
    return result


def DefaultSetting(path, *args):
    module = os.path.splitext(os.path.basename(__file__))[0]
    identifier = datetime.now().strftime("%Y%m%d%H%M%S")
    return {"ext": "json", "path": os.path.join(path, module + "_" + identifier + ".json"),
            "moduleName": module, "order": 0, "title": "SDK Backup",
            "name": "SDK Backup", "id": identifier}


def _path(data):
    record = NLTA_General.JsonGetByID({"path": os.path.join(data["sceneDataPath"], "ScenePatternData.json"),
                                      "id": data["id"]})
    return os.path.normpath(record["path"])


def _read(path):
    with open(path, "r", encoding="utf-8") as reader:
        return json.load(reader)


def _write(path, payload):
    with open(path, "w", encoding="utf-8") as writer:
        json.dump(payload, writer, separators=(",", ":"), allow_nan=False)


def Run(data, *args):
    return BuildSDK(_read(_path(data)))


def ExportPython(data, *args):
    path = _path(data)
    payload = _read(path)
    helpers = (_leaf, _find, _parent, _source, _curve_fn, _units, _set_value,
               _build_curve, _mapped_plug, BuildSDK)
    body = "\n\n".join(inspect.getsource(fn).rstrip() for fn in helpers)
    body = "\n".join("    " + line if line.strip() else "" for line in body.splitlines())
    script = ("def main():\n    import json\n    import maya.cmds as cmds\n"
              "    import maya.api.OpenMaya as om\n    import maya.api.OpenMayaAnim as oma\n"
              "    _CURVES = " + repr(_CURVES) + "\n    _GRAPH = " + repr(_GRAPH) +
              "\n    SDK_DATA = " + repr(payload) + "\n\n" + body +
              "\n\n    BuildSDK(SDK_DATA)\n\nif __name__ == '__main__':\n    main()\n")
    output = os.path.join(os.path.dirname(path), "Python_" + os.path.basename(path).replace(".json", ".py"))
    compile(script, output, "exec")
    with open(output, "w", encoding="utf-8") as writer:
        writer.write(script)
    print("[SDK Backup] Export: " + output)
    return output


def Load(data, listUI, *args):
    for child in cmds.layout(listUI, q=True, ca=True) or []:
        cmds.deleteUI(child)
    path = _path(data)
    if not os.path.isfile(path):
        cmds.text(parent=listUI, label="Select SDK offsets and click Get SDK.")
        return
    payload = _read(path)
    for record in payload["offsets"]:
        cmds.text(parent=listUI, label="Offset: " + _leaf(record["offset"]), align="left")
        cmds.text(parent=listUI, label="Control: " + _leaf(record["control"]), align="left")
        cmds.text(parent=listUI, label="SDK: " + ", ".join(record["outputs"]), align="left")
        cmds.separator(parent=listUI, height=8)
    lines = []
    for node, record in payload["graph"].items():
        if "curve" not in record:
            continue
        lines.append(_leaf(node))
        lines.append("Driver: " + record["inputs"]["input"].get("source", "(constant)"))
        lines.extend("  {} -> {}".format(key["input"], key["value"])
                     for key in record["curve"]["keys"])
    cmds.scrollField(parent=listUI, editable=False, wordWrap=True,
                     text="\n".join(lines), height=220, width=370)


def Form(data, *args):
    ui = NLTA_General.LoadModule("Scene_Form").Create(data)
    listUI = ui["listUI"]

    def capture(*args):
        payload = CaptureSDK(cmds.ls(selection=True, long=True) or [])
        _write(_path(data), payload)
        Load(data, listUI)

    def export_json(*args):
        files = cmds.fileDialog2(fileMode=0, dialogStyle=2, fileFilter="JSON (*.json)")
        if files:
            _write(files[0], _read(_path(data)))

    def import_json(*args):
        files = cmds.fileDialog2(fileMode=1, dialogStyle=2, fileFilter="JSON (*.json)")
        if files:
            payload = _read(files[0])
            if payload.get("version") != 1 or not payload.get("offsets") or not payload.get("graph"):
                raise ValueError("SDK Backup: invalid backup file.")
            _write(_path(data), payload)
            Load(data, listUI)

    cmds.rowColumnLayout(numberOfColumns=3, parent=ui["buttonUI"])
    cmds.button(label="Get SDK / Save", width=125, c=capture)
    cmds.button(label="Export JSON", width=125, c=export_json)
    cmds.button(label="Import JSON", width=125, c=import_json)
    cmds.button(label="Run / Restore", width=125, c=partial(Run, data))
    cmds.button(label="Export Py", width=125, c=partial(ExportPython, data))
    cmds.setParent("..")
    Load(data, listUI)
