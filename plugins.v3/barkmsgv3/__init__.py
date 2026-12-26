"""Bark notification plugin for MoviePilot V3.

Inspired by the original BarkMsg plugin by jxxghp (GPL-3.0).
This implementation uses MoviePilot V3's SDK.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase
from app.schemas.types import EventType

from .core import Recipient, parse_recipients, select_recipients, accepted_response
from .form import build_form, canonical_fallback, normalize_editor, stored_rows


class BarkMsgV3(_PluginBase):
    """Forward selected broadcast notifications to independent Bark recipients."""
    plugin_name = "Bark 消息通知 (V3)"
    plugin_desc = "Bark 通知，支持多个接收人及独立的消息类型。"
    plugin_icon = "bark.png"
    plugin_version = "1.1.0"
    plugin_author = "yelfive"
    author_url = "https://github.com/Yelfive"
    plugin_config_prefix = "barkmsgv3_"
    plugin_order = 27
    auth_level = 1

    _enabled: bool = False
    _recipients: tuple[Recipient, ...] = ()
    _config_error: str = ""
    _stored_rows: list[dict] = []

    def init_plugin(self, config: dict | None = None) -> None:
        """Load settings; fail closed on invalid recipient configuration."""
        config = config or {}
        self._enabled = False
        self._recipients = ()
        self._stored_rows = []
        self._config_error = ""
        self._stored_rows = []
        try:
            config, changed = normalize_editor(config)
            self._recipients = parse_recipients(config.get("recipients") or "[]")
            self._stored_rows = stored_rows(config)
            if changed:
                if not self.update_config(config):
                    logger.warn("Bark V3 表单配置保存未确认")
                    self._config_error = "配置保存未确认，请重新打开设置"
                    return
        except ValueError as exc:
            self._config_error = str(exc)
            logger.warn("Bark V3 配置无效；保留已保存的有效接收人")
            try:
                fallback = canonical_fallback(config)
                self._recipients = parse_recipients(fallback["recipients"])
                self._stored_rows = stored_rows(fallback)
                self._enabled = bool(fallback["enabled"])
                self.update_config(fallback)
            except (ValueError, TypeError):
                pass
            return
        self._enabled = bool(config.get("enabled"))
        if config.get("test_once"):
            # Clear the explicit test flag before sending, so restart cannot replay a test.
            saved = self.update_config({**config, "test_once": False})
            if not saved:
                logger.warn("Bark V3 测试开关未能清除；取消发送")
                return
            name = str(config.get("test_recipient") or "").strip()
            match = next((item for item in self._recipients if item.name == name), None)
            if match is None:
                logger.warn("Bark V3 未找到测试接收人；取消发送")
                return
            self._send(match, "MoviePilot Bark", "Bark V3 通知测试")

    def get_state(self) -> bool:
        """Whether any configured recipient is active."""
        return self._enabled and any(item.enabled and item.events for item in self._recipients)

    @staticmethod
    def get_command() -> list[dict[str, Any]]:
        """This plugin registers no remote commands."""
        return []

    def get_api(self) -> list[dict[str, Any]]:
        """This plugin exposes no public HTTP endpoints."""
        return []

    def get_form(self) -> tuple[list[dict], dict[str, Any]]:
        """Return admin configuration and safe, empty defaults."""
        return build_form(self._stored_rows, self._enabled, self._config_error)

    def get_page(self) -> list[dict]:
        """Display state only; never expose device Keys, endpoints, or titles."""
        text = self._config_error or f"已配置 {len(self._recipients)} 个接收人；{'已启用' if self.get_state() else '未启用'}"
        return [{"component": "VAlert", "props": {"type": "warning" if self._config_error else "info",
                "variant": "tonal", "text": text}}]

    @staticmethod
    def _send(recipient: Recipient, title: str, body: str) -> bool:
        """Send a single HTTP request; distinguish confirmed and unknown outcomes."""
        try:
            response = RequestUtils(timeout=12, verify=True,
                content_type="application/json").post_res(
                    recipient.server,
                    json={"device_key": recipient.device_key, "title": title, "body": body, "group": "MoviePilot"},
                    allow_redirects=False,
                )
            ok = response is not None and accepted_response(response.status_code, response.json())
        except Exception:
            ok = False
        # Never include keys, server URLs, content, or the exception body in logs.
        if ok:
            logger.info("Bark V3 消息已被服务器接受")
        else:
            logger.warn("Bark V3 消息未获确认")
        return bool(ok)

    @eventmanager.register(EventType.NoticeMessage)
    def send(self, event: Event) -> None:
        """Forward eligible broadcast messages; never disclose targeted messages."""
        if not self.get_state() or not isinstance(event.event_data, Mapping):
            return
        message = dict(event.event_data)
        title = str(message.get("title") or "")
        body = str(message.get("text") or "")
        if not title and not body:
            return
        for recipient in select_recipients(self._recipients, message):
            self._send(recipient, title, body)

    def stop_service(self) -> None:
        """Stop forwarding and release the in-memory configuration."""
        self._enabled = False
        self._recipients = ()
        self._stored_rows = []
