"""6V native search provider for MoviePilot V3; disabled by default."""
from __future__ import annotations

import asyncio
from dataclasses import replace
import threading
import time
import requests

from app.sdk.logging import logger
from app.sdk.media import TorrentInfo
from app.sdk.plugin import _PluginBase

from .status_page import status_page
from .core import Client, MAX_RESULTS, release_labels
from .metadata import fetch_sizes, normalize_endpoint


class SixVSearch(_PluginBase):
    plugin_name = "6V 资源搜索 (V3)"
    plugin_desc = "独立搜索源；复用原生资源列表和下载器。仅用于有权访问的资源。"
    plugin_icon = "SixVSearch_A.png"
    plugin_version = "0.1.6"
    plugin_author = "yelfive"
    author_url = "https://github.com/Yelfive"
    plugin_config_prefix = "sixvsearch_"
    plugin_order = 99
    auth_level = 1

    def init_plugin(self, config=None):
        self._enabled = (config or {}).get("enabled") is True
        self._preferred_downloader = str((config or {}).get("preferred_downloader") or "").strip() or None
        self._lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._stats = {"searches": 0, "cache_hits": 0, "failures": 0, "last_results": None, "sized": None}
        self._cache = {}
        self._last_query = 0.0
        self._size_endpoint = ""
        self._size_cache = {}
        self._size_retry_at = 0.0
        if (config or {}).get("enrich_size"):
            try:
                self._size_endpoint = normalize_endpoint((config or {}).get("metadata_endpoint", ""))
            except ValueError:
                logger.warning("6V 大小补全：本地元数据服务地址无效")

    def get_state(self):
        return getattr(self, "_enabled", False)

    @staticmethod
    def get_command():
        return []

    def get_module(self):
        if not self.get_state():
            return {}
        return {"search_torrents": self.search_torrents,
                "async_search_torrents": self.async_search_torrents}

    def get_api(self):
        return []

    def get_page(self):
        with self._stats_lock:
            stats = dict(self._stats)
        def shown(value):
            return "—" if value is None else value
        return status_page("6V · 搜索概览", "已启用" if self.get_state() else "未启用",
                           "success" if self.get_state() else "grey",
                           [("实际搜索", stats["searches"]), ("缓存命中", stats["cache_hits"]),
                            ("搜索失败", stats["failures"]), ("最近结果数", shown(stats["last_results"])),
                            ("已知大小的结果", shown(stats["sized"]))],
                           [("默认下载器", self._preferred_downloader or "系统默认"),
                            ("文件大小补全", "已配置" if self._size_endpoint else "未配置")],
                           "统计自本次加载后开始，不保存搜索关键词。大小补全仅查询元数据，不会创建下载任务。")

    def get_form(self):
        return ([{"component": "VForm", "content": [
            {"component": "VRow", "content": [{"component": "VCol", "props": {"cols": 12},
             "content": [{"component": "VSwitch", "props": {"model": "enabled", "label": "启用 6V 搜索"}},
                         {"component": "VTextField", "props": {"model": "preferred_downloader", "label": "站点默认下载器（空白使用系统默认）"}},
                         {"component": "VSwitch", "props": {"model": "enrich_size", "label": "通过 NAS 迅雷补全文件大小"}},
                         {"component": "VTextField", "props": {"model": "metadata_endpoint", "label": "NAS 迅雷内部地址", "placeholder": "http://xunlei-metadata:2345"}},
                         {"component": "VAlert", "props": {"type": "info", "variant": "tonal",
                          "text": "启用后参与原生资源搜索和订阅。可选批量大小补全仅查询元数据，不创建下载任务；服务不可用时回退未知大小。仅用于有权下载的内容。"}}]}]}
        ]}], {"enabled": False, "enrich_size": False, "metadata_endpoint": "", "preferred_downloader": ""})

    def stop_service(self):
        self._enabled = False
        self._cache = {}

    def search_torrents(self, site, keyword, mtype=None, page=0, **kwargs):
        # V3 invokes plugin sources independently of native indexers with site={}.
        if site or not self.get_state() or int(page or 0) > 0 or not str(keyword or "").strip():
            return []
        if getattr(mtype, "value", mtype) in ("音乐", "music", "MUSIC"):
            return []
        key = str(keyword).strip()
        if len(key) > 120:
            return []
        if not self._lock.acquire(timeout=1):
            return []
        try:
            now = time.monotonic()
            cached = self._cache.get(key)
            if cached and now - cached[0] < 120:
                with self._stats_lock:
                    self._stats["cache_hits"] += 1
                    self._stats["last_results"] = len(cached[1])
                    self._stats["sized"] = sum(bool(r.size) for r in cached[1])
                return list(cached[1])
            if now - self._last_query < 3:
                return []
            self._last_query = now
            with self._stats_lock:
                self._stats["searches"] += 1
            with requests.Session() as session:
                found = Client(session, MAX_RESULTS).search(key)
            found = self._enrich_sizes(found)
            results = [TorrentInfo(site_name="6V", title=item.title,
                                   description=item.description, enclosure=item.magnet,
                                   site_downloader=self._preferred_downloader,
                                   page_url=item.page_url, size=item.size, seeders=0, peers=0,
                                   uploadvolumefactor=None, downloadvolumefactor=None,
                                   category=item.category, labels=release_labels(item.description))
                       for item in found]
            self._cache = {k: v for k, v in self._cache.items() if now - v[0] < 120}
            if len(self._cache) >= 32:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = (now, results)
            with self._stats_lock:
                self._stats["last_results"] = len(results)
                self._stats["sized"] = sum(bool(r.size) for r in results)
            return list(results)
        except Exception as exc:
            with self._stats_lock:
                self._stats["failures"] += 1
            logger.warning("6V 搜索失败：%s", type(exc).__name__)
            return []
        finally:
            self._lock.release()

    def _enrich_sizes(self, resources):
        if not self._size_endpoint:
            return resources
        pending = [r for r in resources if not r.size and r.infohash not in self._size_cache]
        if pending and time.monotonic() >= self._size_retry_at:
            try:
                with requests.Session() as session:
                    session.trust_env = False  # Do not send local auth through an environment proxy.
                    self._size_cache.update(fetch_sizes(session, self._size_endpoint, pending))
                if any(r.infohash not in self._size_cache for r in pending):
                    self._size_retry_at = time.monotonic() + 30
                while len(self._size_cache) > 512:
                    self._size_cache.pop(next(iter(self._size_cache)))
            except Exception:
                self._size_retry_at = time.monotonic() + 60
                logger.warning("6V 大小补全服务暂不可用，继续返回原始资源")
        return [replace(r, size=self._size_cache[r.infohash])
                if not r.size and r.infohash in self._size_cache else r for r in resources]

    async def async_search_torrents(self, **kwargs):
        return await asyncio.to_thread(self.search_torrents, **kwargs)
