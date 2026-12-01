"""Offline AS Support path and export regressions."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch, Mock

SOURCE = Path(__file__).resolve().parents[1] / "UIs" / "ASSupport.py"


class ASSupportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.scene = Path(self.temp.name) / "Character.ma"
        self.cmds = Mock()
        self.cmds.file.return_value = str(self.scene)
        self.cmds.ls.side_effect = lambda *args, **kw: (
            ["|FaceGroup|FaceFitSkeleton"] if args else [])
        self.cmds.columnLayout.return_value = False
        maya = types.ModuleType("maya")
        maya.cmds = self.cmds
        maya.mel = Mock()
        spec = importlib.util.spec_from_file_location("as_support_test", SOURCE)
        self.module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"maya": maya, "maya.cmds": maya.cmds,
                                     "maya.mel": maya.mel}):
            spec.loader.exec_module(self.module)

    def test_export_scene_relative_path_and_flags(self):
        expected = self.scene.parent / "ASData" / "FacialGuide.ma"
        with patch.object(self.module, "syncFacialSkinCluster") as sync:
            self.assertEqual(self.module.exportFacialGuide(), str(expected))
            sync.assert_called_once_with("|FaceGroup|FaceFitSkeleton")
        self.assertTrue(expected.parent.is_dir())
        args, flags = self.cmds.file.call_args
        self.assertEqual(args, (str(expected),))
        self.assertTrue(flags["exportSelected"])
        self.assertFalse(flags["constructionHistory"])
        self.assertNotIn("inputConnections", flags)
        self.cmds.select.assert_called_with(clear=True)

    def test_unsaved_scene(self):
        self.cmds.file.return_value = ""
        with self.assertRaisesRegex(RuntimeError, "Save the Maya scene"):
            self.module.exportFacialGuide()

    def test_import_missing_file_no_dialog(self):
        self.cmds.ls.side_effect = None
        self.cmds.ls.return_value = []
        with self.assertRaisesRegex(RuntimeError, "Facial Guide file not found"):
            self.module.importFacialGuide()
        self.cmds.fileDialog2.assert_not_called()

    def _faceSetup(self, history=(), nameTaken=False):
        guide = "|FaceGroup|FaceFitSkeleton"
        attrs = {"Face": "faceMesh", "SkinCluster": "skinCluster1",
                 "HeadJoint": "Head_M"}
        self.cmds.attributeQuery.return_value = True
        self.cmds.getAttr.side_effect = lambda plug: attrs[plug.rsplit(".", 1)[1]]
        self.cmds.ls.side_effect = lambda name, **kw: {
            "faceMesh": ["|Geo|faceMesh"], "Head_M": ["|Group|Head_M"]
        }.get(name if isinstance(name, str) else name[0], [])
        self.cmds.listRelatives.return_value = ["|Geo|faceMesh|faceShape"]
        self.cmds.listHistory.return_value = list(history)
        self.cmds.nodeType.side_effect = lambda name: (
            "mesh" if name.endswith("faceShape") else "skinCluster")
        self.cmds.objExists.return_value = nameTaken
        self.cmds.skinCluster.side_effect = lambda *args, **kw: (
            ["Head_M"] if kw.get("query") else ["skinCluster1"])
        return guide

    def test_reuse_existing_skin_and_refresh_saved_name(self):
        guide = self._faceSetup(history=["skinCluster7"])
        self.assertEqual(self.module.syncFacialSkinCluster(guide), "skinCluster7")
        self.cmds.skinCluster.assert_called_once_with(
            "skinCluster7", query=True, influence=True)
        self.cmds.setAttr.assert_any_call(
            guide + ".SkinCluster", "skinCluster7", type="string")

    def test_create_missing_skin_with_exported_name(self):
        guide = self._faceSetup()
        self.assertEqual(self.module.syncFacialSkinCluster(guide), "skinCluster1")
        self.cmds.skinCluster.assert_called_once_with(
            "|Group|Head_M", "|Geo|faceMesh", name="skinCluster1",
            toSelectedBones=True, maximumInfluences=1, dropoffRate=4.0,
            normalizeWeights=1)
        self.cmds.setAttr.assert_any_call(
            guide + ".SkinCluster", "skinCluster1", type="string")

    def test_name_collision_never_overwrites_other_deformer(self):
        guide = self._faceSetup(nameTaken=True)
        with self.assertRaisesRegex(RuntimeError, "already used"):
            self.module.syncFacialSkinCluster(guide)
        self.cmds.skinCluster.assert_not_called()
        self.cmds.setAttr.assert_not_called()

    def test_explicit_path_still_supported(self):
        target = self.scene.parent / "custom.ma"
        self.assertEqual(self.module._path(target), str(target))


if __name__ == "__main__":
    unittest.main()
