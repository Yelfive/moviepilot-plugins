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
from test_bark.form import normalize_editor, stored_rows, build_form, canonical_fallback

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
        cfg=self.editor();cfg["recipient_0_server"]="https://another.invalid"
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
    def test_collision_rejected(self):
        cfg=self.editor();cfg["recipient_1_name"]="Owner"
        with self.assertRaises(ValueError):normalize_editor(cfg)

if __name__ == "__main__":
    unittest.main()
