import hashlib
import json
from pathlib import Path

from tools import images

INDEX = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [
    {"platform": {"os": "linux", "architecture": "arm64"}},
    {"platform": {"os": "linux", "architecture": "amd64"}},
    {"platform": {"os": "unknown", "architecture": "unknown"}},  # a build attestation
]}).encode()


def test_the_published_images_are_the_images_workflows_matrix():
    assert images.published() == [("multiprotocol", "sisdk-2025.6.3-avahi"), ("otbr", "openthread-acc61230")]


def test_the_published_images_of_another_checkout(tmp_path: Path):
    workflow = tmp_path / ".github/workflows/images.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("    matrix:\n      include:\n        - name: otbr\n          tag: openthread-old\n")
    assert images.published(tmp_path) == [("otbr", "openthread-old")]


def test_an_image_resolves_to_its_index_digest_and_platforms():
    asked = []

    def fetch(url: str, headers: dict[str, str]) -> bytes:
        asked.append(url)
        return b'{"token": "t"}' if "/token" in url else INDEX

    assert images.resolve("otbr", "openthread-acc61230", fetch) == {
        "name": "ghcr.io/majordom-systems/otbr",
        "tag": "openthread-acc61230",
        "digest": f"sha256:{hashlib.sha256(INDEX).hexdigest()}",
        "platforms": ["linux/arm64", "linux/amd64"],
    }
    assert asked[-1] == "https://ghcr.io/v2/majordom-systems/otbr/manifests/openthread-acc61230"
