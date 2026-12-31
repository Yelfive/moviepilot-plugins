"""Independent Xunlei NAS downloader provider for MoviePilot V3."""
from __future__ import annotations
import json
import os
import tempfile
import threading
from pathlib import Path

from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.schemas.types import ChainEventType
from app.schemas.transfer import DownloaderTorrent, DownloaderFile
from app.schemas.dashboard import DownloaderInfo
from app.schemas.download import DOWNLOAD_TASK_ALREADY_EXISTS, PendingDownloadCheckResult, PendingDownloadCheckStatus
from .status_page import status_page
from .client import Client, XunleiRejected, XunleiUncertain, endpoint, magnet_hash, task_hash

NAME = '迅雷'

class XunleiDownloaderV3(_PluginBase):
    plugin_name = '迅雷 NAS 下载器 (V3)'
    plugin_desc = '独立迅雷 NAS 下载器；6V 默认路由、真实任务状态和完成后整理。'
    plugin_icon = 'XunleiDownloaderV3.png'
    plugin_version = '0.1.2'
    plugin_author = 'yelfive'
    author_url = 'https://github.com/Yelfive'
    plugin_config_prefix = 'xunleidownloaderv3_'
    plugin_order = 30
    auth_level = 1

    def init_plugin(self, config=None):
        cfg=config or {};self._enabled=cfg.get('enabled') is True;self._route=cfg.get('route_6v') is True
        self._lock=threading.RLock();self._roots={'movie':str(cfg.get('movie_path') or ''),'tv':str(cfg.get('tv_path') or '')}
        self._endpoint=''
        try:self._endpoint=endpoint(cfg.get('endpoint',''))
        except ValueError:self._enabled=False
        self._file=self.get_data_path()/'tasks.json'
        self._records={}
        self._load_error=False
        if self._file.exists():
            try:
                records=json.loads(self._file.read_text());assert isinstance(records,dict);self._records=records
            except Exception:
                self._load_error=True;logger.error('迅雷任务状态无法读取，禁止新建任务以避免重复')
    def get_state(self):return getattr(self,'_enabled',False)
    def get_command(self):return []
    def get_api(self):return []
    def get_page(self):
        enabled=self.get_state()
        reachable=False
        counts=None
        if enabled:
            try:
                tasks=self._own_tasks()
                counts={"active":0,"complete":0,"other":0}
                for task in tasks:
                    phase=task.get('phase')
                    key="active" if phase in ('PHASE_TYPE_PENDING','PHASE_TYPE_RUNNING') else "complete" if phase=="PHASE_TYPE_COMPLETE" else "other"
                    counts[key]+=1
                reachable=True
            except Exception:
                pass
        def value(key):
            return counts[key] if counts is not None else "—"
        status="未启用" if not enabled else "状态记录异常" if self._load_error else "已连接" if reachable else "连接未确认"
        color="grey" if not enabled else "success" if reachable and not self._load_error else "warning"
        return status_page("迅雷 · 下载概览",status,color,
                           [("进行中",value("active")),("已下载完成",value("complete")),("其他状态",value("other"))],
                           [("6V 自动路由","开启" if self._route else "关闭"),
                            ("电影目录",self._roots.get("movie") or "未设置"),
                            ("剧集目录",self._roots.get("tv") or "未设置")],
                           "当前设备任务快照；已下载完成不代表已入库。仅在完成状态及文件大小校验通过后才交给 MoviePilot 整理。")
    def get_form(self):
        content=[{'component':'VSwitch','props':{'model':'enabled','label':'启用迅雷下载器'}},
                 {'component':'VSwitch','props':{'model':'route_6v','label':'6V 默认使用迅雷（尊重显式选择）'}},
                 {'component':'VTextField','props':{'model':'endpoint','label':'迅雷 NAS 内部地址'}},
                 {'component':'VTextField','props':{'model':'movie_path','label':'MoviePilot 电影下载路径'}},
                 {'component':'VTextField','props':{'model':'tv_path','label':'MoviePilot 剧集下载路径'}},
                 {'component':'VAlert','props':{'type':'info','variant':'tonal','text':'仅支持有权下载的公开磁力；每次实际提交可能消耗迅雷远程下载次数。仅在下载器确认完成且所有选中文件已完整落盘后才交给宿主整理。'}}]
        return ([{'component':'VForm','content':content}],{'enabled':False,'route_6v':False,'endpoint':'','movie_path':'','tv_path':''})
    def stop_service(self):self._enabled=False
    def get_module(self):
        if not self.get_state():return {}
        return {'download':self.download,'list_torrents':self.list_torrents,'torrent_files':self.torrent_files,
                'transfer_completed':self.transfer_completed,'downloader_info':self.downloader_info,
                'confirm_pending_download':self.confirm_pending_download,'start_torrents':self.start_torrents,
                'stop_torrents':self.stop_torrents}

    def _save(self):
        if self._load_error:raise RuntimeError('task registry unavailable')
        fd,fn=tempfile.mkstemp(prefix='.tasks-',dir=self._file.parent)
        try:
            with os.fdopen(fd,'w') as f:json.dump(self._records,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
            os.replace(fn,self._file)
        finally:
            if os.path.exists(fn):os.unlink(fn)

    @eventmanager.register(ChainEventType.ResourceDownload)
    def route_download(self,event:Event=None):
        if not self.get_state() or not event or not event.event_data:return
        data=event.event_data
        if data.cancel:return
        ctx=data.context;torrent=getattr(ctx,'torrent_info',None);media=getattr(ctx,'media_info',None)
        if not torrent or not media:return
        target=data.downloader or torrent.site_downloader
        if target and target!=NAME:return # preserve explicit Transmission / other downloader choice
        if not target and not (self._route and torrent.site_name=='6V'):return
        def cancel(reason):
            data.cancel=True;data.source=self.plugin_name;data.reason=reason
            logger.warning('迅雷路由拒绝：%s', reason)

        if torrent.site_name!='6V' or getattr(torrent,'site_cookie',None):
            cancel('迅雷自动适配目前仅支持 6V 公开磁力');return
        kind=getattr(media.type,'value',media.type);folder={'电影':'movie','电视剧':'tv'}.get(kind)
        root=self._roots.get(folder,'')
        if not root or not Path(root).is_absolute():
            cancel('迅雷下载目录未配置');return
        requested=str((data.options or {}).get('save_path') or '').strip()
        if requested:
            if not Path(requested).is_absolute() and not requested.startswith('local:'):
                # Native API also accepts a configured directory name as its save_path.
                try:
                    from app.application.directory import validate_download_save_path
                    requested=validate_download_save_path(requested)
                except ValueError:
                    cancel('保存目录无法识别，请选择迅雷专用保存目录或自动');return
            if requested.startswith('local:'):requested=requested[6:]
            if Path(requested)!=Path(root):
                cancel('请选择对应迅雷专用保存目录或自动');return
        torrent.site_downloader=NAME
        if data.options is None:data.options={}
        data.options['save_path']=root
        logger.info('迅雷路由：站点 6V，媒体类型 %s，专用保存目录 %s', kind, root)

    def download(self, content, download_dir, cookie=None, episodes=None, downloader=None, user_specified=False, **kwargs):
        if downloader!=NAME:return None
        failure=lambda msg:(None,None,None,msg)
        if not self.get_state() or self._load_error:return failure('迅雷下载器未就绪')
        h=magnet_hash(content)
        if not h or cookie:return failure('迅雷适配仅支持公开 BT 磁力，不传递 PT 凭据')
        root=str(download_dir);folder=next((k for k,v in self._roots.items() if v and Path(v)==Path(root)),None)
        if not folder:return failure('请选择迅雷专用下载目录')
        if not Path(root).is_dir() or not os.access(root,os.W_OK):return failure('迅雷专用下载目录不可写')
        with self._lock:
            try:
                with Client(self._endpoint) as cli:
                    dev=cli.device();tasks=cli.tasks(dev);old=self._records.get(h);matches=[t for t in tasks if task_hash(t)==h or (old and old.get('task_id')==t.get('id'))]
                    if matches:
                        if len(matches)!=1 or not old or old.get('root')!=root or old.get('transferred'):
                            return failure('迅雷已存在该任务，请在下载器检查，未重复创建')
                        if matches[0].get('phase') not in ('PHASE_TYPE_PENDING','PHASE_TYPE_RUNNING','PHASE_TYPE_COMPLETE'):
                            return failure('迅雷已有任务已暂停或异常，请先检查')
                        if episodes and len(old.get('files',[]))>1:return failure('多集追加暂不支持，请直接选择整包下载')
                        if not old.get('task_id'):old['task_id']=matches[0]['id'];self._save()
                        return NAME,h,'Original',DOWNLOAD_TASK_ALREADY_EXISTS
                    if old and (old.get('state')=='pending' or not user_specified and not old.get('transferred')):
                        return failure('旧迅雷任务尚未确认或已消失，请检查后手动重试')
                    plan=cli.plan(content,h)
                    if episodes and len(plan['files'])>1:return failure('迅雷暂不支持多文件精确选集，请选择单集或整包')
                    f=cli.folders(dev).get(folder)
                    if not f:return failure('迅雷未找到已配置的专用根目录')
                    if any((Path(root)/x['name']).exists() for x in plan['files']):return failure('目标目录已有同名文件，不覆盖')
                    record=dict(plan,root=root,folder=folder,state='pending',task_id=None,transferred=False)
                    self._records[h]=record;self._save() # durable intent before side effect; no automatic duplicate retry
                    try:task=cli.submit(dev,f,content,plan)
                    except XunleiRejected as err:
                        record['state']='rejected';self._save();return failure(str(err))
                    except XunleiUncertain:return failure('下载任务添加成功，但获取迅雷受理确认失败（实际创建尚未核实），暂不重复提交')
                    record['task_id']=task['id'];record['state']='submitted';self._save()
                    return NAME,h,'Original','添加下载任务成功'
            except (XunleiRejected,XunleiUncertain,ValueError) as err:return failure(str(err))
            except Exception as err:
                logger.warning('迅雷下载提交失败：%s',type(err).__name__);return failure('迅雷下载器状态或路径异常，请检查，不回退到其他下载器')

    def _complete_path(self, record):
        """Never report a completed file based on a download-size estimate only."""
        root=Path(record['root']).resolve();files=record.get('files',[])
        def present(p,size):
            try:return p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root) and p.stat().st_size==size
            except OSError:return False
        if not files:return None
        if all(present(root/f['name'],f['size']) for f in files):
            candidate=root/record['name'] if record['is_dir'] else root/files[0]['name']
            if candidate.resolve().is_relative_to(root):return candidate
        if len(files)==1:
            p=root/Path(files[0]['name']).name
            if present(p,files[0]['size']):return p
        return None

    def _own_tasks(self):
        with Client(self._endpoint) as cli:return cli.tasks(cli.device())
    def list_torrents(self,status=None,hashs=None,downloader=None,include_all_tags=False):
        if not self.get_state() or downloader not in (None,'',NAME):return None
        values={hashs.lower()} if isinstance(hashs,str) else {str(h).lower() for h in (hashs or [])}
        query=getattr(status,'value',status) or 'all';out=[]
        with self._lock:
            try:tasks=self._own_tasks()
            except Exception:return []
            for t in tasks:
                h=task_hash(t) or next((k for k,v in self._records.items() if v.get('task_id')==t.get('id')),None);r=self._records.get(h)
                if not r or (values and h not in values) or r.get('task_id')!=t.get('id'):continue
                phase=t.get('phase');completed=phase=='PHASE_TYPE_COMPLETE';path=self._complete_path(r) if completed and not r.get('transferred') else None
                if query in ('transfer','可转移') and (r.get('transferred') or not path):continue
                if query in ('completed','完成') and not completed:continue
                if query in ('downloading','下载中') and completed:continue
                if query=='paused' and phase!='PHASE_TYPE_PAUSED':continue
                p=t.get('params') or {};speed=float(p.get('speed') or 0) if str(p.get('speed') or '0').replace('.','',1).isdigit() else 0
                progress=100 if completed else float(t.get('progress') or 0) if str(t.get('progress') or '0').replace('.','',1).isdigit() else 0
                state='completed' if completed else 'paused' if phase in ('PHASE_TYPE_PAUSED','PHASE_TYPE_ERROR') else 'downloading'
                out.append(DownloaderTorrent(downloader=NAME,hash=h,title=r['name'],name=r['name'],site_name='6V',size=r['size'],selected_size=r['size'],progress=max(0,min(progress,100)),selected_completed=bool(path or r.get('transferred')),state=state,save_path=r['root'],path=path,content_path=str(path) if path else None,dlspeed=f'{speed/1024/1024:.2f} MB/s',upspeed='0 B/s',tags='已整理' if r.get('transferred') else 'MoviePilot'))
        return out
    def torrent_files(self,tid,downloader=None):
        if downloader!=NAME:return None
        r=self._records.get(str(tid).lower());return [DownloaderFile(id=x['index'],name=x['name'],size=x['size'],priority=1) for x in r['files']] if r else []
    def transfer_completed(self,hashs,downloader=None):
        if downloader!=NAME:return None
        with self._lock:
            for h in ([hashs] if isinstance(hashs,str) else hashs or []):
                if h in self._records:self._records[h]['transferred']=True
            self._save()
        return None
    def confirm_pending_download(self,hashes,downloader=None,**kwargs):
        if downloader!=NAME:return None
        with self._lock:
            try:
                for t in self._own_tasks():
                    h=task_hash(t);r=self._records.get(h)
                    if h in hashes and r and r.get('state')=='pending':
                        r['task_id']=t['id'];r['state']='submitted';self._save()
                        return PendingDownloadCheckResult(status=PendingDownloadCheckStatus.CONFIRMED,downloader=NAME,download_hash=h,layout='Original',message='迅雷任务已确认')
            except Exception:pass
        return None
    def downloader_info(self,downloader=None):
        if not self.get_state() or downloader not in (None,'',NAME):return None
        return [DownloaderInfo(download_speed=sum(float(t.dlspeed.split()[0])*1024**2 for t in self.list_torrents(downloader=NAME) or []),upload_speed=0)]
    def _phase(self,hashs,downloader,phase):
        if downloader!=NAME:return None
        ids=[hashs] if isinstance(hashs,str) else list(hashs or [])
        with self._lock:
            if not ids or any(h not in self._records or not self._records[h].get('task_id') for h in ids):return False
            try:
                with Client(self._endpoint) as cli:
                    dev=cli.device();actual={t.get('id') for t in cli.tasks(dev)}
                    if any(self._records[h]['task_id'] not in actual for h in ids):return False
                    for h in ids:cli.change_phase(dev,self._records[h]['task_id'],phase)
                return True
            except Exception:return False
    def start_torrents(self,hashs,downloader=None):return self._phase(hashs,downloader,'running')
    def stop_torrents(self,hashs,downloader=None):return self._phase(hashs,downloader,'pause')
