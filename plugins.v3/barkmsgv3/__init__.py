"""Bark notification plugin for MoviePilot V3.

Inspired by the original BarkMsg plugin by jxxghp (GPL-3.0).
This implementation uses MoviePilot V3's SDK.
"""
from __future__ import annotations

from typing import Any
from threading import Lock

from app.sdk.logging import logger
from app.sdk.network import RequestUtils
from app.sdk.plugin import _PluginBase

from .status_page import status_page
from .core import Recipient, parse_recipients, select_recipients, accepted_response, is_low_share_ratio_warning
from .form import build_form, canonical_fallback, normalize_editor, server_settings, stored_rows, suppress_low_share_ratio


class BarkMsgV3(_PluginBase):
    """Forward selected broadcast notifications to independent Bark recipients."""
    plugin_name = "Bark 消息通知 (V3)"
    plugin_desc = "Bark 通知，支持多个接收人及独立的消息类型。"
    plugin_icon = "Bark_A.png"
    plugin_version = "1.2.7"
    plugin_author = "yelfive"
    author_url = "https://github.com/Yelfive"
    plugin_config_prefix = "barkmsgv3_"
    plugin_order = 27
    auth_level = 1

    _enabled: bool = False
    _suppress_low_share_ratio: bool = False
    _recipients: tuple[Recipient, ...] = ()
    _config_error: str = ""
    _stored_rows: list[dict] = []
    _server_settings: dict = {}

    def init_plugin(self, config: dict | None = None) -> None:
        """Load settings; fail closed on invalid recipient configuration."""
        config = config or {}
        self._reset_stats()
        self._enabled = False
        self._suppress_low_share_ratio = False
        self._recipients = ()
        self._stored_rows = []
        self._config_error = ""
        self._server_settings = {}
        try:
            config, changed = normalize_editor(config)
            self._recipients = parse_recipients(config.get("recipients") or "[]")
            self._stored_rows = stored_rows(config)
            self._server_settings = server_settings(self._stored_rows, config)
            self._suppress_low_share_ratio = suppress_low_share_ratio(config)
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
                self._server_settings = server_settings(self._stored_rows, fallback)
                self._suppress_low_share_ratio = suppress_low_share_ratio(fallback)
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
            self._record_result(self._send(match, "MoviePilot Bark", "Bark V3 通知测试"))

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
        return build_form(self._stored_rows, self._enabled, self._config_error, {**self._server_settings,
                          "suppress_low_share_ratio": self._suppress_low_share_ratio})

    def _reset_stats(self) -> None:
        self._stats_lock = Lock()
        self._stats = {"accepted": 0, "unconfirmed": 0, "filtered": 0}

    def _record_result(self, accepted: bool) -> None:
        with self._stats_lock:
            self._stats["accepted" if accepted else "unconfirmed"] += 1

    def get_page(self) -> list[dict]:
        """Read-only runtime status; never expose recipient identities or secrets."""
        with self._stats_lock:
            stats = dict(self._stats)
        active = [r for r in self._recipients if r.enabled and r.events]
        status = "配置异常" if self._config_error else "运行中" if self.get_state() else "未启用"
        color = "warning" if self._config_error else "success" if self.get_state() else "grey"
        return status_page("Bark · 通知概览", status, color,
                           [("有效接收人", len(active)), ("已接受发送", stats["accepted"]),
                            ("未获确认发送", stats["unconfirmed"]), ("过滤低分享率提醒", stats["filtered"])],
                           [("接收人总数", len(self._recipients)),
                            ("接收管理员通知", sum(r.receive_admin for r in active)),
                            ("低分享率过滤", "开启" if self._suppress_low_share_ratio else "关闭")],
                           "发送统计按接收设备计数，仅统计本次插件加载之后的请求；服务器接受不等于设备已读。点击齿轮修改配置。")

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

    def get_module(self) -> dict[str, Any]:
        """Observe routed notifications without taking over other channels."""
        return {"post_message": self.forward_message}

    def forward_message(self, message: Any, **kwargs: Any) -> None:
        """The native hook receives the Message with its private route scope.

        NoticeMessage only serializes the public fields, losing the host's
        all/admin/user decision. Only consume the already-rendered Message;
        the host may supply template variables such as current_time.
        Return None so other channels still run.
        """
        if not self.get_state():
            return
        route_scope = getattr(message, "notification_route_scope", None)
        if route_scope not in {"all", "admin"}:
            return
        payload = message.model_dump(exclude={"save_history"})
        if self._suppress_low_share_ratio and is_low_share_ratio_warning(payload):
            with self._stats_lock:
                self._stats["filtered"] += 1
            return
        title = str(payload.get("title") or "")
        body = str(payload.get("text") or "")
        if not title and not body:
            return
        for recipient in select_recipients(self._recipients, payload, route_scope=route_scope):
            self._record_result(self._send(recipient, title, body))

    def stop_service(self) -> None:
        """Stop forwarding and release the in-memory configuration."""
        self._enabled = False
        self._suppress_low_share_ratio = False
        self._recipients = ()
        self._stored_rows = []
