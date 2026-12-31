"""Uses MoviePilot's installed Python SDK. Skips on machines without the host."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

try:
    from app.sdk.media import TorrentInfo, MetaInfo, MediaInfo
    from app.schemas.types import MediaType
    from app.chain.search.result import TorrentHelper
    from app.chain.base import ChainBase
    from app.chain.download.submission import _DownloadResourceOwner
    from app.runtime.extensions.module.dispatcher import ModuleInvocationDispatcher
    from app.runtime.extensions.plugin.projection import PluginProjection
    from app.plugins.sixvsearch import SixVSearch
    from app.plugins.sixvsearch.core import Resource, Article, parse_detail
    from app.modules.transmission.transmission import Transmission
    HOST = True
except ModuleNotFoundError:
    HOST = False


@unittest.skipUnless(HOST, 'requires MoviePilot V3 host image')
class TestHost(unittest.TestCase):
    def setUp(self):
        self.plugin = object.__new__(SixVSearch)
        self.plugin.init_plugin({'enabled': True})

        self.magnet = 'magnet:?xt=urn:btih:' + 'a' * 40
        self.resource = Resource('Synthetic film 1920 1080p', 'Example', self.magnet,
                                 'https://www.6v520.net/dy/2020-01-01/123.html',
                                 0, 'a' * 40, None)
        self.projection = PluginProjection({'SixVSearch': self.plugin})
        error = Mock(side_effect=AssertionError('Module dispatch failed'))
        self.dispatcher = ModuleInvocationDispatcher(
            module_catalog=Mock(), plugin_catalog=SimpleNamespace(get_plugin_modules=self.projection.modules),
            plugin_error_handler=error, system_error_handler=error, rate_limit_handler=error)
        self.chain = SimpleNamespace(_module_dispatcher=self.dispatcher)

    def test_host_registers_active_and_unregisters_disabled(self):
        methods = next(iter(self.projection.modules().values()))
        self.assertEqual(set(methods), {'search_torrents', 'async_search_torrents'})
        self.plugin.stop_service()
        self.assertEqual(self.projection.modules(), {})

    def test_status_page_no_search_or_private_payload(self):
        import json
        with patch('app.plugins.sixvsearch.Client') as client:
            page=json.dumps(self.plugin.get_page(),ensure_ascii=False)
            client.assert_not_called()
        self.assertIn("搜索概览",page)
        self.assertIn("缓存命中",page)
        self.assertNotIn("metadata_endpoint",page)

    @patch('app.plugins.sixvsearch.Client')
    def test_native_chain_routes_to_plugin_and_prepares_magnet(self, client):
        client.return_value.search.return_value = [self.resource]
        rows = ChainBase.search_plugin_torrents(self.chain, 'synthetic')
        self.assertEqual(len(rows), 1)
        self.assertIsInstance(rows[0], TorrentInfo)
        self.assertEqual(rows[0].site_name, '6V')
        self.assertEqual(rows[0].enclosure, self.magnet)
        # Native host returns the magnet unchanged; no download RPC or tracker connection.
        prepared = _DownloadResourceOwner.download_torrent(None, rows[0], notify=False)
        self.assertEqual(prepared, (self.magnet, '', []))
        client.return_value.search.assert_called_once_with('synthetic')

    def test_normalized_title_matches_real_moviepilot_identity_filter(self):
        article = Article('2026喜剧《测试影片4》1080p.HD中英双字',
                          'https://www.6v520.net/dy/2020-01-01/123.html')
        row = parse_detail(f'<a href="{self.magnet}">1080p.HD中英双字.mp4</a>', article)[0]
        torrent = TorrentInfo(title=row.title, description=row.description)
        parsed = MetaInfo(title=torrent.title, subtitle=torrent.description, mtype=MediaType.MOVIE)
        target = MediaInfo(title='测试影片4', year='2026', type=MediaType.MOVIE)
        self.assertTrue(TorrentHelper.match_torrent(mediainfo=target, torrent_meta=parsed, torrent=torrent))
        wrong = MediaInfo(title='其他影片', year='2026', type=MediaType.MOVIE)
        self.assertFalse(TorrentHelper.match_torrent(mediainfo=wrong, torrent_meta=parsed, torrent=torrent))

    def test_different_resolutions_remain_independent_for_native_matcher(self):
        from app.chain.search.result import search_resource_id
        article = Article('2026动作《测试影片4》4K.国粤双语.HD中字',
                          'https://www.6v520.net/dy/2020-01-01/123.html')
        labels = ['2160p高码版.国粤双语.HD中字.mkv', '2160p.HD国语中字.mkv',
                  '1080p高码版.国粤双语.HD中字.mkv', '蓝光版.1080p.国粤双语.BD中字.mp4']
        html = ''.join(f'<a href="magnet:?xt=urn:btih:{i:040x}">{label}</a>' for i, label in enumerate(labels, 1))
        rows = parse_detail(html, article)
        results = [TorrentInfo(site_name='6V', title=row.title, description=row.description,
                               enclosure=row.magnet, page_url=row.page_url) for row in rows]
        self.assertEqual(len({search_resource_id(t) for t in results}), 4)
        target = MediaInfo(title='测试影片4', year='2026', type=MediaType.MOVIE)
        metadata = [MetaInfo(title=t.title, subtitle=t.description, mtype=MediaType.MOVIE) for t in results]
        self.assertEqual([m.resource_pix for m in metadata], ['2160p', '2160p', '1080p', '1080p'])
        self.assertEqual(metadata[-1].edition, 'BluRay')
        self.assertFalse(metadata[0].edition)
        self.assertTrue(all(TorrentHelper.match_torrent(mediainfo=target, torrent_meta=m, torrent=t)
                            for m, t in zip(metadata, results)))

    @patch('app.plugins.sixvsearch.fetch_sizes')
    def test_optional_metadata_cache_and_failure_fallback(self, fetch):
        self.assertEqual(self.plugin._enrich_sizes([self.resource]), [self.resource])
        fetch.assert_not_called()
        self.plugin.init_plugin({'enabled': True, 'enrich_size': True,
                                 'metadata_endpoint': 'http://xunlei-metadata:2345'})
        fetch.return_value = {self.resource.infohash: 123456}
        self.assertEqual(self.plugin._enrich_sizes([self.resource])[0].size, 123456)
        self.assertEqual(self.plugin._enrich_sizes([self.resource])[0].size, 123456)
        self.assertEqual(fetch.call_count, 1)
        self.plugin.init_plugin({'enabled': True, 'enrich_size': True,
                                 'metadata_endpoint': 'http://xunlei-metadata:2345'})
        fetch.side_effect = TimeoutError()
        self.assertEqual(self.plugin._enrich_sizes([self.resource]), [self.resource])
        self.assertEqual(self.plugin._enrich_sizes([self.resource]), [self.resource])
        self.assertEqual(fetch.call_count, 2)

    @patch('app.plugins.sixvsearch.Client')
    def test_native_resource_carries_explicit_variant_tags(self, client):
        article = Article('2026《测试影片》4K.国粤双语.HDR',
                          'https://www.6v520.net/dy/2020-01-01/123.html')
        row = parse_detail(f'<a href="{self.magnet}">1080p高码版.HD国语中字无水印.mkv</a>', article)[0]
        client.return_value.search.return_value = [row]
        result = self.plugin.search_torrents({}, 'synthetic')[0]
        self.assertEqual(result.labels, ['公开站点','高码版','HD','国语','中字','无水印'])
        self.assertNotIn('HDR', result.labels)
        self.assertNotIn('粤语', result.labels)

    def test_real_transmission_adapter_with_mock_rpc(self):
        import json
        server = object.__new__(Transmission)
        server.trc = Mock()
        server.trc._http_query.return_value = json.dumps({
            "result": "success", "arguments": {"torrent-added": {
                "id": 1, "hashString": "a" * 40, "name": "synthetic"}}
        })
        result, duplicate = server.add_torrent_with_status(
            self.magnet, is_paused=True, download_dir="/tmp/synthetic")
        self.assertIsNotNone(result)
        self.assertFalse(duplicate)
        payload = server.trc._http_query.call_args.args[0]
        self.assertEqual(payload["method"], "torrent-add")
        self.assertEqual(payload["arguments"]["filename"], self.magnet)
        self.assertTrue(payload["arguments"]["paused"])

    @patch('app.plugins.sixvsearch.Client')
    def test_async_chain_and_cache(self, client):
        client.return_value.search.return_value = [self.resource]
        async def run():
            return await ChainBase.async_search_plugin_torrents(self.chain, 'synthetic')
        self.assertEqual(len(asyncio.run(run())), 1)
        self.assertEqual(len(asyncio.run(run())), 1)
        client.return_value.search.assert_called_once()

    @patch('app.plugins.sixvsearch.Client')
    def test_does_not_search_music_or_repeat_per_real_site(self, client):
        self.assertEqual(self.plugin.search_torrents({}, 'test', mtype='音乐'), [])
        self.assertEqual(self.plugin.search_torrents({'id': 1}, 'test'), [])
        self.assertEqual(self.plugin.search_torrents({}, 'test', page=1), [])
        client.assert_not_called()


if __name__ == '__main__':
    unittest.main()
