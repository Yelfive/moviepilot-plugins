import unittest
from unittest.mock import Mock

from scripts.release_plugins import publish, release_specs


class ReleaseTests(unittest.TestCase):
    def test_real_manifest(self):
        specs = list(release_specs())
        self.assertTrue(specs)
        self.assertTrue(all(spec["body"] and not spec["draft"] for spec in specs))

    def test_create_release_at_tested_commit(self):
        spec = {"tag_name": "example-v1.0.0", "body": "Notes"}
        request = Mock(side_effect=[None, None, {"html_url": "https://example.test"}])
        publish([spec], "a" * 40, request)
        request.assert_called_with("releases", dict(spec, target_commitish="a" * 40))

    def test_existing_release_is_skipped(self):
        request = Mock(return_value={"id": 1})
        publish([{"tag_name": "example-v1.0.0"}], "a" * 40, request)
        request.assert_called_once_with("releases/tags/example-v1.0.0", missing_ok=True)

    def test_conflicting_existing_tag_is_never_overwritten(self):
        request = Mock(side_effect=[None, {"ref": "refs/tags/example-v1.0.0"}, {"sha": "b" * 40}])
        with self.assertRaises(ValueError):
            publish([{"tag_name": "example-v1.0.0"}], "a" * 40, request)
        self.assertEqual(request.call_count, 3)
