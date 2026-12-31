"""Optional integration test against the real MoviePilot V3 runtime.

Run inside a disposable MoviePilot container with the candidate plugin mounted
under /app/app/plugins/barkmsgv3 and the test directory mounted read-only.
"""
import importlib.util
import unittest
from unittest.mock import Mock, patch

HAS_HOST = importlib.util.find_spec("app") is not None

if HAS_HOST:
    from app.chain._messaging import _notification_broadcast_message
    from app.plugins.barkmsgv3 import BarkMsgV3
    from app.plugins.barkmsgv3.core import parse_recipients
    from app.schemas.message import Message
    from app.schemas.types import ContentType, MessageType
    from app.runtime.extensions.module.dispatcher import ModuleInvocationDispatcher


@unittest.skipUnless(HAS_HOST, "requires the MoviePilot V3 runtime")
class HostCallbackTests(unittest.TestCase):
    def setUp(self):
        # Exercise the callback without booting the host or its database.
        self.plugin = BarkMsgV3.__new__(BarkMsgV3)
        self.plugin._reset_stats()
        self.plugin._enabled = True
        self.plugin._recipients = parse_recipients([
            {"name": "download", "server": "https://example.invalid", "device_key": "a",
             "events": ["Download", "downloadAdded"]},
            {"name": "precise", "server": "https://example.invalid", "device_key": "b",
             "events": ["downloadAdded"]},
            {"name": "organize", "server": "https://example.invalid", "device_key": "c",
             "events": ["organizeSuccess"]},
        ])
        self.forward = self.plugin.get_module()["post_message"]
        self.message = Message(mtype=MessageType.Download, ctype=ContentType.DownloadAdded,
                               title="Synthetic download", text="Offline test")

    def test_status_page_aggregate_only_and_sent_counts(self):
        import json
        message = _notification_broadcast_message(self.message,
                     {"apppush": ("synthetic",)}, [])
        with patch.object(self.plugin, "_send", side_effect=[True, False]) as send:
            self.forward(message)
            page = json.dumps(self.plugin.get_page(), ensure_ascii=False)
            self.assertEqual(send.call_count, 2)
        self.assertEqual(self.plugin._stats, {"accepted": 1, "unconfirmed": 1, "filtered": 0})
        self.assertIn("通知概览", page)
        self.assertNotIn("example.invalid", page)
        self.assertNotIn("Synthetic download", page)

    def test_host_generated_broadcast_calls_only_matching_recipients(self):
        message = _notification_broadcast_message(self.message,
                     {"apppush": ("synthetic",), "webpush": ("synthetic",)}, [])
        self.assertEqual(message.notification_route_scope, "all")
        self.assertTrue(message.targets)
        with patch.object(self.plugin, "_send") as send:
            self.assertTrue(ModuleInvocationDispatcher.is_valid_empty(self.forward(message)))
            self.assertEqual([c.args[0].name for c in send.call_args_list], ["download", "precise"])

    def test_personal_and_admin_routes_never_leak(self):
        with patch.object(self.plugin, "_send") as send:
            for scope in ("user", "admin", None):
                message = self.message.model_copy(deep=True)
                message.set_notification_route_scope(scope)
                message.targets = {"apppush": ("synthetic",)}
                self.forward(message)
            send.assert_not_called()

    def test_admin_route_with_personal_channel_targets_requires_explicit_opt_in(self):
        self.plugin._recipients = parse_recipients([
            {"name": "admin", "server": "https://example.invalid", "device_key": "a",
             "events": ["Download"], "receive_admin": True},
            {"name": "normal", "server": "https://example.invalid", "device_key": "b",
             "events": ["Download"]},
        ])
        message = self.message.model_copy(deep=True)
        message.set_notification_route_scope("admin")
        message.targets = {"telegram": "synthetic", "apppush": "synthetic"}
        with patch.object(self.plugin, "_send") as send:
            self.assertTrue(ModuleInvocationDispatcher.is_valid_empty(self.forward(message)))
            self.assertEqual([c.args[0].name for c in send.call_args_list], ["admin"])
            send.reset_mock()
            message.private_delivery = True
            self.forward(message)
            send.assert_not_called()
    def test_explicit_private_delivery_never_leaks_even_with_all_scope(self):
        message = _notification_broadcast_message(self.message,
                     {"apppush": ("synthetic",)}, [])
        message.private_delivery = True
        with patch.object(self.plugin, "_send") as send:
            self.forward(message)
            send.assert_not_called()

    def test_site_warning_with_template_kwargs_through_real_dispatcher(self):
        self.plugin._recipients = parse_recipients([
            {"name": "site", "server": "https://example.invalid", "device_key": "a",
             "events": ["SiteMessage"]},
            {"name": "download", "server": "https://example.invalid", "device_key": "b",
             "events": ["Download"]},
        ])
        message = _notification_broadcast_message(
            Message(mtype=MessageType.SiteMessage, title="Synthetic site warning",
                    text="Offline test"),
            {"apppush": ("synthetic",), "webpush": ("synthetic",)}, [])
        errors = Mock()
        modules = Mock()
        modules.get_running_modules.return_value = []
        plugins = Mock()
        plugins.get_plugin_modules.return_value = {
            ("BarkMsgV3", "Bark V3"): self.plugin.get_module(),
        }
        dispatcher = ModuleInvocationDispatcher(
            module_catalog=modules, plugin_catalog=plugins,
            plugin_error_handler=errors, system_error_handler=errors,
            rate_limit_handler=errors)
        with patch.object(self.plugin, "_send") as send:
            dispatcher.dispatch("post_message", message=message,
                                current_time="2026-12-26 22:17:50",
                                future_template_variable="ignored")
            errors.assert_not_called()
            self.assertEqual([c.args[0].name for c in send.call_args_list], ["site"])
            self.assertEqual(send.call_args.args[1:], ("Synthetic site warning", "Offline test"))
            send.reset_mock()
            message.set_notification_route_scope("user")
            dispatcher.dispatch("post_message", message=message,
                                current_time="2026-12-26 22:17:50")
            errors.assert_not_called()
            send.assert_not_called()

    def test_global_ratio_filter_skips_only_builtin_warning(self):
        self.plugin._recipients = parse_recipients([
            {"name": "site", "server": "https://example.invalid", "device_key": "a",
             "events": ["SiteMessage", "Download"], "receive_admin": True},
        ])
        title = "〖站点分享率低预警〗"
        warning = Message(mtype=MessageType.SiteMessage, title=title, text="Offline test")
        ordinary = Message(mtype=MessageType.SiteMessage, title="站点新消息", text="Offline test")
        for scope in ("all", "admin"):
            for message in (warning, ordinary, self.message):
                message.set_notification_route_scope(scope)
            with patch.object(self.plugin, "_send") as send:
                self.plugin._suppress_low_share_ratio = False
                self.forward(warning)
                send.assert_called_once()
                send.reset_mock()
                self.plugin._suppress_low_share_ratio = True
                self.forward(warning)
                send.assert_not_called()
                self.forward(ordinary)
                self.forward(self.message)
                self.assertEqual(send.call_count, 2)
