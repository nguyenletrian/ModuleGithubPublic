"""Offline checks for shared ControlShape import/export and selection."""
import ast
from pathlib import Path
import types
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Libs/NLTA_Control.py"


def load(names, env):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), env)
    return env


class ControlShapeTests(unittest.TestCase):
    def test_selection_includes_shape_parent_not_unselected_controls(self):
        cmds = Mock()
        cmds.ls.return_value = ["|Rig|A|AShape.cv[2]", "|Rig|B", "|Rig|A"]
        cmds.nodeType.side_effect = lambda n: "nurbsCurve" if n.endswith("AShape") else "transform"
        cmds.listRelatives.return_value = ["|Rig|A"]
        env = load({"_selectedCurveControls"}, {"cmds": cmds})
        self.assertEqual(env["_selectedCurveControls"](), ["|Rig|A", "|Rig|B"])
        cmds.ls.return_value = []
        self.assertIsNone(env["_selectedCurveControls"]())
        cmds.ls.return_value = ["joint1"]
        cmds.nodeType.return_value = "joint"
        cmds.nodeType.side_effect = None
        self.assertEqual(env["_selectedCurveControls"](), [])

    def test_renamed_shape_pairs_without_duplication(self):
        cmds = Mock()
        env = load({"_matchCurveShapes"}, {
            "cmds": cmds,
            "_curveShapes": lambda c: [c+"|newName"],
            "_curveStructureMatches": lambda s, d: False})
        self.assertEqual(env["_matchCurveShapes"]("|Rig|A", {"oldName": {}}),
                         {"oldName": "|Rig|A|newName"})

    def test_ambiguous_shape_is_not_duplicated(self):
        cmds = Mock()
        env = load({"_matchCurveShapes"}, {
            "cmds": cmds,
            "_curveShapes": lambda c: [c+"|new1", c+"|new2"],
            "_curveStructureMatches": lambda s, d: True})
        self.assertEqual(env["_matchCurveShapes"]("|Rig|A", {"old1": {}, "old2": {}}), {})
        cmds.warning.assert_called_once()

    def test_both_import_buttons_use_same_function(self):
        cmds = Mock()
        cmds.fileDialog2.return_value = ["custom.json"]
        importer = Mock(return_value=3)
        import os
        env = load({"QuickImportCurve", "ImportCurveFromFile"}, {
            "cmds": cmds, "os": os, "_importCurveData": importer})
        self.assertEqual(env["QuickImportCurve"]({"sceneDataPath": "folder"}), 3)
        importer.assert_called_with(os.path.join("folder", "dataCurveShape.json"))
        self.assertEqual(env["ImportCurveFromFile"](), 3)
        importer.assert_called_with("custom.json")

    def test_import_only_selected_controller_or_all_without_selection(self):
        cmds = Mock()
        cmds.ls.return_value = ["A"]
        record = {"curveData": {"shape": {"pointData": {"controlPoints[0]": [1,2,3]}}}}
        general = types.SimpleNamespace(readJsonFile=lambda p: {"A": record, "B": record})
        selected = Mock(return_value=["A"])
        display = Mock()
        env = load({"_importCurveData", "_curvePoints"}, {
            "cmds": cmds, "os": types.SimpleNamespace(path=types.SimpleNamespace(isfile=lambda p: True)),
            "NLTA_General": general, "_selectedCurveControls": selected,
            "_resolveCurveControl": lambda n: n,
            "_matchCurveShapes": lambda c, d: {"shape": c+"|shape"},
            "_curveStructureMatches": lambda s, d: True,
            "_applyCurveDisplay": display})
        self.assertEqual(env["_importCurveData"]("shape.json"), 1)
        cmds.xform.assert_called_once_with("A|shape.cv[0]", objectSpace=True, translation=[1,2,3])
        cmds.xform.reset_mock()
        selected.return_value = None
        self.assertEqual(env["_importCurveData"]("shape.json"), 2)
        self.assertEqual(cmds.xform.call_count, 2)

    def test_switchikfk_dependency_is_lazy(self):
        tree = ast.parse((ROOT / "UIs/ScenePattern/Scene_Pattern_SwitchIKFK.py").read_text())
        self.assertFalse(any(isinstance(n, ast.Import) and
                             any(a.name == "SnapIKFK" for a in n.names) for n in tree.body))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "BuildLegacySwitchIKFK")
        self.assertTrue(any(isinstance(n, ast.Import) and
                            any(a.name == "SnapIKFK" for a in n.names) for n in fn.body))


if __name__ == "__main__":
    unittest.main()
