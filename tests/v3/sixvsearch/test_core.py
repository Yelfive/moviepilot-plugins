import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

path = Path(__file__).resolve().parents[3] / 'plugins.v3/sixvsearch/core.py'
spec = importlib.util.spec_from_file_location('sixv_core', path)
core = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = core
spec.loader.exec_module(core)

ARTICLE = '/dy/2020-01-01/123.html'
ARTICLE2 = '/mj/2020-01-02/124.html'
HASH = 'a' * 40
MAGNET = 'magnet:?xt=urn:btih:' + HASH + '&dn=sample&xl=1234'
SEARCH = f'''<a href="{ARTICLE2}">header unrelated</a>
<span class="blue14"><a href={ARTICLE}><font>示例《测试电影》</font></a></span>
<a href="{ARTICLE}">duplicate</a>
<span class="blue14"><a href="https://evil.invalid{ARTICLE}">external</a></span>
<span class="blue14"><a href="{ARTICLE2}">测试剧</a></span>'''
DETAIL = f'<a href="{MAGNET.replace("&", "&amp;")}">1080p.HD</a><a href="{MAGNET}">duplicate</a><a href="https://example.test/media.mp4">skip</a>'


class TestCore(unittest.TestCase):
    def test_search_anchors_and_offsite_ignored(self):
        rows = core.parse_search(SEARCH)
        self.assertEqual([r.url for r in rows], [core.BASE.rstrip('/') + ARTICLE, core.BASE.rstrip('/') + ARTICLE2])
        self.assertEqual(rows[0].title, '示例《测试电影》')

    def test_native_resource_dedup_size_title(self):
        article = core.parse_search(SEARCH)[0]
        rows = core.parse_detail(DETAIL, article)
        self.assertEqual(len(rows), 1)
        resource = rows[0]
        self.assertEqual(resource.magnet, MAGNET)
        self.assertEqual(resource.size, 1234)
        self.assertIn('测试电影', resource.title)
        self.assertIn('1080p', resource.title)

    def test_release_title_matches_native_format(self):
        self.assertEqual(core.release_title("2026喜剧《测试影片4》1080p.HD中英双字", "1080p.HD中英双字.mp4"),
                         "测试影片4 (2026) 1080p.HD中英双字")
        self.assertEqual(core.release_title("《测试剧》第2季", "第3集.1080p.mp4"),
                         "测试剧 第2季 第3集.1080p")
        self.assertNotIn("2026", core.release_title("《测试作品》1080p", "1080p"))

    def test_separate_quality_variants_without_headline_contamination(self):
        article = core.Article('2026动作《测试影片》4K.国粤双语.HD中字', core.BASE.rstrip('/') + ARTICLE)
        labels = [
            '2160p高码版.国粤双语.HD中字无水印.mkv',
            '2160p.国粤双语.HD中字无水印.mkv',
            '1080p高码版.国粤双语.HD中字无水印.mkv',
            '2160p高码版.HD国语中字无水印.mkv',
            '2160p.HD国语中字无水印.mkv',
            '1080p.HD国语中字无水印.mkv',
            '蓝光版.1080p.国粤双语.BD中字.mp4',
        ]
        html = ''.join(f'<a href="magnet:?xt=urn:btih:{i:040x}">{label}</a>' for i,label in enumerate(labels, 1))
        rows = core.parse_detail(html, article)
        self.assertEqual(len(rows), 7)
        self.assertEqual(len({r.infohash for r in rows}), 7)
        self.assertEqual(len({r.title for r in rows}), 7)
        self.assertEqual([core.RESOLUTION.search(r.title).group() for r in rows],
                         ['2160p', '2160p', '1080p', '2160p', '2160p', '1080p', '1080p'])
        self.assertTrue(all('4K' not in r.title and '4K' not in r.description for r in rows))
        self.assertNotIn('国粤双语', rows[3].title)
        self.assertIn('蓝光版', rows[-1].title)
        self.assertNotIn('HD中字', rows[-1].title)

    def test_display_name_supplies_resolution_only_when_anchor_lacks_it(self):
        article = core.Article('2026《测试影片》4K', core.BASE.rstrip('/') + ARTICLE)
        html = f'<a href="magnet:?xt=urn:btih:{HASH}&amp;dn=sample.1080p.advertisement">普通版</a>'
        row = core.parse_detail(html, article)[0]
        self.assertIn('1080p', row.title)
        self.assertNotIn('4K', row.title)
        self.assertNotIn('advertisement', row.title)

    def test_explicit_variant_labels_and_no_quality_or_language_guessing(self):
        tags = core.release_labels('2160p高码版.国粤双语.HD中字无水印.mkv')
        self.assertEqual(tags, ['公开站点', '高码版', 'HD', '国语', '粤语', '中字', '无水印'])
        self.assertEqual(core.release_labels('1080p.HD国语中字.mkv'),
                         ['公开站点', 'HD', '国语', '中字'])
        tags = core.release_labels('蓝光版.1080p.国粤双语.BD中英双字.DTS-HD MA.HDR10+.Atmos')
        for value in ['蓝光版', '国语', '粤语', '中字', '英字', 'DTS-HD MA', 'HDR10+', 'Atmos']:
            self.assertIn(value, tags)
        self.assertNotIn('HD', tags)
        self.assertNotIn('DTS', tags)
        self.assertNotIn('HDR', tags)
        self.assertEqual(core.release_labels('2160p.8GB'), ['公开站点'])
        self.assertEqual(core.release_labels('1080p.中英双字'), ['公开站点', '中字', '英字'])

    def test_unknown_size_and_missing_hash(self):
        article = core.Article('示例', core.BASE.rstrip('/') + ARTICLE)
        html = '<a href="magnet:?xt=urn:btih:' + HASH + '">示例</a><a href="magnet:?xt=invalid">bad</a>'
        rows = core.parse_detail(html, article)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].size, 0)

    def test_base32_hash(self):
        import base64
        encoded = base64.b32encode(bytes.fromhex(HASH)).decode()
        article = core.Article('示例', core.BASE.rstrip('/') + ARTICLE)
        rows = core.parse_detail('<a href="magnet:?xt=urn:btih:'+encoded+'">示例</a>', article)
        self.assertEqual(rows[0].infohash, HASH)

    def test_gb18030(self):
        text = '<meta charset="gb2312">测试'
        self.assertEqual(core._decode(text.encode('gb18030'), 'text/html'), text)

    def test_disallowed_origins(self):
        for url in ['http://www.6v520.net/', 'https://www.6v520.net@evil.test/',
                    'https://www.6v520.net:8080/', '//evil.test/']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                core.safe_url(url)

    def test_client_form_and_details_no_media_request(self):
        client = core.Client(Mock())
        client._request = Mock(side_effect=[(SEARCH, core.BASE), (DETAIL, core.BASE), (DETAIL, core.BASE)])
        result = client.search('测试')
        self.assertEqual(len(result), 1)
        args = client._request.call_args_list
        self.assertEqual(len(args), 3)
        self.assertIn('keyboard=%B2%E2%CA%D4', args[0].args[2])
        self.assertTrue(all(a.args[0].startswith(core.BASE) for a in args))

    def test_client_respects_bound_and_isolates_failed_article(self):
        client = core.Client(Mock(), max_articles=2)
        client._request = Mock(side_effect=[(SEARCH, core.BASE), TimeoutError(), (DETAIL, core.BASE)])
        self.assertEqual(len(client.search('test')), 1)
        self.assertEqual(client._request.call_count, 3)

    def test_no_queries_for_empty_keyword(self):
        client = core.Client(Mock())
        client._request = Mock()
        self.assertEqual(client.search(' '), [])
        client._request.assert_not_called()

    def test_redirect_rejects_external_host(self):
        session = Mock()
        response = Mock(status_code=302, headers={'Location':'https://evil.invalid'})
        ctx = session.request.return_value
        ctx.__enter__ = Mock(return_value=response)
        ctx.__exit__ = Mock(return_value=False)
        import time
        with self.assertRaises(ValueError):
            core.Client(session)._request(core.BASE, time.monotonic()+5)
        self.assertEqual(session.request.call_count, 1)


if __name__ == '__main__':
    unittest.main()
