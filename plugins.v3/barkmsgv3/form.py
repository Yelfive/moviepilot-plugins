"""Human-friendly MoviePilot native form and backward-compatible editor conversion."""
from __future__ import annotations

import json
import re
from typing import Any

from .core import parse_recipients

EVENT_OPTIONS = [
    ("资源下载（全部）", "Download"), ("下载开始", "downloadAdded"),
    ("整理入库（全部）", "Organize"), ("入库成功", "organizeSuccess"),
    ("订阅（全部）", "Subscribe"), ("新增订阅", "subscribeAdded"), ("订阅完成", "subscribeComplete"),
    ("站点通知", "SiteMessage"), ("媒体服务器", "MediaServer"), ("手动处理", "Manual"),
    ("插件（全部）", "Plugin"), ("插件模板消息", "pluginMessage"), ("智能体", "Agent"),
    ("其他通知", "Other"),
]
OPTIONS = [{"title": label, "value": value} for label, value in EVENT_OPTIONS]


def stored_rows(config: dict) -> list[dict]:
    """Return the validated canonical private settings, not the editor draft."""
    raw = config.get("recipients") or "[]"
    parse_recipients(raw)
    return json.loads(raw) if isinstance(raw, str) else raw


def server_settings(rows: list[dict], config: dict | None = None) -> dict:
    """Infer a common server from old configs and retain intentional server overrides."""
    config = config or {}
    if rows:
        common = max(
            ((str(row.get("server") or "").rstrip("/"), bool(row.get("allow_http", False))) for row in rows),
            key=lambda pair: sum(
                str(row.get("server") or "").rstrip("/") == pair[0]
                and bool(row.get("allow_http", False)) == pair[1] for row in rows
            ),
        )
        first = next(row for row in rows if str(row.get("server") or "").rstrip("/") == common[0]
                     and bool(row.get("allow_http", False)) == common[1])
        default_server, default_http = str(first["server"]), common[1]
    else:
        default_server, default_http = "https://api.day.app", False
    default_server = str(config.get("default_server") or default_server)
    default_http = bool(config.get("default_allow_http", default_http))
    different = any(str(row.get("server") or "").rstrip("/") != default_server.rstrip("/")
                    or bool(row.get("allow_http", False)) != default_http for row in rows)
    return {"default_server": default_server, "default_allow_http": default_http,
            "advanced_overrides": bool(config.get("advanced_overrides", False)) or different}


def suppress_low_share_ratio(config: dict | None) -> bool:
    """Opt-in suppression; absent fields keep legacy behavior."""
    return (config or {}).get("suppress_low_share_ratio") is True


def normalize_editor(config: dict) -> tuple[dict, bool]:
    """Convert named form fields to canonical recipient JSON; keep API compatibility."""
    indexes = sorted({int(match.group(1)) for key in config
                      if (match := re.fullmatch(r"recipient_(\d+)_name", key))})
    if not indexes:
        return config, False
    old = stored_rows(config)
    if indexes != list(range(len(indexes))) or len(indexes) > 51 or len(indexes) < len(old):
        raise ValueError("接收人编辑表单不完整，请重新打开设置")
    has_global = "default_server" in config
    global_server = str(config.get("default_server") or "").strip()
    global_http = config.get("default_allow_http", False)
    advanced = config.get("advanced_overrides") is True
    if has_global:
        # Validate global settings even when no recipients have been configured yet.
        if not isinstance(global_http, bool):
            raise ValueError("全局 HTTP 开关无效")
        parse_recipients([{"name": "validation", "server": global_server,
                           "device_key": "validation", "events": [], "allow_http": global_http}])
    result = []
    for i in indexes:
        prefix = f"recipient_{i}_"
        before = old[i] if i < len(old) else {}
        if config.get(prefix + "delete") is True:
            continue
        name = str(config.get(prefix + "name") or "").strip()
        override = not has_global or (advanced and config.get(prefix + "override") is True)
        if override:
            server = str(config.get(prefix + "server") or "").strip()
            allow_http = config.get(prefix + "allow_http", False)
        else:
            server, allow_http = global_server, global_http
        replacement = str(config.get(prefix + "device_key") or "").strip()
        events = config.get(prefix + "events", [])
        if not before and not name and not replacement and not events:
            continue
        previous_server = str(before.get("server") or "").strip().rstrip("/")
        if before and previous_server != server.rstrip("/") and not replacement:
            raise ValueError(f"接收人 {i + 1}：更换服务器后需重新填写设备 Key")
        device_key = replacement or str(before.get("device_key") or "")
        receive_admin = config.get(prefix + "receive_admin", before.get("receive_admin", False))
        result.append({
            "name": name, "server": server, "device_key": device_key, "events": events,
            "enabled": config.get(prefix + "enabled", True),
            "allow_http": allow_http,
            **({"receive_admin": receive_admin} if receive_admin is not False or "receive_admin" in before else {}),
        })
    parse_recipients(result)
    globals_saved = server_settings(result, {"default_server": global_server,
                                           "default_allow_http": global_http,
                                           "advanced_overrides": advanced} if has_global else None)
    return {
        **globals_saved,
        "suppress_low_share_ratio": suppress_low_share_ratio(config),
        "enabled": bool(config.get("enabled")),
        "recipients": json.dumps(result, ensure_ascii=False, indent=2),
        "test_recipient": str(config.get("test_recipient") or "").strip(),
        "test_once": bool(config.get("test_once")),
    }, True


def canonical_fallback(config: dict) -> dict:
    """Retain the last saved recipients on rejected editor submissions; never send a test."""
    rows = stored_rows(config)
    return {**server_settings(rows), "enabled": bool(config.get("enabled")),
            "suppress_low_share_ratio": suppress_low_share_ratio(config),
            "recipients": json.dumps(rows, ensure_ascii=False, indent=2),
            "test_recipient": str(config.get("test_recipient") or ""), "test_once": False}


def _field(component: str, model: str, label: str, **props: Any) -> dict:
    return {"component": component, "props": {"model": model, "label": label, **props}}


def _col(content: list[dict], md: int = 12) -> dict:
    return {"component": "VCol", "props": {"cols": 12, "md": md}, "content": content}


def _row(*columns: dict, **props: Any) -> dict:
    return {"component": "VRow", "props": props, "content": list(columns)}


def build_form(rows: list[dict], enabled: bool, error: str = "", config: dict | None = None) -> tuple[list[dict], dict]:
    """Build expandable recipient cards using the host's own Vuetify theme."""
    defaults = server_settings(rows, config)
    model: dict[str, Any] = {"enabled": enabled, "recipients": "[]",
                             "test_recipient": "", "test_once": False,
                             "suppress_low_share_ratio": suppress_low_share_ratio(config), **defaults}
    active_count = sum(bool(row.get("enabled", True)) and bool(row.get("events")) for row in rows)
    overview = [
        {"component": "VAlert", "props": {"type": "success" if enabled and active_count else "info",
            "variant": "tonal", "class": "mb-3",
            "text": f"已配置 {len(rows)} 个接收人 · {active_count} 个接收人启用通知 · {'运行中' if enabled and active_count else '已暂停'}"}},
        _field("VSwitch", "enabled", "启用 Bark 消息通知", color="primary", inset=True),
        _field("VSwitch", "suppress_low_share_ratio", "关闭低分享率提醒",
               color="primary", inset=True,
               hint="全局生效，仅过滤站点分享率低预警，其他站点通知正常发送。",
               **{"persistent-hint": True}),
        {"component": "VCard", "props": {"title": "全局服务器设置", "variant": "outlined", "class": "mb-4"},
         "content": [{"component": "VCardText", "content": [
             _field("VTextField", "default_server", "Bark 服务器地址",
                    placeholder="https://api.day.app", variant="outlined", density="comfortable",
                    hint="默认供所有接收人使用；更换服务器时需重新填写对应的设备 Key",
                    **{"persistent-hint": True, "prepend-inner-icon": "mdi-server-network"}),
             _field("VCheckbox", "default_allow_http", "允许可信内网 HTTP（不加密）",
                    density="compact", **{"hide-details": True}),
             _field("VCheckbox", "advanced_overrides", "高级：允许个别接收人使用独立服务器",
                    density="compact", **{"hide-details": True}),
         ]}]},

    ]
    if error:
        overview.insert(0, {"component": "VAlert", "props": {"type": "error", "variant": "tonal", "text": error}})
    panels: list[dict] = []
    entries = [(r, False) for r in rows] + ([({}, True)] if len(rows) < 50 else [])
    for i, (row, is_new) in enumerate(entries):
        prefix = f"recipient_{i}_"
        title = "＋ 添加接收人（填写后保存）" if is_new else (
            f"{row.get('name', '未命名')} · {'已启用' if row.get('enabled', True) else '已停用'}"
            f" · {len(row.get('events', []))} 项通知"
            + (" · 管理员" if row.get("receive_admin") is True else ""))
        model.update({
            prefix + "name": str(row.get("name") or ""),
            prefix + "server": str(row.get("server") or defaults["default_server"]),
            prefix + "override": bool(row) and (
                str(row.get("server") or "").rstrip("/") != defaults["default_server"].rstrip("/")
                or bool(row.get("allow_http", False)) != defaults["default_allow_http"]),
            prefix + "device_key": "",  # Never pre-populate a visible field with a secret.
            prefix + "events": list(row.get("events") or []),
            prefix + "enabled": bool(row.get("enabled", True)),
            prefix + "receive_admin": row.get("receive_admin", False) is True,
            prefix + "allow_http": bool(row.get("allow_http", defaults["default_allow_http"])),
            prefix + "delete": False,
        })
        sections = [
            _row(
                _col([_field("VTextField", prefix + "name", "接收人名称", placeholder="例如：我的 iPhone",
                            variant="outlined", density="comfortable")], 6),
                _col([_field("VSwitch", prefix + "enabled", "接收通知", color="primary", inset=True)], 6),
            ),
            _row(_col([_field("VTextField", prefix + "device_key", "设备 Key", type="password",
                              autocomplete="new-password", variant="outlined", density="comfortable",
                              placeholder="请输入设备 Key" if is_new else "已保存 · 留空保持原 Key",
                              hint="更换服务器时需重新输入设备 Key" if not is_new else "仅保存于本机，请勿分享",
                              **{"persistent-hint": True, "prepend-inner-icon": "mdi-key-variant"})])),
            _row(_col([_field("VSelect", prefix + "events", "接收哪些通知", items=OPTIONS,
                              multiple=True, chips=True, **{"closable-chips": True, "item-title": "title", "item-value": "value"},
                              variant="outlined", density="comfortable",
                              hint="可多选；未选任何类型则不发送。选择类别（全部）已包含该类别的常见事件。",
                              **{"persistent-hint": True})])),
        ]
        sections.append(_field("VCheckbox", prefix + "receive_admin", "接收管理员通知",
                               color="primary", density="compact",
                               hint="仅在消息类型匹配时额外接收 MoviePilot 管理员范围通知",
                               **{"persistent-hint": True, "class": "mt-1"}))
        if not is_new:
            # Keep the deletion control next to the common recipient settings.
            sections.append(_field("VCheckbox", prefix + "delete", "保存时删除此接收人",
                                   color="error", density="compact",
                                   **{"hide-details": True, "class": "mt-1"}))
        # Hide the layout rows themselves, not just the input components:
        # an empty grid row still reserves vertical space in Vuetify.
        sections.extend([
            _row(_col([_field("VCheckbox", prefix + "override", "使用独立服务器", density="compact",
                              **{"hide-details": True})]),
                 **{"v-show": "advanced_overrides"}),
            _row(_col([_field("VTextField", prefix + "server", "独立 Bark 服务器地址",
                              placeholder="https://api.day.app", variant="outlined", density="comfortable")]),
                 **{"v-show": "advanced_overrides && " + prefix + "override"}),
            _row(_col([_field("VCheckbox", prefix + "allow_http", "允许此独立服务器使用内网 HTTP", density="compact",
                              **{"hide-details": True})]),
                 **{"v-show": "advanced_overrides && " + prefix + "override"}),
        ])
        panels.append({"component": "VExpansionPanel", "props": {"title": title, "elevation": 0},
                       "content": [{"component": "VExpansionPanelText", "content": sections}]})
    content = [
        *overview,
        {"component": "VExpansionPanels", "props": {"variant": "accordion", "multiple": True, "class": "mb-4"},
         "content": panels},
        {"component": "VAlert", "props": {"type": "info", "variant": "tonal",
          "text": "展开接收人可修改设备 Key、通知类型及启用状态；在“添加接收人”中填写并保存即可新增。设备 Key 默认不显示。"}},
        {"component": "VExpansionPanels", "props": {"variant": "accordion", "class": "mt-4"},
         "content": [{"component": "VExpansionPanel", "props": {"title": "发送测试通知", "elevation": 0},
            "content": [{"component": "VExpansionPanelText", "content": [
                _field("VSelect", "test_recipient", "选择已有接收人",
                       items=[{"title": r["name"], "value": r["name"]} for r in rows],
                       **{"item-title": "title", "item-value": "value"},
                       variant="outlined", clearable=True),
                _field("VSwitch", "test_once", "保存后只向该接收人发送一次测试"),
            ]}]}]},
    ]
    return [{"component": "VForm", "content": content}], model
