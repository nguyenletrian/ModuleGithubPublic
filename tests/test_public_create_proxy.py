"""Proxy creation uses explicit mesh/skin commands and preserves current mode."""
import ast
from pathlib import Path
import unittest
from unittest.mock import Mock, call

ROOT = Path(__file__).resolve().parents[1]


def load_callback(path, name, scope):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(nodes) == 1
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), scope)
    return scope[name]


class CreateProxyTests(unittest.TestCase):
    def setUp(self):
        self.cmds = Mock()
        self.source = "|Rig|source"
        self.proxy = "|Rig|source1"
        self.selection = [self.source + ".f[1]", self.source + ".f[2]"]
        self.session = {}
        def ls(*args, **kw):
            if kw.get("selection"):
                return self.selection[:]
            if kw.get("type") == "skinCluster":
                return ["sourceSkin"]
            if args[0] == self.selection:
                return self.selection[:]
            if args[0] == "source1":
                return [self.proxy]
            if args[0] == self.proxy + ".vtx[*]":
                return [self.proxy + ".vtx[0]"]
            raise AssertionError(args)
        self.cmds.ls.side_effect = ls
        self.cmds.polyListComponentConversion.return_value = self.selection[:]
        self.cmds.nodeType.return_value = "transform"
        self.cmds.listHistory.return_value = ["sourceSkin"]
        self.cmds.duplicate.return_value = ["source1"]
        self.cmds.polyEvaluate.return_value = 4
        self.cmds.cluster.return_value = ["cluster1", "handle1"]
        self.cmds.xform.return_value = [2, 0, 0]
        self.cmds.skinCluster.return_value = ["targetSkin"]
        self.create = load_callback("Libs/NLTA_Proxy.py", "_createProxyMesh", {
            "cmds": self.cmds, "session": self.session,
            "_proxyInfluencePaths": lambda s: ["|Rig|joint1", "|Rig|joint2"]})

    def test_proxy_binds_and_copies_explicitly(self):
        self.assertEqual(self.create(), self.proxy)
        self.cmds.delete.assert_any_call([self.proxy+".f[0]", self.proxy+".f[3]"])
        self.cmds.skinCluster.assert_called_once()
        self.assertEqual(self.cmds.skinCluster.call_args.args,
                         (["|Rig|joint1", "|Rig|joint2"], self.proxy))
        self.cmds.copySkinWeights.assert_called_once_with(
            sourceSkin="sourceSkin", destinationSkin="targetSkin",
            noMirror=True, surfaceAssociation="closestPoint",
            influenceAssociation=["name", "closestJoint"])
        self.cmds.select.assert_called_once_with(self.selection, replace=True)
        self.assertEqual(self.session["mesh"], self.proxy)
        self.cmds.setToolTo.assert_not_called()
        self.cmds.selectMode.assert_not_called()

    def test_mirror_proxy_retains_closest_component_copy(self):
        self.assertEqual(self.create("x"), self.proxy)
        self.cmds.polyMirrorFace.assert_called_once_with(
            self.proxy, cutMesh=True, axis=0, axisDirection=1, mergeMode=0)
        self.assertEqual(self.cmds.copySkinWeights.call_args.kwargs["surfaceAssociation"],
                         "closestComponent")
        self.cmds.select.assert_called_once_with(self.selection, replace=True)
        self.cmds.joint.assert_not_called()

    def test_unskinned_source_creates_only_geometry(self):
        self.cmds.listHistory.return_value = []
        self.assertEqual(self.create(), self.proxy)
        self.cmds.skinCluster.assert_not_called()
        self.cmds.copySkinWeights.assert_not_called()

    def test_commandboard_proxy_does_not_activate_paint(self):
        dispatch = load_callback("UIs/SkinningTools/NLTA_Skinning_CommandBoard.py",
                                 "dispatch", {"cmds": self.cmds})
        board = Mock()
        callback = Mock(return_value="proxy")
        for action in ("proxy/proxy/Proxy", "proxy/proxy/Proxy X"):
            self.assertEqual(dispatch(board, action, callback), "proxy")
        board.activate_paint.assert_not_called()
        self.cmds.currentCtx.assert_not_called()


if __name__ == "__main__":
    unittest.main()
