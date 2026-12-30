"""Native editor regressions: blanks cannot clear keys and old rules survive."""
import importlib.util
import pathlib
import sys
import types
import unittest
import json

root = pathlib.Path(__file__).resolve().parents[3] / "plugins.v3" / "barkmsgv3"
pkg = types.ModuleType("test_bark")
pkg.__path__ = [str(root)]
sys.modules["test_bark"] = pkg
for mod in ("core", "form"):
    spec = importlib.util.spec_from_file_location(f"test_bark.{mod}", root / f"{mod}.py")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    spec.loader.exec_module(loaded)
from test_bark.form import normalize_editor, stored_rows, build_form, canonical_fallback, server_settings

class EditorTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"name": "Owner", "server": "http://192.168.1.2:8080", "device_key": "FAKE_OWNER",
             "events": ["Organize", "Download"], "enabled": True, "allow_http": True},
            {"name": "Library", "server": "https://example.invalid", "device_key": "FAKE_LIBRARY",
             "events": ["organizeSuccess"], "enabled": True, "allow_http": False},
        ]
        self.old = {"enabled": True, "recipients": json.dumps(self.rows), "test_once": False}
    def editor(self):
        _, defaults = build_form(self.rows, True)
        return {**defaults, **self.old}
    def test_existing_key_masked_in_editor(self):
        conf, model = build_form(self.rows, True)
        self.assertNotIn("FAKE_OWNER", repr(conf))
        self.assertEqual(model["recipient_0_device_key"], "")
        self.assertNotIn("FAKE_OWNER", repr(model))
    def test_roundtrip_unchanged(self):
        result, changed = normalize_editor(self.editor())
        self.assertTrue(changed)
        self.assertEqual(stored_rows(result), self.rows)
    def test_add_edit_delete(self):
        cfg = self.editor()
        cfg["recipient_0_name"] = "Owner2"
        cfg["recipient_1_delete"] = True
        cfg.update(recipient_2_name="New", recipient_2_server="https://example.invalid",
                   recipient_2_device_key="FAKE_NEW", recipient_2_events=["Subscribe"])
        result, _ = normalize_editor(cfg)
        rows=stored_rows(result)
        self.assertEqual([r["name"] for r in rows], ["Owner2", "New"])
        self.assertEqual(rows[0]["device_key"], "FAKE_OWNER")
        self.assertNotIn("recipient_0_name", result)
    def test_server_change_needs_replacement_key(self):
        cfg=self.editor();cfg["advanced_overrides"]=True;cfg["recipient_0_override"]=True;cfg["recipient_0_server"]="https://another.invalid"
        with self.assertRaises(ValueError):normalize_editor(cfg)
        cfg["recipient_0_device_key"]="FAKE_REPLACEMENT"
        result,_=normalize_editor(cfg)
        self.assertEqual(stored_rows(result)[0]["device_key"],"FAKE_REPLACEMENT")
    def test_error_fallback_preserves(self):
        cfg=self.editor();cfg["recipient_0_name"]="";cfg["test_once"]=True
        with self.assertRaises(ValueError):normalize_editor(cfg)
        result=canonical_fallback(cfg)
        self.assertEqual(stored_rows(result),self.rows)
        self.assertFalse(result["test_once"])
    def test_legacy_api_unchanged(self):
        result,changed=normalize_editor(self.old)
        self.assertFalse(changed)
        self.assertEqual(result,self.old)
    def test_global_defaults_for_shared_server(self):
        rows = [{**r, "server": "https://same.invalid", "allow_http": False} for r in self.rows]
        _, model = build_form(rows, True)
        self.assertEqual(model["default_server"], "https://same.invalid")
        self.assertFalse(model["advanced_overrides"])
        self.assertFalse(model["recipient_0_override"])
        self.assertFalse(model["recipient_1_override"])
        cfg = {**model, "recipients": json.dumps(rows)}
        result, _ = normalize_editor(cfg)
        self.assertEqual(stored_rows(result), rows)
        cfg["default_server"] = "https://different.invalid"
        with self.assertRaises(ValueError):
            normalize_editor(cfg)
        cfg["recipient_0_device_key"] = "NEW_A"
        cfg["recipient_1_device_key"] = "NEW_B"
        result, _ = normalize_editor(cfg)
        self.assertTrue(all(r["server"] == "https://different.invalid" for r in stored_rows(result)))
    def test_heterogeneous_servers_remain_overrides(self):
        _,model = build_form(self.rows, True)
        self.assertTrue(model["advanced_overrides"])
        self.assertTrue(model["recipient_1_override"])
        self.assertFalse(model["recipient_0_override"])
        result, _ = normalize_editor(self.editor())
        self.assertEqual(stored_rows(result),self.rows)
    def test_old_editor_format(self):
        cfg = self.editor()
        for key in ("default_server", "default_allow_http", "advanced_overrides"):
            cfg.pop(key)
        result,_=normalize_editor(cfg)
        self.assertEqual(stored_rows(result),self.rows)
    def test_recipient_layout_has_no_empty_advanced_rows_before_delete(self):
        form, _ = build_form(self.rows, True)
        panels = next(node for node in form[0]["content"] if node["component"] == "VExpansionPanels")
        for i, panel in enumerate(panels["content"]):
            sections = panel["content"][0]["content"]
            event_row = sections[2]
            self.assertEqual(event_row["content"][0]["content"][0]["props"]["model"], f"recipient_{i}_events")
            self.assertEqual(sections[3]["props"]["model"], f"recipient_{i}_receive_admin")
            if i < len(self.rows):
                self.assertEqual(sections[4]["props"]["model"], f"recipient_{i}_delete")
            advanced = sections[-3:]
            self.assertEqual([row["props"]["v-show"] for row in advanced],
                             ["advanced_overrides", f"advanced_overrides && recipient_{i}_override",
                              f"advanced_overrides && recipient_{i}_override"])
    def test_admin_permission_default_false_and_independent(self):
        cfg = self.editor()
        self.assertFalse(cfg["recipient_0_receive_admin"])
        self.assertFalse(cfg["recipient_1_receive_admin"])
        cfg["recipient_0_receive_admin"] = True
        result, _ = normalize_editor(cfg)
        rows = stored_rows(result)
        self.assertIs(rows[0]["receive_admin"], True)
        self.assertFalse(rows[1].get("receive_admin", False))
        _, model = build_form(rows, True)
        self.assertTrue(model["recipient_0_receive_admin"])
        self.assertFalse(model["recipient_1_receive_admin"])
        result, _ = normalize_editor({**model, "recipients": json.dumps(rows)})
        self.assertEqual(stored_rows(result), rows)
        model["recipient_0_receive_admin"] = False
        result, _ = normalize_editor({**model, "recipients": json.dumps(rows)})
        self.assertFalse(stored_rows(result)[0]["receive_admin"])
        cfg["recipient_0_receive_admin"] = "yes"
        with self.assertRaises(ValueError):
            normalize_editor(cfg)
    def test_global_ratio_filter_survives_form_save_and_fallback(self):
        _, model = build_form(self.rows, True)
        self.assertFalse(model["suppress_low_share_ratio"])
        cfg = self.editor()
        cfg["suppress_low_share_ratio"] = True
        result, _ = normalize_editor(cfg)
        self.assertTrue(result["suppress_low_share_ratio"])
        self.assertEqual(stored_rows(result), self.rows)
        self.assertTrue(canonical_fallback(cfg)["suppress_low_share_ratio"])
        _, model = build_form(self.rows, True, config=result)
        self.assertTrue(model["suppress_low_share_ratio"])
        cfg["suppress_low_share_ratio"] = False
        self.assertFalse(normalize_editor(cfg)[0]["suppress_low_share_ratio"])

    def test_collision_rejected(self):
        cfg=self.editor();cfg["recipient_1_name"]="Owner"
        with self.assertRaises(ValueError):normalize_editor(cfg)

if __name__ == "__main__":
    unittest.main()
