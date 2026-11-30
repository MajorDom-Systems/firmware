import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tools.common import ROOT, load_packages
from tools.manifest_gen import ManifestError, Tree, generate, render_index
from tools.manifest_gen import manifests as make

NOW = datetime(2026, 11, 19, tzinfo=UTC)
SHA = "a" * 64


PACKAGE = "mg21-multipan"


def meta(version: str, package: str = PACKAGE) -> dict:
    return {"package": package, "version": version, "chip": "EFR32MG21", "protocol": "silabs-cpc", "summary": "s",
            "serial": {"baud": 115200, "flow": "none"}, "source": "build",
            "files": {"gbl": {"name": f"{package}_{version}.gbl", "sha256": SHA, "size": 10}}}


def release(version: str, prerelease: bool = False, digest: str | None = SHA, package: str = PACKAGE,
            **extra) -> dict:
    name = f"{package}_{version}.gbl"
    asset = {"name": name, "size": 10, "browser_download_url": f"https://example/{name}"}
    if digest:
        asset["digest"] = f"sha256:{digest}"
    return {"tag_name": f"{package}-v{version}", "prerelease": prerelease, "draft": False,
            "published_at": "2026-11-19T00:00:00Z", "html_url": "https://example/tag", "body": "",
            "assets": [asset], **extra}


def metas(*versions: str) -> dict[str, dict]:
    return {f"{PACKAGE}-v{v}": meta(v) for v in versions}


def versions(doc: dict, package: str = PACKAGE) -> list[str]:
    return [i["version"] for i in doc["firmware"].get(package, [])]


def manifests(releases: list[dict], metas: dict, packages: dict | None = None) -> dict:
    tree = Tree({}, packages or {})
    return make(releases, metas, {"stable": tree, "dev": tree}, NOW)


def test_prerelease_only_in_dev_sorted_newest_first():
    out = manifests([release("1.0.0"), release("1.1.0", prerelease=True), release("1.0.10")], metas("1.0.0", "1.1.0", "1.0.10"))
    assert versions(out["stable"]) == ["1.0.10", "1.0.0"]
    assert versions(out["dev"]) == ["1.1.0", "1.0.10", "1.0.0"]
    assert out["dev"]["firmware"][PACKAGE][0]["stability"] == "dev"


def test_downgrade_policy_dev_only():
    out = manifests([], {})
    assert out["stable"]["policy"] == {"downgrade": False}
    assert out["dev"]["policy"] == {"downgrade": True}
    assert (out["dev"]["issued_at"], out["dev"]["expires_at"]) == ("2026-11-19T00:00:00Z", "2027-02-17T00:00:00Z")


def test_drafts_and_yanked_are_dropped():
    releases = [release("1.0.0", draft=True), release("1.0.1", body="---\nyanked: true\n---\nbad build")]
    out = manifests(releases, metas("1.0.0", "1.0.1"))
    assert versions(out["dev"]) == []


def test_asset_digest_must_match_meta():
    with pytest.raises(ManifestError, match="differs"):
        manifests([release("1.0.0", digest="b" * 64)], metas("1.0.0"))


def test_meta_sha_used_when_api_has_no_digest():
    out = manifests([release("1.0.0", digest=None)], metas("1.0.0"))
    assert out["stable"]["firmware"][PACKAGE][0]["files"]["gbl"]["sha256"] == SHA


def test_missing_gbl_or_meta_fails():
    with pytest.raises(ManifestError, match="missing"):
        manifests([release("1.0.0") | {"assets": []}], metas("1.0.0"))
    with pytest.raises(ManifestError, match="no meta.json"):
        manifests([release("1.0.0")], {})


def test_a_full_release_is_stable_whichever_boards_list_it():
    rel = release("1.0.0", package="mg26-multipan-pa04-pa05")
    out = manifests([rel], {rel["tag_name"]: meta("1.0.0", "mg26-multipan-pa04-pa05")})
    assert versions(out["stable"], "mg26-multipan-pa04-pa05") == versions(out["dev"], "mg26-multipan-pa04-pa05") == ["1.0.0"]


def test_mirrors_come_from_package_toml_with_the_upstream_url_and_version():
    out = manifests([], {}, load_packages())
    assert out["stable"]["firmware"] == {}
    zigbee = out["dev"]["firmware"]["skyconnect-zigbee"][0]
    assert (zigbee["version"], zigbee["stability"], zigbee["protocol"]) == ("7.5.1", "dev", "ezsp")
    assert zigbee["files"]["gbl"] == {
        "url": "https://github.com/NabuCasa/silabs-firmware-builder/releases/download/v2026.02.23/skyconnect_zigbee_ncp_7.5.1.0.gbl",
        "size": 241512,
        "sha256": "5b9221fc1decb687cfe822de119443db06728a53a7ce465c7a14ef73c8e146ad",
    }
    assert zigbee["notes_url"] == "https://github.com/NabuCasa/silabs-firmware-builder/releases/tag/v2026.02.23"
    assert versions(out["dev"], "skyconnect-thread") == ["2.7.2"]


def test_generate_writes_self_contained_feeds(tmp_path: Path):
    generate([release("1.0.0", prerelease=True)], metas("1.0.0"), tmp_path, NOW, Tree.load(ROOT, [IMAGE]))
    stable, dev = (json.loads((tmp_path / f"v1/{c}.json").read_text()) for c in ("stable", "dev"))
    assert versions(dev) == ["1.0.0"] and "skyconnect-zigbee" in dev["firmware"] and stable["firmware"] == {}
    assert "mg26-multipan-pa04-pa05" not in dev["firmware"]
    assert dev["boards"]["nabucasa/skyconnect"]["slots"]["radio"]["firmware"] == ["skyconnect-zigbee", "skyconnect-thread"]
    assert "majordom/proto-hub1-cm4-devkits/r1" in dev["boards"] and not any("proto-" in key for key in stable["boards"])
    assert stable["images"] == dev["images"] == [IMAGE] and stable["schema"] == 2
    assert sorted(p.name for p in (tmp_path / "v1").iterdir()) == ["dev.json", "majordom", "stable.json"]
    index = (tmp_path / "index.html").read_text()
    assert "Home Assistant SkyConnect / Connect ZBT-1 (radio)" in index and "{{" not in index
    assert 'href="v1/dev.json"' in index
    llms = (tmp_path / "llms.txt").read_text()
    assert f"{PACKAGE} 1.0.0 (dev)" in llms and "mg26-multipan-pa04-pa05" not in llms
    assert "https://majordom-systems.github.io/firmware/v1/stable.json" in llms and "majordom.io" not in llms


def test_index_hides_dev_entries_behind_the_show_dev_toggle(tmp_path: Path):
    rel = release("1.0.0", package="mg26-multipan-pa04-pa05")
    found = {rel["tag_name"]: meta("1.0.0", "mg26-multipan-pa04-pa05"), **metas("2.0.0")}
    generate([rel, release("2.0.0")], found, tmp_path, NOW, Tree.load(ROOT))
    index = (tmp_path / "index.html").read_text()
    rows = {re.search(r"<td>([^<]+)</td>", row)[1]: row for row in re.findall(r"<tr[^>]*><td>.*?</tr>", index)}
    assert rows["mg26-multipan-pa04-pa05"].startswith("<tr><td>")  # a full release, though only a proto board lists it
    assert "MajorDom Hub 1 prototype" in rows["mg26-multipan-pa04-pa05"]
    assert rows["skyconnect-zigbee"].startswith('<tr class="dev">')  # on the dev channel only
    assert rows[PACKAGE].startswith("<tr><td>")
    assert 'id="show-dev"' in index and "body:not(:has(#show-dev:checked)) tr.dev { display: none; }" in index


def test_generate_publishes_board_json_of_public_host_wired_boards(tmp_path: Path):
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "packages", root / "packages")
    shutil.copytree(ROOT / "boards/majordom/proto-hub1-cm4-devkits/r1", root / "boards/majordom/hub1-cm4/r1")
    generate([], {}, tmp_path / "out", NOW, Tree.load(root), template=ROOT / "site/index.template.html")
    doc = json.loads((tmp_path / "out/v1/majordom/hub1-cm4/r1/board.json").read_text())
    assert (doc["board"], doc["revision"]) == ("hub1-cm4", 1)
    assert [s["name"] for s in doc["slots"]] == ["mg26", "zwave"]


def test_the_index_shows_the_host_images(tmp_path: Path):
    generate([], {}, tmp_path, NOW, Tree.load(ROOT, [IMAGE]))
    index = (tmp_path / "index.html").read_text()
    assert "<tr><td><code>ghcr.io/majordom-systems/otbr</code></td><td><code>openthread-acc61230</code></td>" in index
    assert f'title="sha256:{SHA}">sha256:{SHA}</code>' in index and "linux/arm64, linux/amd64" in index
    assert "majordom-systems/otbr:openthread-acc61230" in (tmp_path / "llms.txt").read_text()


def test_each_channel_is_built_from_its_branch(tmp_path: Path):
    master = tmp_path / "master"
    shutil.copytree(ROOT / "packages", master / "packages")
    shutil.copytree(ROOT / "boards/nabucasa", master / "boards/nabucasa")
    newer = IMAGE | {"tag": "openthread-new", "digest": "sha256:" + "b" * 64}
    generate([], {}, tmp_path / "out", NOW, Tree.load(ROOT, [newer], "dev-sha"), Tree.load(master, [IMAGE], "master-sha"))
    stable, dev = (json.loads((tmp_path / f"out/v1/{c}.json").read_text()) for c in ("stable", "dev"))
    assert list(stable["boards"]) == ["nabucasa/skyconnect"] and "sonoff/zbdongle-p" in dev["boards"]
    assert (stable["images"], dev["images"]) == ([IMAGE], [newer])
    index = (tmp_path / "out/index.html").read_text()
    rows = re.findall(r"<tr[^>]*>.*?</tr>", index)
    skyconnect = next(r for r in rows if ">nabucasa/skyconnect</span>" in r)
    zbdongle = next(r for r in rows if ">sonoff/zbdongle-p</span>" in r)
    assert skyconnect.startswith("<tr><td>") and "/blob/master-sha/" in skyconnect and index.count(">nabucasa/skyconnect</span>") == 1
    assert zbdongle.startswith('<tr class="dev">') and "/blob/dev-sha/" in zbdongle
    assert next(r for r in rows if "openthread-new" in r).startswith('<tr class="dev">')
    assert next(r for r in rows if "openthread-acc61230" in r).startswith("<tr><td>")


IMAGE = {"name": "ghcr.io/majordom-systems/otbr", "tag": "openthread-acc61230", "digest": f"sha256:{SHA}",
         "platforms": ["linux/arm64", "linux/amd64"]}


def test_proto_boards_publish_their_board_json_on_the_dev_side_only(tmp_path: Path):
    generate([], {}, tmp_path, NOW, Tree.load(ROOT))
    key = "majordom/proto-hub1-cm4-devkits/r1"
    doc = json.loads((tmp_path / f"v1/{key}/board.json").read_text())
    assert (doc["board"], [s["name"] for s in doc["slots"]]) == ("proto-hub1-cm4-devkits", ["mg26", "zwave"])
    assert key not in json.loads((tmp_path / "v1/stable.json").read_text())["boards"]
    assert key in json.loads((tmp_path / "v1/dev.json").read_text())["boards"]
    index = (tmp_path / "index.html").read_text()
    row = next(r for r in re.findall(r"<tr[^>]*>.*?</tr>", index) if f'href="v1/{key}/board.json"' in r)
    assert row.startswith('<tr class="dev">') and "proto-hub1-cm4-devkits" in row
    llms = (tmp_path / "llms.txt").read_text()
    assert f"https://majordom-systems.github.io/firmware/v1/{key}/board.json (dev)" in llms


def test_the_index_lists_boards_with_their_match_and_slots(tmp_path: Path):
    generate([], {}, tmp_path, NOW, Tree.load(ROOT))
    index = (tmp_path / "index.html").read_text()
    row = next(r for r in re.findall(r"<tr[^>]*>.*?</tr>", index) if ">nabucasa/skyconnect</span></td>" in r)
    assert row.startswith("<tr><td>") and "USB 10c4:ea60 (SkyConnect v1.0, Home Assistant Connect ZBT-1)" in row
    assert "radio: skyconnect-zigbee, skyconnect-thread" in row
    toml = "MajorDom-Systems/firmware/develop/boards/nabucasa/skyconnect/board.toml"
    assert 'href="https://github.com/MajorDom-Systems/firmware/blob/develop/boards/nabucasa/skyconnect/board.toml"' in row
    assert f'href="https://raw.githubusercontent.com/{toml}"' in row and "board.json" not in row  # a USB stick has no OS profile


def test_the_index_lays_out_its_sections_and_feeds_at_body_size():
    template = (ROOT / "site/index.template.html").read_text()
    empty = {"issued_at": "2026-11-19T00:00:00Z", "firmware": {}, "boards": {}, "images": []}
    index = render_index({"stable": empty, "dev": empty}, {"stable": "master", "dev": "develop"}, template)
    assert re.findall(r"<code>https://majordom-systems.github.io/firmware/v1/([^<]+)</code>", index) == ["stable.json", "dev.json"]
    for name in ("stable.json", "dev.json"):
        assert f'href="v1/{name}">View</a>' in index and f'href="v1/{name}" download>' in index and f'href="v1/{name}.minisig">' in index
    assert index.count("Issued 2026-11-19 00:00 UTC.") == 1 and "{{" not in index
    headings = re.findall(r"<h2>([^<]+)</h2>", index)
    assert headings == ["Feeds", "Containers", "RCP Firmware", "Recognized Boards"]
    header, main = index.split("<main", 1)
    assert 'id="show-dev"' in header, "the channel switch controls every section, so it sits in the header"
    firmware = main.split('<section id="firmware">')[1].split('</section>')[0]
    assert "<h3>Flashing by hand</h3>" in firmware
    assert not re.search(r"font-size:\s*\.\d|font-size:\s*0\.|<small", index), "no text below body size"
