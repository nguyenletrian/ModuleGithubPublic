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
        for count, missing, existing, bound in (
                (7, False, None, []),
                (8, True, None, []),
                (8, False, "skin1", ["jointA"]),
                (8, False, "skin1", ["jointA", "jointB", "jointC"])):
            with self.subTest(count=count, missing=missing, existing=existing, bound=bound):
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
                        else [] if missing and node == "jointB" else [node],
                        skinCluster=lambda *args, **kw: bound)
                    env = scope("_SkinXmlData", "ImportAllSkinUrl", cmds=maya,
                                _SkinGeometryTransforms=lambda geometry: ["mesh"],
                                _SkinGeometryShape=lambda node: "meshShape",
                                _SkinComponentCount=lambda node: count,
                                _SkinGeometryCluster=lambda node: existing)
                    # Missing mutation methods intentionally fail if preflight is bypassed.
                    self.assertFalse(env["ImportAllSkinUrl"](folder, bool(existing)))
                    self.assertTrue(warnings)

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
