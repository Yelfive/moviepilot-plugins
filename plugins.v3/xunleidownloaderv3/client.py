"""Local NAS Xunlei Web API client. No account credentials are stored or logged."""
from __future__ import annotations
import base64
import ipaddress
import json
import re
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit

import requests

PREFIX = '/webman/3rdparty/pan-xunlei-com/index.cgi/'
PHASES = 'PHASE_TYPE_PENDING,PHASE_TYPE_RUNNING,PHASE_TYPE_PAUSED,PHASE_TYPE_ERROR,PHASE_TYPE_COMPLETE'

class XunleiRejected(RuntimeError):
    """Server explicitly rejected the action."""

class XunleiUncertain(RuntimeError):
    """A transport or protocol error may leave a submitted action unconfirmed."""


def endpoint(value):
    u = urlsplit(str(value or '').strip())
    if u.scheme not in ('http','https') or not u.hostname or not u.port or u.username or u.password or u.path not in ('','/') or u.query or u.fragment:
        raise ValueError('迅雷地址必须是本地 HTTP(S) 服务根地址')
    try: ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]*(?:\.(?:loc|local|internal))?',u.hostname):
            raise ValueError('仅允许本地迅雷服务地址')
    else:
        if not (ip.is_private or ip.is_loopback): raise ValueError('仅允许本地迅雷服务地址')
    return f'{u.scheme}://{u.netloc}'


def magnet_hash(value):
    if not isinstance(value,str) or not value.startswith('magnet:?') or len(value)>8192: return None
    try:
        q=parse_qs(urlsplit(value).query,max_num_fields=100)
        for x in q.get('xt',[]):
            if not x.lower().startswith('urn:btih:'):continue
            h=x[9:]
            if re.fullmatch(r'[a-fA-F0-9]{40}',h):return h.lower()
            if re.fullmatch(r'[A-Za-z2-7]{32}',h):return base64.b32decode(h.upper()).hex()
    except (ValueError,TypeError):pass
    return None


def safe_component(name):
    if not isinstance(name,str) or not name or len(name)>255 or name in ('.','..') or '/' in name or '\\' in name or '\x00' in name:
        raise ValueError('迅雷资源文件名不安全')
    return name


def resource_plan(result, expected_hash):
    """Flatten complete metadata and verify the exact BTIH; no inferred file sizes."""
    rows=(result.get('list') or {}).get('resources',[])
    root=next((x for x in rows if str((x.get('meta') or {}).get('bt_infohash','')).lower()==expected_hash),None)
    if not root:raise ValueError('迅雷未返回对应磁力的元数据')
    name=safe_component(root.get('name')); files=[]
    def walk(item,parents=()):
        if len(parents)>12 or len(files)>=1000:raise ValueError('磁力文件数量或层级过多')
        n=safe_component(item.get('name'))
        if item.get('is_dir'):
            sub=(item.get('dir') or {}).get('resources',[])
            if not sub:raise ValueError('磁力文件清单不完整')
            for child in sub:walk(child,parents+(n,))
        else:
            size=int(item.get('file_size') or 0)
            if not 0<size<10**15:raise ValueError('迅雷未提供可信文件大小')
            index=item.get('file_index')
            if index is None:index=len(files)
            index=int(index)
            if index<0:raise ValueError('磁力文件索引无效')
            files.append({'name':str(PurePosixPath(*parents,n)),'size':size,'index':index})
    walk(root)
    count=int(root.get('file_count') or len(files))
    if count!=len(files) or len({f['index'] for f in files})!=len(files) or len({f['name'] for f in files})!=len(files):
        raise ValueError('迅雷返回的磁力文件清单不完整')
    size=sum(f['size'] for f in files)
    if root.get('file_size') and int(root['file_size'])!=size:raise ValueError('磁力文件大小不一致')
    return {'name':name,'size':size,'files':files,'is_dir':bool(root.get('is_dir'))}


class Client:
    def __init__(self, address, session=None):
        self.origin=endpoint(address);self.base=self.origin+PREFIX
        self.session=session or requests.Session();self.session.trust_env=False
        self.token=''
    def __enter__(self):return self
    def __exit__(self,*_):self.session.close()
    def _auth(self):
        try:
            r=self.session.get(self.base,timeout=(1,3),allow_redirects=False)
            if r.status_code!=200 or len(r.content)>512*1024:raise ValueError()
            m=re.search(r'uiauth\(.*?\)\s*\{\s*return\s*["\']([^"\']+)',r.text,re.S)
            if not m or len(m.group(1))>2048:raise ValueError()
            self.token=m.group(1)
        except Exception:raise XunleiUncertain('迅雷登录或本地接口不可用') from None
    def call(self,path,params=None,data=None,timeout=10):
        if not self.token:self._auth()
        params=dict(params or {},pan_auth=self.token,device_space='')
        headers={'pan-auth':self.token,'Device-Space':'','Origin':self.origin,'Referer':self.base,'Accept':'application/json'}
        try:
            r=self.session.request('POST' if data is not None else 'GET',self.base+path,params=params,json=data,headers=headers,timeout=(1,timeout),allow_redirects=False)
            if len(r.content)>2*1024*1024:raise ValueError()
            j=r.json()
            if not isinstance(j,dict):raise ValueError()
        except Exception:raise XunleiUncertain('迅雷接口响应无法确认') from None
        if r.status_code!=200 or j.get('error'):
            code=str(j.get('error_code') or j.get('error') or r.status_code)
            code=re.sub(r'[^\w-]','',code)[:80]
            raise XunleiRejected(f'迅雷拒绝请求（{code}）')
        return j
    def device(self):
        j=self.call('drive/v1/tasks',{'type':'user#runner'});runners=[x for x in j.get('tasks',[]) if x.get('phase')=='PHASE_TYPE_RUNNING' and (x.get('params') or {}).get('target')]
        if len(runners)!=1:raise XunleiRejected('迅雷未登录或本地设备不唯一')
        return runners[0]['params']['target']
    def folders(self, target):
        rows=self.call('drive/v1/files',{'space':target}).get('files',[])
        return {f['name']:f['id'] for f in rows if f.get('kind')=='drive#folder' and f.get('space')==target and f.get('id') and f.get('name') in ('movie','tv') and (f.get('params') or {}).get('RealPath')==f"/downloads/{f['name']}/"}
    def tasks(self,target):
        result=[];page='';seen=set()
        for _ in range(5):
            filters=json.dumps({'type':{'in':'user#download-url'},'phase':{'in':PHASES}},separators=(',',':'))
            j=self.call('drive/v1/tasks',{'space':target,'limit':100,'filters':filters,'page_token':page})
            result.extend(x for x in j.get('tasks',[]) if (x.get('params') or {}).get('target')==target)
            page=j.get('next_page_token') or ''
            if not page:return result
            if page in seen:break
            seen.add(page)
        raise XunleiUncertain('迅雷任务列表分页未完整读取')
    def plan(self,magnet,hash_value):
        return resource_plan(self.call('drive/v1/resource/list',data={'page_size':1000,'urls':magnet},timeout=20),hash_value)
    def submit(self,target,folder,magnet,plan):
        payload={'type':'user#download-url','name':plan['name'],'file_name':plan['name'],'file_size':str(plan['size']),'space':target,
                 'params':{'target':target,'url':magnet,'parent_folder_id':folder,'total_file_count':str(len(plan['files'])),'sub_file_index':','.join(str(f['index']) for f in plan['files'])}}
        result=self.call('drive/v1/task',data=payload,timeout=20)
        t=result.get('task') or {}
        if not t.get('id'):raise XunleiUncertain('迅雷未返回任务标识')
        return t
    def change_phase(self,target,task_id,phase):
        if phase not in ('pause','running'):raise ValueError('unsupported phase')
        return self.call('method/patch/drive/v1/task',data={'space':target,'type':'user#download-url','id':task_id,'set_params':{'spec':json.dumps({'phase':phase})}})


def task_hash(task):
    p=task.get('params') or {};h=str(p.get('info_hash') or '').lower()
    if re.fullmatch(r'[a-f0-9]{40}',h):return h
    return magnet_hash(p.get('url'))
