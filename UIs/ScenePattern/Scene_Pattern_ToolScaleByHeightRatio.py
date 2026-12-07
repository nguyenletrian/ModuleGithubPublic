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


def _ratio_scale(d1, d2, h1, h2, scale1, scale2):
    if not all(math.isfinite(v) and v > 0 for v in (d1, d2, h1, h2, scale1, scale2)):
        raise ValueError("Distances, heights and input scales must be positive finite numbers.")
    scaled1 = d1 * scale1
    scaled2 = d2 * scale2
    target = scaled1 * (h2 / h1)
    factor = target / scaled2
    new_scale = target / d2
    if not all(math.isfinite(v) and v > 0 for v in (scaled1, scaled2, target, factor, new_scale)):
        raise ValueError("Calculated scale is invalid.")
    return factor, (new_scale, new_scale, new_scale), scaled1, scaled2, target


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


def MeasureDistance(root_name, vertex_name):
    """Measure in the current scene, storing centimeters across Maya unit settings."""
    root = _ratio_root(root_name)
    vertex = _ratio_vertex(vertex_name)
    pivot = cmds.xform(root, q=True, ws=True, scalePivot=True)
    point = cmds.pointPosition(vertex, world=True)
    unit = cmds.currentUnit(q=True, linear=True)
    to_cm = {"mm": 0.1, "cm": 1.0, "m": 100.0, "km": 100000.0,
             "in": 2.54, "ft": 30.48, "yd": 91.44, "mi": 160934.4}
    if unit not in to_cm:
        raise ValueError("Unsupported scene linear unit: " + unit)
    distance = _ratio_distance(pivot, point) * to_cm[unit]
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("Measured distance must be positive.")
    return distance


def CalculateScale(data):
    """Use saved numeric measurements only, even if both original scenes are closed."""
    d1 = float(data.get("distance1", 0.0))
    d2 = float(data.get("distance2", 0.0))
    h1 = float(data["height1"])
    h2 = float(data["height2"])
    s1 = float(data.get("scale1", 1.0))
    s2 = float(data.get("scale2", 1.0))
    # Input scales are hypothetical multipliers of the stored base measurements.
    factor, result, scaled1, scaled2, target = _ratio_scale(d1, d2, h1, h2, s1, s2)
    return {"distance1": d1, "distance2": d2, "scale1": s1, "scale2": s2,
            "scaled_distance1": scaled1, "scaled_distance2": scaled2,
            "factor": factor, "result_scale": result, "target_distance": target}


def ApplyScale(data):
    result = CalculateScale(data)
    # Only the destination root must exist at apply time. Neither vertex nor Root 1 is needed.
    root = _ratio_root(data.get("root2", ""))
    plugs = [root + ".scale" + axis for axis in "XYZ"]
    for plug in plugs:
        if (not cmds.getAttr(plug, settable=True)
                or cmds.listConnections(plug, source=True, destination=False)):
            raise RuntimeError("Scale channel is locked or driven: " + plug)
    cmds.setAttr(root + ".scale", *result["result_scale"], type="double3")
    result["root2"] = root
    print("[Measure Scale By Height Ratio]", result)
    return result


def Run(data, *args):
    return ApplyScale(_read(data))


def ExportPython(data, *args):
    record = _read(data)
    if not record:
        cmds.warning("Measure Scale By Height Ratio: save inputs before exporting.")
        return None
    functions = (_ratio_scale, _ratio_root, CalculateScale, ApplyScale)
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
        return {key: (cmds.floatField(ui, q=True, value=True) if key.startswith(("height", "scale", "distance"))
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

    def measure(number, *unused):
        suffix = str(number)
        try:
            record = read_inputs()
            value = MeasureDistance(record["root" + suffix], record["vertex" + suffix])
            cmds.floatField(inputs["distance" + suffix], e=True, value=value)
            clear_result()
            # Persist partial measurements, including the entered height and scale.
            save()
            print("[Measure Scale By Height Ratio] Object {}: {:.12g} cm".format(number, value))
            return value
        except (ValueError, RuntimeError, TypeError, KeyError, OSError) as exc:
            cmds.warning(str(exc))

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
            result = Run(data)
            show(result)
            return result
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
        cmds.text(parent=row, label="Scale (Input)", width=100)
        key = "scale" + suffix
        inputs[key] = cmds.floatField(parent=row, value=float(saved.get(key, 1.0)),
                                      precision=9, changeCommand=clear_result)
        row = cmds.rowLayout(parent=layout, numberOfColumns=3, adjustableColumn=2)
        cmds.text(parent=row, label="Distance (cm)", width=100)
        key = "distance" + suffix
        inputs[key] = cmds.floatField(parent=row, value=float(saved.get(key, 0.0)),
                                      minValue=0.0, precision=9, changeCommand=clear_result)
        cmds.button(parent=row, label="Measure", width=75, command=lambda *a, n=number: measure(n))
        cmds.separator(parent=layout, height=8, style="in")

    for label, key in (("Scaled Distance 1", "scaled_distance1"), ("Scaled Distance 2", "scaled_distance2"),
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
    cmds.text(parent=layout, label="Measure base distances at scale 1; input scales are virtual.", align="left")
    cmds.text(parent=layout, label="Calculate uses saved numbers; no scene objects required.", align="left")
    cmds.text(parent=layout, label="Run applies absolute scale to Root 2 only.", align="left")
