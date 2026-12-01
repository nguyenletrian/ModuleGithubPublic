"""Regression: Paste Proxy adds all missing source influences before copying."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, call

SOURCE = Path(__file__).resolve().parents[1] / "Libs/NLTA_Proxy.py"


def load(names, scope):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    methods = [node for node in tree.body
               if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(methods) == len(names)
    exec(compile(ast.Module(body=methods, type_ignores=[]),
                 str(SOURCE), "exec"), scope)
    return scope


class ProxyInfluencesTests(unittest.TestCase):
    def test_add_all_missing_by_dag_path_with_zero_weight(self):
        cmds = Mock()
        cmds.objExists.return_value = True
        cmds.getAttr.side_effect = lambda plug: plug == "|Rig|A|joint.liw"
        bound = {
            "source": ["|Rig|A|joint", "|Rig|B|joint", "|Rig|zeroWeightJoint"],
            "target": ["|Rig|B|joint"],
        }
        env = load({"_ensureProxyInfluences"}, {
            "cmds": cmds, "_proxyInfluencePaths": lambda s: bound[s]})
        self.assertEqual(env["_ensureProxyInfluences"]("source", "target"),
                         ["|Rig|A|joint", "|Rig|zeroWeightJoint"])
        self.assertEqual(cmds.skinCluster.call_args_list, [
            call("target", edit=True, addInfluence="|Rig|A|joint",
                 weight=0.0, lockWeights=True),
            call("target", edit=True, addInfluence="|Rig|zeroWeightJoint",
                 weight=0.0, lockWeights=False)])
        cmds.setAttr.assert_not_called()

    def test_already_bound_is_not_added(self):
        cmds = Mock()
        env = load({"_ensureProxyInfluences"}, {
            "cmds": cmds, "_proxyInfluencePaths": lambda s: ["|Rig|joint"]})
        self.assertEqual(env["_ensureProxyInfluences"]("source", "target"), [])
        cmds.skinCluster.assert_not_called()

    def test_whole_mesh_adds_influences_before_each_copy(self):
        cmds = Mock()
        cmds.ls.return_value = ["meshA", "meshB"]
        cmds.nodeType.return_value = "transform"
        events = []
        cmds.copySkinWeights.side_effect = lambda **kw: events.append(
            ("copy", kw["destinationSkin"], kw["influenceAssociation"]))
        env = load({"pastProxy"}, {
            "cmds": cmds, "session": {"mesh": "proxy"},
            "_getSkin": lambda mesh: mesh + "Skin",
            "_ensureProxyInfluences": lambda source, target: events.append(
                ("add", source, target)),
        })
        env["pastProxy"]()
        self.assertEqual(events, [
            ("add", "proxySkin", "meshASkin"),
            ("copy", "meshASkin", ["name", "closestJoint", "oneToOne"]),
            ("add", "proxySkin", "meshBSkin"),
            ("copy", "meshBSkin", ["name", "closestJoint", "oneToOne"])])
        cmds.select.assert_called_once_with(["meshA", "meshB"], replace=True)

    def test_component_backup_is_taken_after_influences_added(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                  and n.name == "_copySkinSelected")
        calls = [(n.func.id if isinstance(n.func, ast.Name) else n.func.attr,
                  n.lineno)
                 for n in ast.walk(fn) if isinstance(n, ast.Call)
                 and isinstance(n.func, (ast.Name, ast.Attribute))]
        lines = dict(calls)
        self.assertLess(lines["_ensureProxyInfluences"], lines["getWeights"])
        self.assertLess(lines["getWeights"], lines["copySkinWeights"])
        self.assertLess(lines["copySkinWeights"], lines["setWeights"])
        copy = next(n for n in ast.walk(fn) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "copySkinWeights")
        association = next(k.value for k in copy.keywords
                           if k.arg == "influenceAssociation")
        self.assertEqual(ast.literal_eval(association)[0], "name")


if __name__ == "__main__":
    unittest.main()
