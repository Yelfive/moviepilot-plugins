"""Optional integration test against the real MoviePilot V3 runtime.

Run inside a disposable MoviePilot container with the candidate plugin mounted
under /app/app/plugins/barkmsgv3 and the test directory mounted read-only.
"""
import importlib.util
import unittest
from unittest.mock import patch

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
