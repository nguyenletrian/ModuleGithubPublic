"""Calculate a target root scale using corresponding vertex distances and known heights."""
import os
import uuid
import math
import inspect
import textwrap

import maya.cmds as cmds
import NLTA_General

LABEL = "Measure Scale By Height Ratio"


def DefaultSetting(path, *args):
    module = os.path.splitext(os.path.basename(__file__))[0]
    ident = uuid.uuid4().hex
    return {"ext": "json", "path": os.path.join(path, module + "_" + ident + ".json"),
            "moduleName": module, "order": 0, "title": LABEL, "name": LABEL, "id": ident}


def _path(data):
    record = NLTA_General.JsonGetByID({
        "path": os.path.join(data["sceneDataPath"], "ScenePatternData.json"), "id": data["id"]})
    return record["path"]


def _read(data):
    path = _path(data)
    if not os.path.isfile(path):
        return {}
    records = NLTA_General.readJsonFile(path) or []
    return records[0] if records else {}


def _ratio_distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def _ratio_scale(d1, d2, h1, h2, scale2):
    if not all(math.isfinite(v) and v > 0 for v in (d1, d2, h1, h2)):
        raise ValueError("Distances and heights must be positive finite numbers.")
    if not all(math.isfinite(v) and v != 0 for v in scale2):
        raise ValueError("Root 2 scale must be finite and nonzero on all axes.")
    factor = (d1 / d2) * (h2 / h1)
    result = tuple(v * factor for v in scale2)
    if not all(math.isfinite(v) and v != 0 for v in result):
        raise ValueError("Calculated scale is invalid.")
    return factor, result


def _ratio_root(name):
    nodes = cmds.ls(name, long=True) or [] if name else []
    if len(nodes) != 1 or not cmds.objectType(nodes[0], isAType="transform"):
        raise ValueError("Pick one unique root transform or joint: " + str(name))
    return nodes[0]


def _ratio_vertex(name):
    nodes = cmds.ls(name, long=True, flatten=True) or [] if name else []
    if len(nodes) != 1 or cmds.filterExpand(nodes, selectionMask=31) is None:
        raise ValueError("Pick exactly one polygon vertex: " + str(name))
    return nodes[0]


def CalculateScale(data):
    root1 = _ratio_root(data.get("root1", ""))
    root2 = _ratio_root(data.get("root2", ""))
    if root1 == root2 or root1.startswith(root2 + "|") or root2.startswith(root1 + "|"):
        raise ValueError("Root 1 and Root 2 must be independent transforms.")
    vertex1 = _ratio_vertex(data.get("vertex1", ""))
    vertex2 = _ratio_vertex(data.get("vertex2", ""))
    if vertex1 == vertex2:
        raise ValueError("Pick a different corresponding vertex for each object.")
    h1 = float(data["height1"])
    h2 = float(data["height2"])
    # World scale pivot is the center of uniform scaling.
    p1 = cmds.xform(root1, q=True, ws=True, scalePivot=True)
    p2 = cmds.xform(root2, q=True, ws=True, scalePivot=True)
    d1 = _ratio_distance(p1, cmds.pointPosition(vertex1, world=True))
    d2 = _ratio_distance(p2, cmds.pointPosition(vertex2, world=True))
    # The artist supplies the current uniform scales at which the vertices are measured.
    s1 = float(data.get("scale1", 1.0))
    s2 = float(data.get("scale2", 1.0))
    if not all(math.isfinite(v) and v > 0 for v in (s1, s2)):
        raise ValueError("Current scales must be positive finite numbers.")
    # d1 already contains the reference's current scale; do not multiply it twice.
    factor, result = _ratio_scale(d1, d2, h1, h2, (s2, s2, s2))
    return {"root1": root1, "root2": root2, "vertex1": vertex1, "vertex2": vertex2,
            "distance1": d1, "distance2": d2, "scale1": s1, "scale2": s2,
            "factor": factor, "result_scale": result, "target_distance": d1 * h2 / h1}


def ApplyScale(data):
    result = CalculateScale(data)
    root = result["root2"]
    plugs = [root + ".scale" + axis for axis in "XYZ"]
    # Do not overwrite locked, animated or otherwise connected scale channels.
    for plug in plugs:
        if (not cmds.getAttr(plug, settable=True)
                or cmds.listConnections(plug, source=True, destination=False)):
            raise RuntimeError("Scale channel is locked or driven: " + plug)
    cmds.setAttr(root + ".scale", *result["result_scale"], type="double3")
    actual = _ratio_distance(cmds.xform(root, q=True, ws=True, scalePivot=True),
                             cmds.pointPosition(result["vertex2"], world=True))
    result["actual_distance"] = actual
    result["distance_error"] = abs(actual - result["target_distance"])
    if not math.isclose(actual, result["target_distance"], rel_tol=1e-5, abs_tol=1e-6):
        cmds.warning("Measure Scale By Height Ratio: measured distance does not match target; "
                     "check the mesh's dependency on Root 2 and pose.")
    print("[Measure Scale By Height Ratio]", result)
    return result


def Run(data, *args):
    return ApplyScale(_read(data))


def ExportPython(data, *args):
    record = _read(data)
    if not record:
        cmds.warning("Measure Scale By Height Ratio: save inputs before exporting.")
        return None
    functions = (_ratio_distance, _ratio_scale, _ratio_root, _ratio_vertex, CalculateScale, ApplyScale)
    source = "\n\n".join(inspect.getsource(fn).rstrip() for fn in functions)
    script = ("def main():\n    import math\n    import maya.cmds as cmds\n\n"
              + textwrap.indent(source, "    ")
              + "\n\n    SCALE_DATA = " + repr(record)
              + "\n    ApplyScale(SCALE_DATA)\n\n"
              + 'if __name__ == "__main__":\n    main()\n')
    compile(script, "<ScaleByHeightRatio>", "exec")
    path = os.path.join(os.path.dirname(_path(data)), "Python_Scene_Pattern_ToolScaleByHeightRatio.py")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write(script)
    return path


def Form(data, *args):
    form = NLTA_General.LoadModule("Scene_Form").Create(data)
    Load(data, form["listUI"])


def Load(data, listUI, *args):
    for child in cmds.layout(listUI, q=True, childArray=True) or []:
        cmds.deleteUI(child)
    saved = _read(data)
    inputs, outputs = {}, {}
    layout = cmds.columnLayout(parent=listUI, adjustableColumn=True, rowSpacing=4)

    def read_inputs():
        return {key: (cmds.floatField(ui, q=True, value=True) if key.startswith(("height", "scale"))
                      else cmds.textField(ui, q=True, text=True).strip())
                for key, ui in inputs.items()}

    def fmt(values):
        return ", ".join("{:.9g}".format(v) for v in values)

    def clear_result(*unused):
        for ui in outputs.values():
            cmds.textField(ui, e=True, text="")

    def show(result):
        for key, ui in outputs.items():
            value = result[key]
            cmds.textField(ui, e=True, text=fmt(value) if isinstance(value, (tuple, list))
                           else "{:.9g}".format(value))

    def pick(key, *unused):
        selection = cmds.ls(selection=True, long=True, flatten=True) or []
        try:
            if len(selection) != 1:
                raise ValueError("Select exactly one " + ("root." if key.startswith("root") else "vertex."))
            node = _ratio_root(selection[0]) if key.startswith("root") else _ratio_vertex(selection[0])
            cmds.textField(inputs[key], e=True, text=node)
            clear_result()
        except (ValueError, RuntimeError) as exc:
            cmds.warning(str(exc))

    def save(*unused):
        NLTA_General.writeJsonFile(_path(data), [read_inputs()])

    def calculate(*unused):
        clear_result()
        try:
            result = CalculateScale(read_inputs())
            show(result)
            return result
        except (ValueError, RuntimeError, TypeError, KeyError) as exc:
            cmds.warning(str(exc))

    def run(*unused):
        if calculate() is None:
            return
        try:
            save()
            return Run(data)
        except (ValueError, RuntimeError, TypeError, KeyError) as exc:
            cmds.warning(str(exc))

    def export(*unused):
        if calculate() is not None:
            save()
            return ExportPython(data)

    for number in (1, 2):
        suffix = str(number)
        cmds.text(parent=layout, label="Object " + suffix, align="left")
        for label, prefix in (("Root", "root"), ("Vertex", "vertex")):
            key = prefix + suffix
            row = cmds.rowLayout(parent=layout, numberOfColumns=3, adjustableColumn=2,
                                 columnWidth3=(65, 265, 30))
            cmds.text(parent=row, label=label)
            inputs[key] = cmds.textField(parent=row, text=saved.get(key, ""), changeCommand=clear_result)
            cmds.button(parent=row, label="->", command=lambda *a, k=key: pick(k))
        row = cmds.rowLayout(parent=layout, numberOfColumns=2, adjustableColumn=2)
        cmds.text(parent=row, label="Height (cm)", width=100)
        key = "height" + suffix
        inputs[key] = cmds.floatField(parent=row, value=float(saved.get(key, 170.0 if number == 1 else 169.0)),
                                      minValue=0.001, precision=3, changeCommand=clear_result)
        row = cmds.rowLayout(parent=layout, numberOfColumns=2, adjustableColumn=2)
        cmds.text(parent=row, label="Current Scale", width=100)
        key = "scale" + suffix
        inputs[key] = cmds.floatField(parent=row, value=float(saved.get(key, 1.0)),
                                      precision=9, changeCommand=clear_result)
        cmds.separator(parent=layout, height=8, style="in")

    for label, key in (("Distance 1", "distance1"), ("Distance 2", "distance2"),
                       ("Target Distance 2", "target_distance"), ("Scale Multiplier", "factor"),
                       ("Result Scale XYZ", "result_scale")):
        row = cmds.rowLayout(parent=layout, numberOfColumns=2, adjustableColumn=2)
        cmds.text(parent=row, label=label, width=125, align="left")
        outputs[key] = cmds.textField(parent=row, editable=False)
    row = cmds.rowLayout(parent=layout, numberOfColumns=4, adjustableColumn=1)
    cmds.button(parent=row, label="Calculate", command=calculate, width=90)
    cmds.button(parent=row, label="Save", command=save, width=70)
    cmds.button(parent=row, label="Run", command=run, width=70)
    cmds.button(parent=row, label="Export Py", command=export, width=90)
    cmds.text(parent=layout, label="Enter current scales manually; Calculate = preview only.", align="left")
    cmds.text(parent=layout, label="Run applies XYZ to Root 2. Update Scale 2 before recalculating.", align="left")
