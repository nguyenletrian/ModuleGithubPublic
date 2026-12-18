"""Regression coverage for backup lookup independent of restore Ref paths."""
import ast
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "UIs/ScenePattern/Scene_Pattern_BackupTransformAdvance.py"


def helpers():
    names = {"_ref_names", "_objects", "_record_key", "_dag_leaf",
             "_alias_key", "_saved_transforms"}
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    scope = {}
    exec(compile(ast.Module(body=[node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in names],
        type_ignores=[]), str(SOURCE), "exec"), scope)
    return scope["_saved_transforms"]


def item(obj, ref, matrix, offset=True):
    return {"objects": obj, "ref": ref, "offset": offset,
            "transforms": {obj: matrix}}


class BackupLookupTests(unittest.TestCase):
    def setUp(self):
        self.lookup = helpers()
        self.obj = "C_Jaw_Guide"
        self.old = "|Old|Face_Mesh.vtx[343]"
        self.new = "|Main_Rig|Meshes|Main_Group|Face_Mesh.vtx[344]"

    def test_changed_reference_reuses_unique_object_group(self):
        self.assertEqual(self.lookup(item(self.obj, self.new, None),
                                     [item(self.obj, self.old, [1])]),
                         {self.obj: [1]})

    def test_exact_reference_has_priority(self):
        self.assertEqual(self.lookup(item(self.obj, self.new, None),
                                     [item(self.obj, self.old, [1]),
                                      item(self.obj, self.new, [2])]),
                         {self.obj: [2]})

    def test_dag_aliases_remap_matrix_keys(self):
        self.assertEqual(self.lookup(item("|New|"+self.obj, self.new, None),
                                     [item("|Old|"+self.obj, self.old, [1])]),
                         {"|New|"+self.obj: [1]})

    def test_ambiguous_backup_rejected(self):
        with self.assertRaisesRegex(ValueError, "ambiguous backup"):
            self.lookup(item(self.obj, self.new, None),
                        [item(self.obj, self.old, [1]),
                         item(self.obj, "otherRef", [2])])

    def test_offset_mode_and_absolute_reference_mode_not_mixed(self):
        for saved in (item(self.obj, self.old, [1], False),
                      item(self.obj, "", [1])):
            with self.assertRaisesRegex(ValueError, "no matching backup"):
                self.lookup(item(self.obj, self.new, None), [saved])


if __name__ == "__main__":
    unittest.main()
