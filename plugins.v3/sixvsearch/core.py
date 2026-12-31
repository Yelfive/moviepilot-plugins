"""Bounded HTML search adapter. Does not download media or contact trackers."""
from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

BASE = "https://www.6v520.net/"
HOSTS = {"www.6v520.net", "6v520.net"}
DETAIL = re.compile(r"^/[a-zA-Z0-9_-]+/\d{4}-\d{2}-\d{2}/\d+\.html$")
MAX_BYTES = 1024 * 1024
MAX_RESULTS = 10
MAX_TOTAL_SECONDS = 20
SIZE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(TB|GB|MB|KB|TiB|GiB|MiB|KiB)\b", re.I)
# Match only explicit release quality, allowing labels such as 2160p高码版.
RESOLUTION = re.compile(r"(?<![A-Za-z0-9])(?:[248]K|(?:360|480|540|576|720|1080|1440|2160|4320)[pi])(?![A-Za-z0-9])", re.I)
SEASON = re.compile(r"第[一二三四五六七八九十百\d]+季|(?<![A-Za-z0-9])S\d{1,2}(?!\d)", re.I)


@dataclass(frozen=True)
class Article:
    title: str
    url: str


@dataclass(frozen=True)
class Resource:
    title: str
    description: str
    magnet: str
    page_url: str
    size: int
    infohash: str
    category: str | None


def _clean(text: str) -> str:
    return " ".join(text.split()).strip()


def safe_url(url: str, base: str = BASE) -> str:
    result = urljoin(base, url)
    parts = urlsplit(result)
    if (parts.scheme != "https" or parts.hostname not in HOSTS
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ValueError("Unexpected website URL")
    return result


class _Links(HTMLParser):
    """Collect text of anchors and whether they are under a blue14 result span."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.spans = []
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "span":
            self.spans.append("blue14" in (attrs.get("class") or "").split())
        elif tag == "a":
            self._finish()
            self.anchor = [attrs.get("href") or "", [], any(self.spans)]

    def handle_endtag(self, tag):
        if tag == "span" and self.spans:
            self.spans.pop()
        elif tag == "a":
            self._finish()

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor[1].append(data)

    def _finish(self):
        if self.anchor is not None:
            href, chunks, in_result = self.anchor
            self.links.append((href, _clean("".join(chunks)), in_result))
            self.anchor = None

    def close(self):
        super().close()
        self._finish()


def _links(html):
    p = _Links()
    p.feed(html)
    p.close()
    return p.links


def parse_search(html: str, base: str = BASE) -> list[Article]:
    articles = {}
    for href, title, in_result in _links(html):
        if not in_result or not title:
            continue
        try:
            url = safe_url(href, base)
        except ValueError:
            continue
        if DETAIL.fullmatch(urlsplit(url).path):
            articles.setdefault(url, Article(title, url))
    return list(articles.values())


def _hash(magnet: str) -> tuple[str, dict]:
    if len(magnet) > 8192 or not magnet.startswith("magnet:?"):
        return "", {}
    params = parse_qs(urlsplit(magnet).query, max_num_fields=100)
    for value in params.get("xt", []):
        if not value.lower().startswith("urn:btih:"):
            continue
        h = value[9:]
        if re.fullmatch(r"[0-9a-fA-F]{40}", h):
            return h.lower(), params
        if re.fullmatch(r"[A-Za-z2-7]{32}", h):
            return base64.b32decode(h.upper()).hex(), params
    return "", params


def _size(label: str, params: dict) -> int:
    try:
        size = int(params.get("xl", ["0"])[0])
        if 0 < size < 10**15:
            return size
    except (TypeError, ValueError):
        pass
    match = SIZE.search(label)
    if match:
        value, unit = match.groups()
        amount = float(value) * (1024 ** ("KMGT".index(unit.upper()[0]) + 1))
        return int(amount) if 0 < amount < 10**15 else 0
    return 0


def release_title(article_title: str, label: str) -> str:
    """Build an identity plus this link's release information, not the page's headline quality.

    A single article may advertise 4K but contain 1080p, 2160p, Blu-ray,
    high-bitrate and audio-language alternatives.  Inherit only the work's
    identity and explicit season scope; the link is authoritative for quality.
    """
    match = re.search(r"《([^》]+)》", article_title)
    label = _clean(label)
    label = re.sub(r"\.(?:mp4|mkv|avi|mov|wmv|ts|m4v)$", "", label, flags=re.I)
    if not match:
        # On non-bracketed pages, strip an explicit page-level resolution and
        # its following release text when a per-link label is available.
        resolution = RESOLUTION.search(article_title) if label else None
        identity = _clean(article_title[:resolution.start()]).strip(" ._-") if resolution else article_title
        return label if identity and identity in label else _clean(f"{identity} {label}")
    name = _clean(match.group(1))
    year_match = re.match(r"\s*((?:19|20)\d{2})(?!\d)", article_title[:match.start()])
    year = year_match.group(1) if year_match else ""
    suffix = _clean(article_title[match.end():])
    label = re.sub(r"^" + re.escape(name) + r"(?=$|[ ._\-（(])", "", label).strip(" ._-")
    if year and re.match(r"^\(?" + year + r"\)?(?=$|[ ._\-])", label):
        label = re.sub(r"^\(?" + year + r"\)?(?=$|[ ._\-])", "", label, count=1).strip(" ._-")
    parts = [name, f"({year})" if year else ""]
    # Normalize only an explicitly advertised Blu-ray source for the host's
    # native edition chip (purple). Generic HD/size/resolution are not a source.
    if re.search(r"蓝光", label) and not re.search(r"Blu[ ._-]?Ray|BDRip|BDRemux", label, re.I):
        label = _clean(f"{label} BluRay")
    # Preserve an explicitly reported season where the link only reports an episode.
    if label:
        season = SEASON.search(suffix)
        if season and not SEASON.search(label):
            parts.append(season.group())
        parts.append(label)
    else:
        parts.append(suffix)
    return _clean(" ".join(parts))


def release_labels(label: str) -> list[str]:
    """Project explicit per-link facts into native MoviePilot card/filter labels.

    Do not infer codec, HDR, source or language from resolution, size or an
    article-wide headline. Native title parsing supplies standard resolution,
    video codec and release group chips; these labels complement it.
    """
    text = _clean(label)
    result = ["公开站点"]

    def add(value: str, pattern: str) -> None:
        if re.search(pattern, text, re.I) and value not in result:
            result.append(value)

    add("高码版", r"高码(?:率)?(?:版)?|高比特率")
    add("蓝光版", r"蓝光|(?<![A-Za-z0-9])Blu[ ._-]?Ray(?![A-Za-z0-9])|(?<![A-Za-z0-9])BD(?:Rip|Remux)?(?![A-Za-z0-9])")
    # Generic HD is exactly what the link advertised, not a claim of WEB-DL.
    add("HD", r"(?<![A-Za-z0-9-])HD(?![A-Za-z0-9])")
    if re.search(r"HDR10\+", text, re.I):
        result.append("HDR10+")
    elif re.search(r"(?<![A-Za-z0-9])HDR10(?![A-Za-z0-9])", text, re.I):
        result.append("HDR10")
    else:
        add("HDR", r"(?<![A-Za-z0-9])HDR(?![A-Za-z0-9])")
    add("杜比视界", r"杜比视界|Dolby[ ._-]?Vision|(?<![A-Za-z0-9])DOVI(?![A-Za-z0-9])")
    add("国语", r"国粤|粤国|国语|普通话|国配")
    add("粤语", r"国粤|粤国|粤语|粤配")
    for language, pattern in (("英语", r"英语|英文原声|英配"), ("日语", r"日语|日配"),
                              ("韩语", r"韩语|韩配"), ("法语", r"法语|法配"),
                              ("德语", r"德语|德配"), ("泰语", r"泰语|泰配")):
        add(language, pattern)
    add("中字", r"中字|中文字幕|中英双字|中英字幕|简中|繁中")
    add("英字", r"英字|英文字幕|中英双字|中英字幕")
    add("特效", r"特效字幕|特效中字|特效双字")
    add("内嵌字幕", r"内嵌字幕|硬字幕")
    add("外挂字幕", r"外挂字幕|软字幕")
    add("无水印", r"无水印|去水印")
    if "无水印" not in result:
        add("有水印", r"有水印|带水印")
    add("Atmos", r"杜比全景声|(?<![A-Za-z0-9])Atmos(?![A-Za-z0-9])")
    add("TrueHD", r"(?<![A-Za-z0-9])True[ ._-]?HD(?![A-Za-z0-9])")
    add("DTS-HD MA", r"(?<![A-Za-z0-9])DTS[ ._-]?HD[ ._-]?MA(?![A-Za-z0-9])")
    if "DTS-HD MA" not in result:
        add("DTS", r"(?<![A-Za-z0-9])DTS(?![A-Za-z0-9])")
    add("DDP5.1", r"(?<![A-Za-z0-9])(?:DDP|E[ ._-]?AC3)[ ._-]?5[ ._-]?1(?![A-Za-z0-9])")
    add("AAC", r"(?<![A-Za-z0-9])AAC(?![A-Za-z0-9])")
    return result


def parse_detail(html: str, article: Article) -> list[Resource]:
    resources = {}
    for href, label, _ in _links(html):
        if not href.startswith("magnet:?"):
            continue
        try:
            infohash, params = _hash(href)
        except (ValueError, TypeError):
            continue
        if not infohash or infohash in resources:
            continue
        dn = _clean(params.get("dn", [""])[0])
        label = label or dn
        # The anchor label takes precedence; a magnet display name can supply
        # an otherwise missing explicit resolution without importing its spam text.
        if label and not RESOLUTION.search(label):
            match = RESOLUTION.search(dn)
            if match:
                label = _clean(f"{label} {match.group()}")
        title = release_title(article.title, label)
        if not title:
            continue
        is_tv = bool(re.search(r"第[一二三四五六七八九十\d]+[季集]|全集|更新\d|S\d{1,2}E\d+|第\d+话", title, re.I))
        category = "电视剧" if is_tv or urlsplit(article.url).path.split("/")[1] in {"mj", "dsj", "rj", "hj", "dm"} else None
        resources[infohash] = Resource(title[:500], (label or title)[:500], href, article.url,
                                      _size(label + " " + dn, params), infohash, category)
    return list(resources.values())


def _decode(raw: bytes, content_type: str) -> str:
    # GB2312 is commonly advertised, but GB18030 also handles extended Chinese characters.
    head = raw[:4096].decode("ascii", "ignore") + content_type
    match = re.search(r"charset[\s=\"']+([\w-]+)", head, re.I)
    encoding = match.group(1).lower() if match else "gb18030"
    if encoding in {"gb2312", "gbk", "gb18030"}:
        encoding = "gb18030"
    if encoding not in {"gb18030", "utf-8", "utf8"}:
        encoding = "gb18030"
    return raw.decode(encoding, errors="replace")


class Client:
    def __init__(self, session, max_articles: int = MAX_RESULTS):
        self.session = session
        self.max_articles = max(1, min(MAX_RESULTS, int(max_articles)))

    def _request(self, url, deadline, data=None):
        url = safe_url(url)
        for _ in range(4):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("6V search time limit")
            headers = {"User-Agent": "Mozilla/5.0 (compatible; MoviePilot)", "Referer": BASE,
                       "Accept": "text/html,application/xhtml+xml"}
            if data is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            with self.session.request("POST" if data is not None else "GET", url,
                                      data=data, headers=headers, timeout=(min(4, remaining), min(5, remaining)),
                                      allow_redirects=False, stream=True) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = safe_url(response.headers.get("Location", ""), url)
                    if response.status_code in (301, 302, 303):
                        data = None
                    continue
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").lower()
                if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
                    raise ValueError("Expected an HTML response")
                raw = bytearray()
                for chunk in response.iter_content(8192):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("6V search time limit")
                    raw.extend(chunk)
                    if len(raw) > MAX_BYTES:
                        raise ValueError("HTML response too large")
                return _decode(bytes(raw), content_type), url
        raise ValueError("Too many website redirects")

    def search(self, keyword: str) -> list[Resource]:
        keyword = _clean(keyword)
        if not keyword or len(keyword) > 120:
            return []
        deadline = time.monotonic() + MAX_TOTAL_SECONDS
        data = urlencode({"show": "title,smalltext", "tempid": "1", "tbname": "article",
                          "keyboard": keyword.encode("gb18030")})
        html, url = self._request(urljoin(BASE, "e/search/index.php"), deadline, data)
        articles = parse_search(html, url)
        results = {}
        for article in articles[:self.max_articles]:
            if time.monotonic() >= deadline:
                break
            try:
                detail, _ = self._request(article.url, deadline)
                for item in parse_detail(detail, article):
                    results.setdefault(item.infohash, item)
            except Exception:
                # A bad article must not discard other valid results.
                continue
        return list(results.values())[:100]
