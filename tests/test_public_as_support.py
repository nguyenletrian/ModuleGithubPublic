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
        self.assertEqual(self.module.exportFacialGuide(), str(expected))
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

    def test_explicit_path_still_supported(self):
        target = self.scene.parent / "custom.ma"
        self.assertEqual(self.module._path(target), str(target))


if __name__ == "__main__":
    unittest.main()
