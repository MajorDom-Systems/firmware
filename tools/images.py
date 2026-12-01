"""Resolve the host images `.github/workflows/images.yml` publishes to their digest and platforms on GHCR, for the
channel feeds: `python3 -m tools.images [--root <checkout>] > images.json`. The images are public: the registry is read anonymously."""

import argparse
import hashlib
import json
import re
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tools.common import ROOT

REGISTRY = "ghcr.io"
OWNER = "majordom-systems"
MATRIX = re.compile(r"(?m)^\s+- name: (\S+).*\n\s+tag: (\S+)")
INDEX = "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json"

type Fetch = Callable[[str, dict[str, str]], bytes]


def published(root: Path = ROOT) -> list[tuple[str, str]]:
    """Each image's name and tag, as the images workflow's matrix in the checkout `root` pushes them."""
    return MATRIX.findall((root / ".github/workflows/images.yml").read_text())


def fetch(url: str, headers: dict[str, str]) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        return response.read()


def resolve(name: str, tag: str, get: Fetch = fetch) -> dict[str, Any]:
    """The image index `tag` points at: its digest, and the platforms it carries (build attestations are no platform)."""
    repository = f"{OWNER}/{name}"
    token = json.loads(get(f"https://{REGISTRY}/token?scope=repository:{repository}:pull", {}))["token"]
    index = get(f"https://{REGISTRY}/v2/{repository}/manifests/{tag}", {"Authorization": f"Bearer {token}", "Accept": INDEX})
    platforms = [m["platform"] for m in json.loads(index)["manifests"]]
    return {
        "name": f"{REGISTRY}/{repository}",
        "tag": tag,
        "digest": f"sha256:{hashlib.sha256(index).hexdigest()}",
        "platforms": [f"{p['os']}/{p['architecture']}" for p in platforms if p["os"] != "unknown"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout whose images workflow to read")
    print(json.dumps([resolve(name, tag) for name, tag in published(parser.parse_args().root)], indent=2))


if __name__ == "__main__":
    main()
