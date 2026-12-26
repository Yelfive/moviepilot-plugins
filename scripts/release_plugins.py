"""Publish one GitHub release per plugin version in the V3 marketplace index."""
import argparse
import ast
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def release_specs(root=ROOT):
    index = json.loads((root / "package.v3.json").read_text(encoding="utf-8"))
    for plugin, metadata in sorted(index.items()):
        version = metadata["version"]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", plugin):
            raise ValueError(f"Invalid plugin ID: {plugin}")
        if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
            raise ValueError(f"Invalid stable version: {plugin} {version}")
        source = root / "plugins.v3" / plugin.lower() / "__init__.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        versions = [
            node.value.value
            for cls in tree.body if isinstance(cls, ast.ClassDef) and cls.name == plugin
            for node in cls.body if isinstance(node, ast.Assign)
            if any(isinstance(target, ast.Name) and target.id == "plugin_version"
                   for target in node.targets) and isinstance(node.value, ast.Constant)
        ]
        if versions != [version]:
            raise ValueError(f"{plugin}: manifest version does not match plugin_version")
        notes = metadata["history"][f"v{version}"]
        if not isinstance(notes, str) or not notes.strip():
            raise ValueError(f"{plugin}: missing release notes for {version}")
        yield {
            "tag_name": f"{plugin.lower()}-v{version}",
            "name": f"{metadata['name']} v{version}",
            "body": notes,
            "draft": False,
            "prerelease": False,
        }


def github_request(path, payload=None, *, missing_ok=False):
    base = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repo = os.environ["GITHUB_REPOSITORY"]
    headers = {
        "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    }
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(f"{base}/repos/{repo}/{path}", data=data, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        if missing_ok and exc.code == 404:
            return None
        raise


def publish(specs, sha, request=github_request):
    for spec in specs:
        tag = spec["tag_name"]
        tag_path = quote(tag, safe="")
        if request(f"releases/tags/{tag_path}", missing_ok=True):
            print(f"Already published: {tag}")
            continue
        # Existing tags are immutable. Never move a tag to a different commit.
        existing = request(f"git/ref/tags/{tag_path}", missing_ok=True)
        if existing:
            commit = request(f"commits/{tag_path}")
            if commit["sha"] != sha:
                raise ValueError(f"Existing tag {tag} references another commit")
        payload = dict(spec, target_commitish=sha)
        try:
            result = request("releases", payload)
        except HTTPError as exc:
            # Concurrent runs may have created the same release.
            if exc.code == 422 and request(f"releases/tags/{tag_path}", missing_ok=True):
                print(f"Already published: {tag}")
                continue
            raise
        print(f"Published: {result['html_url']}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    specs = list(release_specs())
    if args.dry_run:
        print(json.dumps(specs, ensure_ascii=False, indent=2))
    else:
        publish(specs, os.environ["GITHUB_SHA"])


if __name__ == "__main__":
    main()
