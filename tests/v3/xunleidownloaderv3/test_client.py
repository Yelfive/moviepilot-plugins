import importlib.util
from pathlib import Path
import unittest

try:
    import requests
except ImportError:
    requests=None
if requests:
    spec=importlib.util.spec_from_file_location('xunlei_client',Path(__file__).resolve().parents[3]/'plugins.v3/xunleidownloaderv3/client.py')
    client=importlib.util.module_from_spec(spec);spec.loader.exec_module(client)

@unittest.skipUnless(requests,'host HTTP dependency')
class TestClient(unittest.TestCase):
    def test_public_magnet_hash_and_local_url(self):
        self.assertEqual(client.magnet_hash('magnet:?xt=urn:btih:'+'a'*40),'a'*40)
        self.assertIsNone(client.magnet_hash('https://example.invalid/a'))
        self.assertEqual(client.endpoint('http://xunlei-metadata:2345'),'http://xunlei-metadata:2345')
        with self.assertRaises(ValueError):client.endpoint('https://example.com:443')

    def test_metadata_exact_hash_and_complete_files(self):
        h='a'*40
        result={'list':{'resources':[{'name':'Synthetic','meta':{'bt_infohash':h},'is_dir':True,'file_count':2,'file_size':9,'dir':{'resources':[{'name':'a.txt','file_size':4},{'name':'b.txt','file_size':5}]}}]}}
        p=client.resource_plan(result,h)
        self.assertEqual(p['files'],[{'name':'Synthetic/a.txt','size':4,'index':0},{'name':'Synthetic/b.txt','size':5,'index':1}])
        self.assertEqual(p['size'],9)
        with self.assertRaises(ValueError):client.resource_plan(result,'b'*40)
        result['list']['resources'][0]['dir']['resources'][1]['name']='../bad'
        with self.assertRaises(ValueError):client.resource_plan(result,h)
