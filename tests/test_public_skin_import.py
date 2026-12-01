"""Offline contracts for the skin weight import preflight."""
import ast
import os
import tempfile
import unittest
import xml.dom.minidom as xd
from pathlib import Path
from types import SimpleNamespace
from xml.parsers.expat import ExpatError

SOURCE = Path(__file__).resolve().parents[1] / "Libs/NLTA_Skinning.py"


def scope(*names, **dependencies):
    functions = {node.name: node for node in ast.parse(
        SOURCE.read_text(encoding="utf-8")).body if isinstance(node, ast.FunctionDef)}
    env = dict(os=os, xd=xd, ExpatError=ExpatError, **dependencies)
    exec(compile(ast.Module(body=[functions[name] for name in names], type_ignores=[]),
                 str(SOURCE), "exec"), env)
    return env


class SkinImportTests(unittest.TestCase):
    def test_xml_count_is_geometry_size_not_number_of_nonzero_weights(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mesh.xml"
            path.write_text('<deformerWeight><shape name="meshShape" size="8"/>'
                            '<weights source="jointA"><point index="2" value="1"/></weights>'
                            '<weights source="jointB"/></deformerWeight>', encoding="utf-8")
            read = scope("_SkinXmlData")["_SkinXmlData"]
            self.assertEqual(read(str(path)), (8, ["jointA", "jointB"]))

    def test_invalid_geometry_and_influences_never_modify_skin(self):
        for count, matches, existing, bound in (
                (7, {}, None, []),
                (8, {"jointA": [], "jointB": []}, None, []),
                (8, {"jointA": ["|a|jointA", "|b|jointA"]}, None, []),
                (8, {}, "skin1", ["jointA"])):
            with self.subTest(count=count, matches=matches, existing=existing, bound=bound):
                with tempfile.TemporaryDirectory() as folder:
                    (Path(folder) / "mesh.xml").write_text(
                        '<deformerWeight><shape name="meshShape" size="8"/>'
                        '<weights source="jointA"/><weights source="jointB"/></deformerWeight>',
                        encoding="utf-8")
                    warnings = []
                    maya = SimpleNamespace(
                        warning=warnings.append,
                        nodeType=lambda node: "mesh" if node == "meshShape" else "joint",
                        ls=lambda node, **kw: node if isinstance(node, list)
                        else matches.get(node, [node]),
                        skinCluster=lambda *args, **kw: bound)
                    env = scope("_SkinXmlData", "ImportAllSkinUrl", cmds=maya,
                                _SkinGeometryTransforms=lambda geometry: ["mesh"],
                                _SkinGeometryShape=lambda node: "meshShape",
                                _SkinComponentCount=lambda node: count,
                                _SkinGeometryCluster=lambda node: existing)
                    # Missing mutation methods intentionally fail if preflight is bypassed.
                    self.assertFalse(env["ImportAllSkinUrl"](folder, bool(existing)))
                    self.assertTrue(warnings)

    def test_existing_skin_import_skips_absent_joints_and_clears_extras(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "mesh.xml").write_text(
                '<deformerWeight><shape name="meshShape" size="8"/>'
                '<weights source="jointA"/><weights source="jointB"/></deformerWeight>',
                encoding="utf-8")
            calls, warnings = [], []
            maya = SimpleNamespace(
                warning=warnings.append,
                nodeType=lambda node: "mesh" if node == "meshShape" else "joint",
                ls=lambda node, **kw: node if isinstance(node, list)
                else [] if node == "jointB" else [node],
                skinCluster=lambda *args, **kw: ["jointA", "jointC"],
                currentTime=lambda *args: None,
                listRelatives=lambda *args, **kw: [],
            )
            env = scope("_SkinXmlData", "ImportAllSkinUrl", cmds=maya,
                        _SkinGeometryTransforms=lambda geometry: ["mesh"],
                        _SkinGeometryShape=lambda node: "meshShape",
                        _SkinComponentCount=lambda node: 8,
                        _SkinGeometryCluster=lambda node: "skin1",
                        _ImportSkinWeights=lambda *args: calls.append(args))
            self.assertTrue(env["ImportAllSkinUrl"](folder, True))
            self.assertEqual(calls, [(folder, "mesh", "mesh", "skin1",
                                      ["jointA", "jointC"], ["jointC"])])
            self.assertTrue(any("Skipping missing skin influence: jointB" in x for x in warnings))

    def test_weight_import_restores_limits_normalization_and_joint_locks(self):
        for success in (True, False):
            with self.subTest(success=success):
                original = {"skin1.maintainMaxInfluences": 1,
                            "skin1.normalizeWeights": 1, "jointA.liw": 1,
                            "jointC.liw": 0}
                attrs, calls = dict(original), []
                def import_xml(*args, **kwargs):
                    self.assertEqual(list(attrs.values()), [0, 0, 0, 0])
                    calls.append("xml")
                    return "mesh.xml" if success else ""
                def clear_extra(*args, **kwargs):
                    self.assertEqual(kwargs["transformValue"], [("jointC", 0.0)])
                    self.assertFalse(kwargs["normalize"])
                    calls.append("clear")
                maya = SimpleNamespace(
                    objExists=lambda plug: plug in attrs,
                    getAttr=lambda plug, **kw: True if kw.get("settable") else attrs[plug],
                    setAttr=lambda plug, value: attrs.__setitem__(plug, value),
                    deformerWeights=import_xml,
                    skinPercent=clear_extra,
                    skinCluster=lambda *args, **kw: calls.append("normalize"),
                    nodeType=lambda shape: "mesh")
                env = scope("_ImportSkinWeights", cmds=maya,
                            _SkinGeometryShape=lambda node: "meshShape")
                args = ("folder", "mesh", "mesh", "skin1", ["jointA", "jointC"], ["jointC"])
                if success:
                    env["_ImportSkinWeights"](*args)
                    self.assertEqual(calls, ["xml", "clear", "normalize"])
                else:
                    with self.assertRaises(RuntimeError):
                        env["_ImportSkinWeights"](*args)
                    self.assertEqual(calls, ["xml"])
                self.assertEqual(attrs, original)

    def test_export_uses_high_precision_and_zero_tolerance(self):
        calls = []
        maya = SimpleNamespace(about=lambda **kw: "2024",
                               deformerWeights=lambda *args, **kw: calls.append((args, kw)))
        env = scope("ExportAllSkinUrl", cmds=maya,
                    _SkinGeometryTransforms=lambda: ["mesh"],
                    _SkinGeometryCluster=lambda node: "skin1",
                    NLTA_General=SimpleNamespace(writeJsonFile=lambda *args: None))
        env["ExportAllSkinUrl"]("folder")
        self.assertEqual(calls[0][1]["weightPrecision"], 12)
        self.assertEqual(calls[0][1]["weightTolerance"], 0.0)

    def test_folder_without_new_geometry_never_imports_existing_scene_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            warnings = []
            env = scope("ImportFolderSkinSingle",
                        cmds=SimpleNamespace(warning=warnings.append),
                        _SkinGeometryTransforms=lambda nodes: [])
            self.assertFalse(env["ImportFolderSkinSingle"](folder))
            self.assertIn("No geometry imported", warnings[-1])

    def test_folder_passes_only_imported_geometry(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "part.v2.obj").touch()
            paths, selected, calls = [], [], []
            def load(path, **kwargs):
                paths.append(path)
                return ["newMesh"]
            def run(path, keep, **kwargs):
                calls.append((path, keep, kwargs))
                return True
            env = scope("ImportFolderSkinSingle",
                        cmds=SimpleNamespace(file=load, select=lambda nodes, **kw: selected.extend(nodes)),
                        _SkinGeometryTransforms=lambda nodes: nodes,
                        ImportAllSkinUrl=run)
            self.assertTrue(env["ImportFolderSkinSingle"](folder))
            self.assertEqual(paths, [os.path.join(folder, "part.v2.obj")])
            self.assertEqual(selected, ["newMesh"])
            self.assertEqual(calls, [(folder, False, {"geometry": ["newMesh"]})])


if __name__ == "__main__":
    unittest.main()
