import importlib.util
import pathlib
import sys
import unittest
from enum import Enum

path = pathlib.Path(__file__).resolve().parents[3] / "plugins.v3" / "barkmsgv3" / "core.py"
spec = importlib.util.spec_from_file_location("bark_core", path)
core = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = core
spec.loader.exec_module(core)

class Events(Enum):
    Organize = "整理入库"
class Content(Enum):
    OrganizeSuccess = "organizeSuccess"

def entry(n, events, **kwargs):
    return {"name": n, "server": "https://example.invalid", "device_key": "test-only",
            "events": events, **kwargs}

class BarkTests(unittest.TestCase):
    def test_empty_default(self):
        self.assertEqual(core.parse_recipients("[]"), ())
    def test_event_selects_precise_success(self):
        r = core.parse_recipients([entry("a", ["Organize"], device_key="a"),
                                   entry("b", ["organizeSuccess"], device_key="b")])
        self.assertEqual(len(core.select_recipients(r, {"mtype": Events.Organize, "ctype": Content.OrganizeSuccess}, route_scope="all")), 2)
        self.assertEqual(len(core.select_recipients(r, {"mtype": Events.Organize}, route_scope="all")), 1)
    def test_plain_values(self):
        self.assertEqual(core.event_keys({"type": "整理入库", "ctype": "organizeSuccess"}),
                         {"Organize", "organizeSuccess"})
    def test_low_share_ratio_warning_exact_category_and_marker(self):
        title = "〖站点分享率低预警〗"
        for category in ("SiteMessage", "站点"):
            for value in (title, "[instance] " + title):
                self.assertTrue(core.is_low_share_ratio_warning({"mtype": category, "title": value}))
        for message in ({"mtype": "SiteMessage", "title": "站点新消息", "text": title},
                        {"mtype": "Download", "title": title},
                        {"mtype": "SiteMessage", "title": "分享率报告"}):
            self.assertFalse(core.is_low_share_ratio_warning(message))

    def test_private_messages_skipped(self):
        r = core.parse_recipients([entry("a", ["Organize"])])
        for field, value in [("channel", "telegram"), ("userid", 42), ("private_delivery", True),
                             ("delivery_kind", "reply"), ("targets", {"some": "recipient"})]:
            self.assertFalse(core.select_recipients(r, {"mtype": "Organize", field: value}, route_scope="all"))
    def test_download_broadcast_with_host_account_targets(self):
        r = core.parse_recipients([entry("download", ["Download"], device_key="a"),
                                   entry("precise", ["downloadAdded"], device_key="b"),
                                   entry("organize", ["organizeSuccess"], device_key="c")])
        message = {"mtype": "资源下载", "ctype": "downloadAdded", "targets":
                   {"apppush": ("synthetic",), "webpush": ("synthetic",)}}
        self.assertEqual([p.name for p in core.select_recipients(r, message, route_scope="all")],
                         ["download", "precise"])
        for scope in (None, "admin", "user"):
            self.assertFalse(core.select_recipients(r, message, route_scope=scope))
        self.assertFalse(core.select_recipients(r, {"mtype": "Download"}, route_scope="admin"))
        self.assertFalse(core.select_recipients(r, {"mtype": "Download", "targets":
                         {"apppush": ["synthetic"], "telegram": "private"}}, route_scope="all"))
    def test_admin_routes_only_to_opted_in_matching_recipients(self):
        r = core.parse_recipients([entry("admin", ["SiteMessage", "Download"], device_key="a", receive_admin=True),
                                   entry("normal", ["SiteMessage", "Download"], device_key="b"),
                                   entry("unmatched", ["Organize"], device_key="c", receive_admin=True)])
        admin = {"mtype": "站点", "targets": {"telegram": "synthetic", "apppush": "synthetic"}}
        self.assertEqual([p.name for p in core.select_recipients(r, admin, route_scope="admin")], ["admin"])
        self.assertFalse(core.select_recipients(r, admin, route_scope="user"))
        self.assertFalse(core.select_recipients(r, {**admin, "private_delivery": True}, route_scope="admin"))
        self.assertFalse(core.select_recipients(r, {**admin, "userid": 1}, route_scope="admin"))
        broad = {"mtype": "Download", "targets": {"apppush": ("synthetic",)}}
        self.assertEqual([p.name for p in core.select_recipients(r, broad, route_scope="all")],
                         ["admin", "normal"])
        with self.assertRaises(ValueError):
            core.parse_recipients([entry("bad", ["Download"], receive_admin="true")])
    def test_interactive_broadcast_is_not_forwarded(self):
        r = core.parse_recipients([entry("a", ["Download"])])
        for field, value in (("buttons", [[{"text": "Confirm"}]]),
                             ("force_reply", True), ("original_message_id", 1),
                             ("original_chat_id", "fake"), ("thread_id", "fake"),
                             ("delivery_kind", "task_result"), ("delivery_kind", "authorization_receipt")):
            self.assertFalse(core.select_recipients(r, {"mtype": "Download", field: value},
                                                    route_scope="all"))
    def test_identical_destinations_deduplicated(self):
        r = core.parse_recipients([entry("a", ["Organize"]), entry("b", ["Organize"])])
        self.assertEqual(len(core.select_recipients(r, {"mtype": "Organize"}, route_scope="all")), 1)
    def test_disabled_and_empty_filter_not_sent(self):
        r = core.parse_recipients([entry("a", ["Organize"], enabled=False), entry("b", [])])
        self.assertFalse(core.select_recipients(r, {"mtype": "Organize"}, route_scope="all"))
    def test_http_explicit(self):
        with self.assertRaises(ValueError):
            core.parse_recipients([entry("a", ["Organize"], server="http://localhost")])
        self.assertEqual(core.parse_recipients([entry("a", ["Organize"], server="http://localhost", allow_http=True)])[0].server,
                         "http://localhost/push")
    def test_url_not_auth_or_query(self):
        for url in ["https://example.invalid/?token=secret", "https://user:pass@example.invalid", "file:///tmp/x"]:
            with self.assertRaises(ValueError):
                core.parse_recipients([entry("a", ["Organize"], server=url)])
    def test_errors_and_repr_redact(self):
        with self.assertRaises(ValueError) as cm:
            core.parse_recipients([entry("a", ["unsupported"], device_key="example-secret")])
        self.assertNotIn("example-secret", str(cm.exception))
        r = core.parse_recipients([entry("a", ["Organize"], device_key="example-secret")])[0]
        self.assertNotIn("example-secret", repr(r))
    def test_acceptance_is_exact(self):
        self.assertTrue(core.accepted_response(200, {"code": 200}))
        for status, payload in [(200, {"code": "200"}), (200, {}), (500, {"code": 200}), (200, {"code": True})]:
            self.assertFalse(core.accepted_response(status, payload))

if __name__ == "__main__":
    unittest.main()
