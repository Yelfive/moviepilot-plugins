"""Pure routing and validation for Bark notifications."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from urllib.parse import urlsplit

CATEGORIES = frozenset({"Download", "Organize", "Subscribe", "SiteMessage",
                        "MediaServer", "Manual", "Plugin", "Agent", "Other"})
CONTENT_TYPES = frozenset({"downloadAdded", "organizeSuccess", "subscribeAdded",
                           "subscribeComplete", "pluginMessage"})
VALID_EVENTS = CATEGORIES | CONTENT_TYPES


@dataclass(frozen=True, slots=True)
class Recipient:
    """One independently filtered Bark destination."""
    name: str
    server: str
    device_key: str = field(repr=False)
    events: frozenset[str]
    enabled: bool = True
    receive_admin: bool = False


def parse_recipients(value: str | list) -> tuple[Recipient, ...]:
    """Validate configuration without including private values in errors."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            raise ValueError("接收人配置不是有效的 JSON") from None
    if not isinstance(value, list) or len(value) > 50:
        raise ValueError("接收人配置必须是最多 50 项的 JSON 数组")
    recipients = []
    names = set()
    for i, item in enumerate(value, 1):
        def invalid(reason: str) -> None:
            raise ValueError(f"接收人 {i}：{reason}")
        if not isinstance(item, dict):
            invalid("必须是 JSON 对象")
        name, server, key = (str(item.get(k) or "").strip()
                             for k in ("name", "server", "device_key"))
        if not name or name in names or len(name) > 100:
            invalid("名称为空、过长或重复")
        if not server or not key or len(key) > 512 or any(c.isspace() for c in key):
            invalid("服务器或设备 Key 无效")
        try:
            url = urlsplit(server)
            _ = url.port
        except ValueError:
            invalid("服务器 URL 无效")
        if (url.scheme not in {"https", "http"} or not url.hostname
                or url.username or url.password or url.query or url.fragment
                or any(c.isspace() for c in server)):
            invalid("服务器必须是无账号、查询参数和片段的 HTTP(S) URL")
        if url.scheme == "http" and item.get("allow_http") is not True:
            invalid("HTTP 仅可用于你信任的内网；需明确 allow_http=true")
        events = item.get("events")
        if (not isinstance(events, list) or not all(isinstance(e, str) for e in events)
                or not set(events).issubset(VALID_EVENTS)):
            invalid("events 必须使用文档中的通知类型")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            invalid("enabled 必须是布尔值")
        endpoint = server.rstrip("/")
        if not endpoint.endswith("/push"):
            endpoint += "/push"
        names.add(name)
        receive_admin = item.get("receive_admin", False)
        if not isinstance(receive_admin, bool):
            invalid("receive_admin 必须是布尔值")
        recipients.append(Recipient(name, endpoint, key, frozenset(events), enabled, receive_admin))
    return tuple(recipients)


def _enum_value(value: object) -> str:
    """Return the host enum's string value or an empty string."""
    candidate = getattr(value, "value", value)
    return candidate if isinstance(candidate, str) else ""


def event_keys(message: dict) -> frozenset[str]:
    """Map V3's broad message type and precise content type to filter keys."""
    raw = message.get("mtype") or message.get("type")
    category = getattr(raw, "name", raw)
    if not isinstance(category, str) or category not in CATEGORIES:
        value = _enum_value(raw)
        category = {
            "资源下载": "Download", "整理入库": "Organize", "订阅": "Subscribe",
            "站点": "SiteMessage", "媒体服务器": "MediaServer", "手动处理": "Manual",
            "插件": "Plugin", "智能体": "Agent", "其它": "Other",
        }.get(value, "")
    content = _enum_value(message.get("ctype"))
    keys = {x for x in (category, content) if isinstance(x, str) and x in VALID_EVENTS}
    return frozenset(keys)


def is_low_share_ratio_warning(message: dict) -> bool:
    """Match only MoviePilot's built-in site warning, including prefixed titles."""
    return ("SiteMessage" in event_keys(message)
            and "〖站点分享率低预警〗" in str(message.get("title") or ""))


def is_forwardable(message: dict, *, route_scope: str | None = None) -> bool:
    """Use the host's actual routing decision, never infer audience from targets."""
    if route_scope not in {"all", "admin"}:
        return False
    targets = message.get("targets")
    # V3's all-user route supplies AppPush/WebPush account identities even
    # though the notification is a broadcast; do not accept arbitrary routes.
    if targets and (not isinstance(targets, dict)
                    or (route_scope == "all" and not set(targets).issubset({"apppush", "webpush"}))):
        return False
    return not (
        message.get("channel") or message.get("userid")
        or message.get("private_delivery")
        or message.get("delivery_kind") in {"reply", "task_result", "authorization_receipt"}
        or message.get("original_chat_id") or message.get("thread_id")
        or message.get("original_message_id") or message.get("buttons") or message.get("force_reply")
    )


def select_recipients(recipients: tuple[Recipient, ...], message: dict,
                      *, route_scope: str | None = None) -> tuple[Recipient, ...]:
    """Select configured event matches and deduplicate identical devices."""
    if not is_forwardable(message, route_scope=route_scope):
        return ()
    keys = event_keys(message)
    selected = []
    seen = set()
    for entry in recipients:
        if (not entry.enabled or not keys.intersection(entry.events)
                or (route_scope == "admin" and not entry.receive_admin)):
            continue
        identity = (entry.server, entry.device_key)
        if identity not in seen:
            selected.append(entry)
            seen.add(identity)
    return tuple(selected)


def accepted_response(status: int, payload: object) -> bool:
    """Require Bark's actual success code and HTTP status."""
    return status == 200 and isinstance(payload, dict) and type(payload.get("code")) is int and payload["code"] == 200
