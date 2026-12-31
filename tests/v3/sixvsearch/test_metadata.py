import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

path = Path(__file__).resolve().parents[3] / "plugins.v3/sixvsearch/metadata.py"
spec = importlib.util.spec_from_file_location("sixv_metadata", path)
metadata = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metadata)


def row(i, size=0):
    h = f"{i:040x}"
    return SimpleNamespace(infohash=h, size=size, magnet=f"magnet:?xt=urn:btih:{h}")


def response(body, code=200):
    r = Mock(status_code=code)
    r.iter_content.return_value = [body]
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    return r


class TestMetadata(unittest.TestCase):
    def setup_session(self, returned):
        session = Mock()
        session.get.return_value = response(b'function uiauth() { return "synthetic"; }')
        session.post.return_value = response(json.dumps({"list": {"resources": returned}}).encode())
        return session

    def test_batch_matches_hashes_not_response_order_and_never_creates_tasks(self):
        a, b, c = row(1), row(2), row(3, 500)
        sess = self.setup_session([
            {"meta": {"bt_infohash": b.infohash.upper()}, "file_size": 234},
            {"meta": {"bt_infohash": row(4).infohash}, "file_size": 999},
            {"meta": {"bt_infohash": a.infohash}, "file_size": "123"},
            {"meta": {"bt_infohash": c.infohash}, "file_size": 222},
        ])
        self.assertEqual(metadata.fetch_sizes(sess, "http://xunlei-metadata:2345", [a,b,c]), {a.infohash:123,b.infohash:234})
        self.assertEqual(sess.get.call_count, 1)
        self.assertEqual(sess.post.call_count, 1)
        args, kwargs = sess.post.call_args
        self.assertTrue(args[0].endswith("/drive/v1/resource/list"))
        self.assertEqual(kwargs["json"]["urls"], a.magnet + "\n" + b.magnet)
        self.assertFalse(kwargs["allow_redirects"])

    def test_limit_and_no_request_for_known_sizes(self):
        sess = self.setup_session([])
        self.assertEqual(metadata.fetch_sizes(sess,"http://xunlei-metadata:2345",[row(1,1)]), {})
        sess.get.assert_not_called()
        metadata.fetch_sizes(sess,"http://xunlei-metadata:2345",[row(i) for i in range(100)])
        self.assertEqual(len(sess.post.call_args.kwargs["json"]["urls"].splitlines()), metadata.MAX_BATCH)

    def test_local_only_endpoint(self):
        for endpoint in ["https://example.com:443", "http://8.8.8.8:2345", "http://u:p@xunlei:2345",
                         "http://xunlei:2345/other", "http://xunlei:2345?a=b", "file:///etc/passwd"]:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                metadata.normalize_endpoint(endpoint)
        self.assertEqual(metadata.normalize_endpoint("http://192.168.5.54:2345/"),"http://192.168.5.54:2345")

    def test_no_auth_or_redirect_fails_closed(self):
        sess = self.setup_session([])
        sess.get.return_value = response(b"logged out", 302)
        with self.assertRaises(ValueError):
            metadata.fetch_sizes(sess,"http://xunlei-metadata:2345",[row(1)])
        sess.post.assert_not_called()
