"""Retarget module instances must be independent of names and kinds."""
import ast
import copy
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "UIs/Retarget.py"


def scope(*names, **dependencies):
    tree = ast.parse(UI.read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body
                 if isinstance(node, ast.FunctionDef)}
    env = dict(dependencies)
    if "_sorted_steps" in names and "_ordered_groups" not in names:
        names += ("_ordered_groups",)
    module = ast.Module(body=[functions[name] for name in names],
                        type_ignores=[])
    exec(compile(module, str(UI), "exec"), env)
    return env


class ModuleInstanceTests(unittest.TestCase):
    def test_add_same_module_twice_and_independent_json_paths(self):
        state = {"steps": []}
        selected = SimpleNamespace(currentData=lambda: "MatchRotatePair")
        env = scope("_new_step", "_add_step", "_instance_data_path",
                    uuid=uuid, _STATE=state, UIs={"step_type": selected},
                    _module=lambda kind: SimpleNamespace(
                        LABEL="Match Rotate Vector", DefaultSetting=lambda: {"pairs": []}),
                    _collect_card_orders=lambda: None, _append_card=lambda record: None,
                    _status=lambda message: None, _safe=lambda f: f(),
                    os=__import__("os"),
                    LEGACY_STEP_MAP={"MatchRotatePair": "Retarget_MatchRotatePair.py"})
        env["_add_step"]()
        env["_add_step"]()
        first, second = state["steps"]
        self.assertEqual(first["name"], second["name"])
        self.assertEqual(first["kind"], second["kind"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(len(first["id"]), 32)
        self.assertEqual([first["order"], second["order"]], [10, 20])
        first["data"]["pairs"].append("only-first")
        self.assertEqual(second["data"]["pairs"], [])
        path = env["_instance_data_path"]
        self.assertNotEqual(path("RetargetData", first["kind"], first["id"]),
                            path("RetargetData", second["kind"], second["id"]))

    def test_move_reuses_cards_and_keeps_unsaved_fields(self):
        class Order:
            def __init__(self, value):
                self.current = value
                self.blocked = False
            def value(self):
                return self.current
            def setValue(self, value):
                self.current = value
            def blockSignals(self, flag):
                previous = self.blocked
                self.blocked = flag
                return previous

        class Arrow:
            def setEnabled(self, enabled):
                self.enabled = enabled

        class Layout:
            def __init__(self, widgets):
                self.widgets = list(widgets)
                self.moves = 0
            def indexOf(self, widget):
                return self.widgets.index(widget) if widget in self.widgets else -1
            def removeWidget(self, widget):
                self.widgets.remove(widget)
            def insertWidget(self, index, widget):
                self.widgets.insert(index, widget)
                self.moves += 1

        rows = [{"id": key, "order": order, "data": {"pairs": []}}
                for key, order in (("a", 10), ("b", 20), ("c", 30))]
        cards = {row["id"]: SimpleNamespace(order=Order(row["order"]),
                  up=Arrow(), down=Arrow(), unsaved=["original widget edit"])
                 for row in rows}
        layout = Layout(cards.values())
        redraws = []
        state = {"steps": rows}
        ui = {"cards": cards, "cards_layout": layout,
              "cards_container": SimpleNamespace(updatesEnabled=lambda: True,
                  setUpdatesEnabled=redraws.append)}
        env = scope("_get_step", "_sorted_steps", "_collect_card_orders",
                    "_sync_card_order", "_move_step", "_apply_manual_order",
                    _STATE=state, UIs=ui, _safe=lambda fn: fn(), _status=lambda msg: None)
        env["_move_step"]("b", 1)
        self.assertEqual(layout.widgets, [cards["a"], cards["c"], cards["b"]])
        self.assertEqual(layout.moves, 1)
        self.assertEqual(cards["b"].order.value(), 30)
        self.assertFalse(cards["b"].down.enabled)
        self.assertEqual(cards["b"].unsaved, ["original widget edit"])
        self.assertEqual(redraws, [False, True])
        self.assertTrue(state["dirty"])
        self.assertFalse(cards["b"].order.blocked)
        cards["b"].order.setValue(5)
        env["_apply_manual_order"]()
        self.assertEqual(layout.widgets, [cards["b"], cards["a"], cards["c"]])
        self.assertFalse(cards["b"].up.enabled)

    def test_drag_drop_moves_across_multiple_modules_and_preserves_data(self):
        rows = [{"id": key, "order": index * 10,
                 "data": {"pairs": [key]}}
                for index, key in enumerate("abcde", 1)]
        state = {"steps": rows, "dirty": False}
        synced = []
        env = scope("_get_step", "_sorted_steps", "_drop_step",
                    _STATE=state, _collect_card_orders=lambda: None,
                    _sync_card_order=lambda: synced.append(True),
                    _status=lambda msg: None)
        order = lambda: [row["id"] for row in env["_sorted_steps"]()]
        env["_drop_step"]("b", 5)
        self.assertEqual(order(), list("acdeb"))
        self.assertEqual(len(synced), 1)
        self.assertTrue(state["dirty"])
        self.assertEqual([row["order"] for row in env["_sorted_steps"]()],
                         [10, 20, 30, 40, 50])
        env["_drop_step"]("b", 0)
        self.assertEqual(order(), list("bacde"))
        self.assertEqual(len(synced), 2)
        state["dirty"] = False
        env["_drop_step"]("b", 1)
        self.assertFalse(state["dirty"])
        self.assertEqual(len(synced), 2)
        self.assertEqual([row["data"]["pairs"] for row in rows],
                         [[key] for key in "abcde"])

    def test_same_kind_runs_multiple_times_in_order(self):
        env = scope("_validate_sequence")
        rows = [
            {"id": "c", "kind": "MatchRotatePair", "name": "Same", "enabled": True, "order": 30},
            {"id": "a", "kind": "MatchRotatePair", "name": "Same", "enabled": True, "order": 10},
            {"id": "b", "kind": "MatchRotate", "name": "Same", "enabled": True, "order": 20},
            {"id": "d", "kind": "MatchRotate", "name": "Same", "enabled": True, "order": 40},
            {"id": "e", "kind": "MatchRotate", "name": "Same", "enabled": False, "order": 50},
        ]
        self.assertEqual([x["id"] for x in env["_validate_sequence"](True, rows)],
                         ["a", "b", "c", "d"])

    def test_notes_never_execute_or_affect_save_last_rule(self):
        env = scope("_validate_sequence", "_run_step")
        rows = [
            {"id": "n1", "kind": "Note", "enabled": True, "order": 10},
            {"id": "b", "kind": "Bake", "enabled": True, "order": 20},
            {"id": "s", "kind": "Save", "enabled": True, "order": 30},
            {"id": "n2", "kind": "Note", "enabled": True, "order": 40},
        ]
        self.assertEqual([row["id"] for row in env["_validate_sequence"](True, rows)],
                         ["b", "s"])
        self.assertIsNone(env["_run_step"](rows[0], {}))

    def test_save_last_constraint_retained(self):
        env = scope("_validate_sequence")
        rows = [{"kind": "Save", "enabled": True, "order": 10},
                {"kind": "MatchRotatePair", "enabled": True, "order": 20}]
        with self.assertRaisesRegex(ValueError, "must be the last"):
            env["_validate_sequence"](True, rows)


    def test_apply_files_match_exact_basename_with_optional_extension(self):
        import os
        import re
        env = scope("_animation_filename", "_normalize_apply_files", "_applies_to_clip",
                    os=os, re=re)
        names = env["_normalize_apply_files"]("Walk\nRun.fbx, WALK; C:\\Clips\\Jump.ma")
        self.assertEqual(names, ["Walk", "Run.fbx", "Jump.ma"])
        matches = env["_applies_to_clip"]
        item = {"apply_files": names}
        self.assertTrue(matches(item, r"D:\OldAnim\WALK.FBX"))
        self.assertTrue(matches(item, "/clips/Walk.ma"))
        self.assertTrue(matches(item, "/clips/run.FBX"))
        self.assertFalse(matches(item, "/clips/Run.ma"))
        self.assertFalse(matches(item, "/clips/WalkFast.fbx"))
        self.assertFalse(matches(item, ""))
        self.assertTrue(matches({}, ""))
        self.assertTrue(matches({"apply_files": []}, "Anything.fbx"))

    def test_file_filters_validate_only_active_steps_per_clip(self):
        import os
        env = scope("_animation_filename", "_applies_to_clip", "_validate_sequence", os=os)
        rows = [
            {"id": "s1", "kind": "Save", "enabled": True, "order": 10, "apply_files": ["Walk"]},
            {"id": "b", "kind": "Bake", "enabled": True, "order": 20, "apply_files": ["Run"]},
            {"id": "s2", "kind": "Save", "enabled": True, "order": 30, "apply_files": ["Run"]},
            {"id": "m", "kind": "Constraint", "enabled": False, "order": 5},
        ]
        validate = env["_validate_sequence"]
        self.assertEqual([x["id"] for x in validate(True, rows, clip="Walk.fbx")], ["s1"])
        self.assertEqual([x["id"] for x in validate(True, rows, clip="Run.fbx")], ["b", "s2"])
        self.assertEqual(validate(True, rows, clip="Jump.fbx"), [])
        rows[1]["apply_files"].append("Walk")
        with self.assertRaisesRegex(ValueError, "must be the last"):
            validate(True, rows, clip="Walk.fbx")

    def test_manual_run_and_batch_use_active_animation(self):
        import os
        calls, messages = [], []
        env = scope("_animation_filename", "_applies_to_clip", "_run_step", os=os, copy=copy,
                    _module=lambda kind: SimpleNamespace(Run=lambda data, ctx: calls.append(kind)),
                    _status=messages.append,
                    rt=SimpleNamespace(animation_files=lambda path: ["Walk.fbx", "Run.fbx"]))
        item = {"id": "a", "kind": "Constraint", "name": "Constraint", "data": {}, "apply_files": ["Walk"]}
        run = env["_run_step"]
        run(item, {"old_animations_mode": "File", "old_animations_path": "Walk.fbx"})
        run(item, {"old_animations_mode": "Folder", "old_animations_path": "folder"})
        run(item, {"animation_path": "Run.fbx", "old_animations_mode": "File", "old_animations_path": "Walk.fbx"})
        run(item, {"animation_path_override": "Walk.fbx", "animation_path": "Run.fbx"})
        run(dict(item, kind="Animation"), {"old_animations_mode": "Folder", "old_animations_path": "folder"})
        self.assertEqual(calls, ["Constraint", "Constraint", "Animation"])
        self.assertEqual(sum(message.startswith("Skip ") for message in messages), 2)

    def test_filtered_save_and_alignment_are_not_required_for_other_clips(self):
        import os
        calls = []
        def run(item, context):
            calls.append(item["kind"])
            if item["kind"] == "Save":
                context["output_path"] = "walk.ma"
        env = scope("_animation_filename", "_applies_to_clip", "_validate_sequence", "_process_clip", os=os,
                    _general_context=lambda general, context: dict(context, target_namespace="Rig"),
                    _import_assets_with_fbx_mode=lambda general, clip, context: None,
                    _status=lambda msg: None, _run_step=run,
                    rt=SimpleNamespace(auto_root=lambda namespace: calls.append("auto_root")))
        steps = [
            {"kind": "Rotate", "enabled": True, "order": 10, "apply_files": ["Walk"]},
            {"kind": "Bake", "enabled": True, "order": 20},
            {"kind": "Save", "enabled": True, "order": 30, "apply_files": ["Walk"]},
        ]
        self.assertIsNone(env["_process_clip"]({}, "Run.fbx", steps))
        self.assertEqual(calls, ["Bake"])
        calls.clear()
        self.assertEqual(env["_process_clip"]({}, "Walk.fbx", steps), "walk.ma")
        self.assertEqual(calls, ["auto_root", "Rotate", "Bake", "Save"])


    def test_group_migration_preserves_filters_notes_and_execution_order(self):
        env = scope("_ordered_groups", "_migrate_groups", "_execution_records", uuid=uuid)
        rows = [
            {"id": "a", "kind": "Constraint", "name": "A", "order": 10, "enabled": True, "apply_files": ["Walk"], "data": {"pairs": [1]}},
            {"id": "b", "kind": "Bake", "name": "B", "order": 20, "enabled": True, "apply_files": ["Walk"], "data": {}},
            {"id": "n", "kind": "Note", "name": "Note", "order": 30, "enabled": False, "data": {"text": "Stage note"}},
            {"id": "c", "kind": "Script", "name": "C", "order": 40, "enabled": True, "data": {}},
            {"id": "d", "kind": "Save", "name": "D", "order": 50, "enabled": True, "apply_files": ["Walk"], "data": {}},
        ]
        migrated = env["_migrate_groups"](rows)
        by_id = {item["id"]: item for item in migrated}
        self.assertEqual([item["kind"] for item in migrated],
                         ["Group", "Constraint", "Bake", "Group", "Script", "Group", "Save"])
        self.assertEqual(by_id["a"]["group_id"], by_id["b"]["group_id"])
        self.assertNotEqual(by_id["a"]["group_id"], by_id["d"]["group_id"])
        self.assertEqual(by_id["a"]["data"], {"pairs": [1]})
        self.assertEqual(by_id["a"]["apply_files"], [])
        self.assertEqual(by_id["n"]["data"]["text"], "Stage note")
        self.assertEqual(by_id["n"]["kind"], "Group")
        self.assertEqual(env["_migrate_groups"](migrated), migrated)
        execution = env["_execution_records"](migrated)
        self.assertEqual([item["id"] for item in execution], ["a", "b", "c", "d"])
        self.assertEqual(execution[0]["apply_files"], ["Walk"])

    def test_group_mute_and_clip_filter_exclude_children_from_execution(self):
        import os
        env = scope("_ordered_groups", "_execution_records", "_animation_filename",
                    "_applies_to_clip", "_validate_sequence", os=os)
        rows = [
            {"id": "g", "kind": "Group", "order": 10, "enabled": True, "apply_files": ["Walk"]},
            {"id": "a", "kind": "Constraint", "order": 50, "enabled": True, "group_id": "g"},
            {"id": "b", "kind": "Bake", "order": 20, "enabled": False, "group_id": "g"},
            {"id": "c", "kind": "Save", "order": 30, "enabled": True},
        ]
        execution = env["_execution_records"](rows)
        self.assertEqual([item["id"] for item in execution], ["a", "c"])
        self.assertEqual([item["id"] for item in env["_validate_sequence"](True, execution, clip="Run.fbx")], ["c"])
        self.assertEqual([item["id"] for item in env["_validate_sequence"](True, execution, clip="Walk.fbx")], ["a", "c"])
        rows[0]["enabled"] = False
        self.assertEqual([item["id"] for item in env["_execution_records"](rows)], ["c"])
        rows[0]["group_id"] = "g"
        with self.assertRaisesRegex(ValueError, "Invalid Retarget group membership"):
            env["_ordered_groups"](rows)

    def test_drag_group_moves_whole_block_and_module_can_enter_or_leave(self):
        rows = [
            {"id": "a", "kind": "Constraint", "order": 10},
            {"id": "g", "kind": "Group", "order": 20},
            {"id": "b", "kind": "Bake", "order": 30, "group_id": "g"},
            {"id": "c", "kind": "Save", "order": 40},
        ]
        state = {"steps": rows, "expanded": {}}
        env = scope("_get_step", "_sorted_steps", "_drop_step", _STATE=state,
                    UIs={}, _collect_card_orders=lambda: None, _sync_card_order=lambda: None,
                    _status=lambda msg: None)
        order = lambda: [item["id"] for item in env["_sorted_steps"]()]
        env["_drop_step"]("a", 3, "g")
        self.assertEqual(order(), ["g", "b", "a", "c"])
        self.assertEqual(rows[0]["group_id"], "g")
        self.assertTrue(state["expanded"]["g"])
        env["_drop_step"]("g", 4, "")
        self.assertEqual(order(), ["c", "g", "b", "a"])
        env["_drop_step"]("a", 0, "")
        self.assertEqual(order(), ["a", "c", "g", "b"])
        self.assertEqual(rows[0]["group_id"], "")
        env["_drop_step"]("g", 0, "g")
        self.assertEqual(order(), ["g", "b", "a", "c"])
        self.assertFalse(rows[1]["group_id"])


if __name__ == "__main__":
    unittest.main()
