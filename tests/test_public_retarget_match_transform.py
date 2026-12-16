"""Offline contracts for Match Transform and legacy alignment compatibility."""
import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
STEP = ROOT / "UIs/RetargetSteps/Retarget_MatchTransform.py"


def scope(*names, **dependencies):
    tree = ast.parse(STEP.read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body
                 if isinstance(node, ast.FunctionDef)}
    env = dict(dependencies)
    module = ast.Module(body=[functions[name] for name in names],
                        type_ignores=[])
    exec(compile(module, str(STEP), "exec"), env)
    return env


class MatchTransformTests(unittest.TestCase):
    def test_copies_full_live_matrix_in_pair_order(self):
        matrix = [2, 0, 0, 0, 0, 0, -2, 0, 0, 2, 0, 0, 3, 5, 7, 1]
        values = {"REF:A": matrix[:], "Rig:B": [0] * 16, "Rig:C": [0] * 16}
        calls = []

        def xform(node, **kw):
            self.assertTrue(kw["worldSpace"])
            if kw.get("query"):
                self.assertTrue(kw["matrix"])
                calls.append(("query", node))
                return values[node][:]
            calls.append(("apply", node))
            values[node] = kw["matrix"][:]

        env = scope("PairData", "_mirror_name", "_mirror_pair", "Run", re=re,
                    _namespace=lambda role, context: role,
                    rt=SimpleNamespace(resolve=lambda ns, name: ns + ":" + name,
                                       leaf=lambda node: node.split(":")[-1]),
                    cmds=SimpleNamespace(xform=xform))
        result = env["Run"]({"pairs": [
            {"from": "A", "to": "B"},
            {"from_role": "Rig", "from": "B", "to": "C"}]}, {})
        self.assertEqual(result, {"matched": 2})
        self.assertEqual(values["Rig:C"], matrix)
        self.assertEqual(calls, [("query", "REF:A"), ("apply", "Rig:B"),
                                 ("query", "Rig:B"), ("apply", "Rig:C")])

    def test_optional_mirror_uses_opposite_source_matrix(self):
        values = {"REF:L_Arm": [1] * 16, "REF:R_Arm": [2] * 16,
                  "Rig:L_Arm": [0] * 16, "Rig:R_Arm": [0] * 16}
        calls = []

        def resolve(ns, name):
            node = ns + ":" + name
            if node not in values:
                raise ValueError("missing: " + node)
            return node

        def xform(node, **kw):
            if kw.get("query"):
                return values[node][:]
            calls.append(node)
            values[node] = kw["matrix"][:]

        env = scope("PairData", "_mirror_name", "_mirror_pair", "Run", re=re,
                    _namespace=lambda role, context: role,
                    rt=SimpleNamespace(resolve=resolve, leaf=lambda node: node.split(":")[-1]),
                    cmds=SimpleNamespace(xform=xform))
        run = env["Run"]
        left = {"from": "L_Arm", "to": "L_Arm"}
        right = {"from": "R_Arm", "to": "R_Arm"}
        self.assertEqual(run({"pairs": [left]}, {}), {"matched": 2})
        self.assertEqual(values["Rig:R_Arm"], values["REF:R_Arm"])
        self.assertEqual(calls, ["Rig:L_Arm", "Rig:R_Arm"])
        calls.clear()
        self.assertEqual(run({"pairs": [left, right]}, {}), {"matched": 2})
        self.assertEqual(calls, ["Rig:L_Arm", "Rig:R_Arm"])
        calls.clear()
        self.assertEqual(run({"pairs": [dict(left, mirror=False)]}, {}), {"matched": 1})
        self.assertEqual(calls, ["Rig:L_Arm"])
        del values["REF:R_Arm"]
        self.assertEqual(run({"pairs": [left]}, {}), {"matched": 1})

    def test_new_picker_replaces_legacy_but_preserves_existing_profiles(self):
        ui = (ROOT / "UIs/Retarget.py").read_text(encoding="utf-8")
        self.assertIn('("MatchTransform", "Retarget_MatchTransform.py")', ui)
        self.assertIn('STEP_MAP = dict(STEP_FILES, Rotate="Retarget_Rotate.py")', ui)
        self.assertNotIn('("Rotate", "Retarget_Rotate.py"),', ui)
        env = scope("PairData", "DefaultSetting", "Fields")
        self.assertEqual(env["DefaultSetting"]()["pairs"], [
            {"from_role": "REF", "from": "", "to_role": "Rig", "to": "", "mirror": True}])
        self.assertEqual(env["Fields"](), [
            ("Transform Pairs", "pairs", "match_rotate_pairs")])


if __name__ == "__main__":
    unittest.main()
