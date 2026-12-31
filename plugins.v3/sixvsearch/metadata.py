"""Optional read-only NAS metadata lookup. Never creates download tasks."""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import urlsplit

MAX_BATCH = 32
MAX_BODY = 512 * 1024
_TIMEOUT = (0.6, 1.8)
_PREFIX = "/webman/3rdparty/pan-xunlei-com/index.cgi/"


def normalize_endpoint(value: str) -> str:
    parts = urlsplit(str(value or "").strip())
    if (parts.scheme not in {"http", "https"} or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or parts.path not in {"", "/"} or not parts.port):
        raise ValueError("Invalid local metadata endpoint")
    host = parts.hostname
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # An unqualified Docker hostname or LAN DNS name. No public domains.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*(?:\.(?:local|loc|internal))?", host):
            raise ValueError("Metadata endpoint must be local")
    else:
        if not (address.is_private or address.is_loopback):
            raise ValueError("Metadata endpoint must be local")
    return f"{parts.scheme}://{parts.netloc}"


def _bounded_body(response) -> bytes:
    if response.status_code != 200:
        raise ValueError("Local metadata lookup failed")
    raw = bytearray()
    for chunk in response.iter_content(8192):
        raw.extend(chunk)
        if len(raw) > MAX_BODY:
            raise ValueError("Local metadata response too large")
    return bytes(raw)


def fetch_sizes(session, endpoint: str, resources) -> dict[str, int]:
    """Return exact byte sizes keyed by BTIH, never by response order."""
    origin = normalize_endpoint(endpoint)
    rows = [r for r in resources if not r.size and re.fullmatch(r"[a-f0-9]{40}", r.infohash)
            and r.magnet.startswith("magnet:?") and len(r.magnet) <= 8192][:MAX_BATCH]
    if not rows:
        return {}
    wanted = {r.infohash for r in rows}
    base = origin + _PREFIX
    with session.get(base, timeout=_TIMEOUT, allow_redirects=False, stream=True) as response:
        page = _bounded_body(response).decode("utf-8", errors="replace")
    match = re.search(r"uiauth\(.*?\)\s*\{\s*return\s*[\"']([^\"']+)", page, re.S)
    if not match or len(match.group(1)) > 2048:
        raise ValueError("Local metadata login unavailable")
    token = match.group(1)
    # Mirrors the local NAS Web UI's metadata-only operation. No /task calls.
    headers = {"pan-auth": token, "Device-Space": "", "Origin": origin, "Referer": base}
    params = {"pan_auth": token, "device_space": ""}
    payload = {"page_size": 1000, "urls": "\n".join(r.magnet for r in rows)}
    with session.post(base + "drive/v1/resource/list", params=params, headers=headers, json=payload,
                      timeout=_TIMEOUT, allow_redirects=False, stream=True) as response:
        parsed = json.loads(_bounded_body(response))
    if not isinstance(parsed, dict) or parsed.get("error"):
        return {}
    listing = parsed.get("list") or {}
    items = listing.get("resources", []) if isinstance(listing, dict) else []
    results = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("meta"), dict):
            continue
        infohash = str(item["meta"].get("bt_infohash") or "").lower()
        if infohash not in wanted:
            continue
        try:
            size = int(item.get("file_size") or 0)
        except (TypeError, ValueError):
            continue
        if 0 < size < 10**15:
            results[infohash] = size
    return results
