import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
try:
    from app.plugins.xunleidownloaderv3 import XunleiDownloaderV3,NAME
    from app.plugins.xunleidownloaderv3.client import XunleiUncertain
    from app.sdk.media import TorrentInfo,MediaInfo,MetaInfo,Context
    from app.schemas.event import ResourceDownloadEventData
    from app.schemas.types import MediaType,TorrentStatus
    from app.runtime.extensions.module.dispatcher import ModuleInvocationDispatcher
    from app.runtime.extensions.plugin.projection import PluginProjection
    HOST=True
except ModuleNotFoundError:
    HOST=False

@unittest.skipUnless(HOST,'requires MoviePilot V3 host image')
class TestHost(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.movie=self.root/'movie';self.tv=self.root/'tv';self.movie.mkdir();self.tv.mkdir()
        self.p=object.__new__(XunleiDownloaderV3);self.p.get_data_path=Mock(return_value=self.root)
        self.p.init_plugin({'enabled':True,'route_6v':True,'endpoint':'http://xunlei-metadata:2345','movie_path':str(self.movie),'tv_path':str(self.tv)})
        self.hash='a'*40;self.magnet='magnet:?xt=urn:btih:'+self.hash
        self.plan={'name':'test.bin','size':5,'files':[{'name':'test.bin','size':5,'index':0}],'is_dir':False}
        self.dev='synthetic-device';self.active={'id':'synthetic-task','phase':'PHASE_TYPE_RUNNING','params':{'target':self.dev,'info_hash':self.hash,'speed':'1048576'},'file_size':'5'}

    def ctx(self,site='6V',downloader=None):
        return Context(torrent_info=TorrentInfo(site_name=site,site_downloader=downloader,enclosure=self.magnet),media_info=MediaInfo(title='Synthetic',type=MediaType.MOVIE),meta_info=MetaInfo(title='Synthetic',mtype=MediaType.MOVIE))

    def test_default_route_and_path_without_affecting_explicit_transmission(self):
        ctx=self.ctx();data=ResourceDownloadEventData(context=ctx,options={});self.p.route_download(SimpleNamespace(event_data=data))
        self.assertEqual(ctx.torrent_info.site_downloader,NAME);self.assertEqual(data.options['save_path'],str(self.movie));self.assertFalse(data.cancel)
        ctx=self.ctx(downloader='Transmission');data=ResourceDownloadEventData(context=ctx,options={});self.p.route_download(SimpleNamespace(event_data=data));self.assertEqual(ctx.torrent_info.site_downloader,'Transmission');self.assertEqual(data.options,{})
        ctx=self.ctx(site='Private PT');data=ResourceDownloadEventData(context=ctx,options={});self.p.route_download(SimpleNamespace(event_data=data));self.assertIsNone(ctx.torrent_info.site_downloader)
        ctx=self.ctx();data=ResourceDownloadEventData(context=ctx,options={'save_path':'/unrelated'});self.p.route_download(SimpleNamespace(event_data=data));self.assertTrue(data.cancel)

    def test_status_page_connected_and_read_only(self):
        import json
        with patch.object(self.p,'_own_tasks',return_value=[self.active,dict(self.active,phase='PHASE_TYPE_COMPLETE')]) as tasks:
            result=json.dumps(self.p.get_page(),ensure_ascii=False)
            self.assertEqual(tasks.call_count,1)
        self.assertIn("下载概览",result)
        self.assertIn("已连接",result)
        self.assertNotIn("synthetic-task",result)
        with patch.object(self.p,'_own_tasks',side_effect=RuntimeError("secret")):
            result=json.dumps(self.p.get_page(),ensure_ascii=False)
        self.assertIn("连接未确认",result)
        self.assertNotIn("secret",result)

    def test_configured_directory_alias(self):
        ctx=self.ctx()
        data=ResourceDownloadEventData(context=ctx,options={'save_path':'迅雷 电影'})
        with patch('app.application.directory.validate_download_save_path',return_value=str(self.movie)):
            self.p.route_download(SimpleNamespace(event_data=data))
        self.assertFalse(data.cancel)
        self.assertEqual(data.options['save_path'],str(self.movie))

    @patch('app.plugins.xunleidownloaderv3.Client')
    def test_plugin_dispatch_and_download_dedup(self,mock):
        cli=mock.return_value.__enter__.return_value;cli.device.return_value=self.dev;cli.tasks.return_value=[];cli.plan.return_value=self.plan;cli.folders.return_value={'movie':'folder','tv':'folder2'};cli.submit.return_value=self.active
        self.assertIsNone(self.p.download(self.magnet,self.movie,downloader='Transmission'))
        projection=PluginProjection({'XunleiDownloaderV3':self.p});err=Mock(side_effect=AssertionError('dispatch error'))
        dispatcher=ModuleInvocationDispatcher(module_catalog=Mock(),plugin_catalog=SimpleNamespace(get_plugin_modules=projection.modules),plugin_error_handler=err,system_error_handler=err,rate_limit_handler=err)
        res=dispatcher.dispatch('download',content=self.magnet,download_dir=self.movie,cookie='',downloader=NAME);self.assertEqual(res[:3],(NAME,self.hash,'Original'));self.assertEqual(cli.submit.call_count,1)
        cli.tasks.return_value=[self.active]
        res=self.p.download(self.magnet,self.movie,downloader=NAME);self.assertEqual(res[1],self.hash);self.assertEqual(cli.submit.call_count,1)
        self.assertEqual(self.p.torrent_files(self.hash,NAME)[0].size,5)
        self.assertEqual(self.p.list_torrents(downloader=NAME)[0].dlspeed,'1.00 MB/s')
        self.assertEqual(self.p.list_torrents(status=TorrentStatus.TRANSFER),[])
        cli.tasks.return_value=[dict(self.active,phase='PHASE_TYPE_COMPLETE')]
        self.assertEqual(self.p.list_torrents(status=TorrentStatus.TRANSFER),[])
        f=self.movie/'test.bin';f.write_bytes(b'1234');self.assertEqual(self.p.list_torrents(status=TorrentStatus.TRANSFER),[])
        f.write_bytes(b'12345');rows=self.p.list_torrents(status=TorrentStatus.TRANSFER);self.assertEqual(len(rows),1);self.assertEqual(rows[0].path,f)
        self.p.transfer_completed(self.hash,NAME);self.assertEqual(self.p.list_torrents(status=TorrentStatus.TRANSFER),[])

    @patch('app.plugins.xunleidownloaderv3.Client')
    def test_uncertain_submission_never_retries(self,mock):
        cli=mock.return_value.__enter__.return_value;cli.device.return_value=self.dev;cli.tasks.return_value=[];cli.plan.return_value=self.plan;cli.folders.return_value={'movie':'folder'};cli.submit.side_effect=XunleiUncertain('timeout')
        res=self.p.download(self.magnet,self.movie,downloader=NAME);self.assertIsNone(res[1]);self.assertIn('尚未核实',res[3]);self.p.download(self.magnet,self.movie,downloader=NAME,user_specified=True);self.assertEqual(cli.submit.call_count,1)
        cli.tasks.return_value=[self.active];res=self.p.confirm_pending_download([self.hash],NAME);self.assertEqual(res.download_hash,self.hash)
