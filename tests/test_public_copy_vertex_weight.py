"""Copy Weight must resolve each mesh, not the active Maya paint session."""
import ast
from pathlib import Path
import re
import types
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
A = "|Rig|A"
B = "|Rig|B"
C = "|Rig|C"
J1 = "|Rig|j1"
J2 = "|Rig|j2"
J3 = "|Rig|j3"


def load_function(path, name, env):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[func], type_ignores=[]), path, "exec"), env)
    return env[name]


class CopyWeightTests(unittest.TestCase):
    def setUp(self):
        self.cmds = Mock()
        self.bound = {"sa": [J1, J2], "sb": [J2, J3], "sc": [J1, J2]}
        self.settings = {j + ".liw": 1 for j in (J1, J2, J3)}
        for skin in self.bound:
            self.settings.update({skin + ".maintainMaxInfluences": 1,
                                  skin + ".normalizeWeights": 1})
        self.writes = []
        self.cmds.objExists.side_effect = lambda p: p in self.settings
        self.cmds.getAttr.side_effect = lambda p, **kw: (
            True if kw.get("settable") else self.settings[p])
        self.cmds.setAttr.side_effect = lambda p, v: self.settings.__setitem__(p, v)
        self.cmds.nodeType.return_value = "joint"
        self.cmds.skinCluster.side_effect = lambda s, **kw: self.bound[s].append(kw["addInfluence"])
        def percent(s, vertices, **kw):
            if kw.get("query"):
                return {J1: .75, J2: .25}[kw["transform"]]
            self.writes.append((s, vertices, dict(kw["transformValue"]), kw["normalize"]))
        self.cmds.skinPercent.side_effect = percent
        def fn(s):
            return types.SimpleNamespace(influenceObjects=lambda: [
                types.SimpleNamespace(fullPathName=lambda j=j: j) for j in self.bound[s]])
        self.copy = load_function("Libs/NLTA_Skinning.py", "CopyVertexWeights", {
            "cmds": self.cmds, "re": re,
            "GetSkinCluster": lambda mesh: {A: "sa", B: "sb", C: "sc"}.get(mesh),
            "getSkinClusterFn": fn,
        })

    def test_cross_mesh_exact_weights_add_missing_and_restore_locks(self):
        before = dict(self.settings)
        self.assertEqual(self.copy([A+".vtx[0]", B+".vtx[1]", B+".vtx[2]", C+".vtx[3]"]), 3)
        self.assertEqual(self.writes, [
            ("sb", [B+".vtx[1]", B+".vtx[2]"], {J1:.75, J2:.25, J3:0.0}, False),
            ("sc", [C+".vtx[3]"], {J1:.75, J2:.25}, False)])
        self.cmds.skinCluster.assert_called_once_with("sb", edit=True, addInfluence=J1,
                                                      weight=0.0, lockWeights=False)
        self.assertEqual(self.settings, before)
        self.cmds.undoInfo.assert_any_call(openChunk=True, chunkName="Copy Vertex Weight")
        self.cmds.undoInfo.assert_called_with(closeChunk=True)

    def test_same_mesh(self):
        self.assertEqual(self.copy([A+".vtx[0]", A+".vtx[1]"]), 1)
        self.assertEqual(self.writes[0][2], {J1:.75, J2:.25})
        self.cmds.skinCluster.assert_not_called()

    def test_unskinned_destination_stops_before_changes(self):
        self.assertEqual(self.copy([A+".vtx[0]", B+".vtx[1]", "|Other.vtx[2]"]), 0)
        self.cmds.skinPercent.assert_not_called()
        self.cmds.skinCluster.assert_not_called()
        self.cmds.setAttr.assert_not_called()

    def test_brush_callback_no_native_clipboard(self):
        self.cmds.ls.return_value = [A+".vtx[0]", B+".vtx[1]"]
        callback = load_function("Libs/NLTA_Brush.py", "CopyWeight", {
            "cmds": self.cmds, "NLTA_Skinning": types.SimpleNamespace(CopyVertexWeights=self.copy)})
        self.assertEqual(callback(), 1)
        self.cmds.ls.assert_called_once_with(orderedSelection=True, flatten=True, long=True)
        self.cmds.repeatLast.assert_called_once_with(
            addCommand='python("import NLTA_Brush; NLTA_Brush.CopyWeight(registerRepeat=False)")',
            addCommandLabel="Copy Vertex Weight")
        self.cmds.repeatLast.side_effect = RuntimeError("Cannot register during Repeat Last")
        # Simulate G repeatedly on the current selection. No registration
        # must occur from the repeated command itself.
        self.assertEqual(callback(registerRepeat=False), 1)
        self.assertEqual(callback(registerRepeat=False), 1)
        self.cmds.repeatLast.assert_called_once()
        self.assertEqual(len(self.writes), 3)
        self.cmds.select.assert_not_called()
        self.cmds.artAttrSkinPaintCtx.assert_not_called()

    def test_registration_failure_does_not_fail_successful_copy(self):
        self.cmds.ls.return_value = [A+".vtx[0]", B+".vtx[1]"]
        self.cmds.repeatLast.side_effect = RuntimeError("Maya command error")
        callback = load_function("Libs/NLTA_Brush.py", "CopyWeight", {
            "cmds": self.cmds, "NLTA_Skinning": types.SimpleNamespace(CopyVertexWeights=self.copy)})
        self.assertEqual(callback(), 1)
        self.assertEqual(len(self.writes), 1)
        self.cmds.warning.assert_called_once_with(
            "Copy Weight succeeded; Repeat Last registration failed: Maya command error")


if __name__ == "__main__":
    unittest.main()
