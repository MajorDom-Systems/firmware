"""Generate the channel site: site/v1/{stable,dev}.json, generated board.json files, index.html, llms.txt.

Each channel document is self-contained and signed: its firmware, boards and host images. A channel is built from its
branch: stable from master, dev from develop (`Tree`). Firmware comes from GitHub Releases, its channel set by the
pre-release flag alone: every release is in dev.json, only full releases in stable.json. Drafts are skipped; a release
whose notes carry the front-matter line `yanked: true` is dropped from both. Mirrors (`[source] type = "url"`) have no
release: their entry comes from the branch's package.toml and points at the upstream URL, on the channel
`[source] channel` names. Downgrades are allowed on dev only (`policy.downgrade`). Dev-only `proto-` boards are listed on
dev only. Host images are those the branch's images workflow publishes (`tools.images`), by digest.
A board.json is published per host-wired board, from master's tree when the board is there, else from develop's.
index.html shows stable, plus what dev adds or changes, hidden behind its "Dev" switch.
"""

import argparse
import html
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tools import board_json
from tools.common import ROOT, Package, is_proto, load_boards, load_packages

CHANNELS = ("stable", "dev")

SITE_URL = "https://majordom-systems.github.io/firmware"
REPO_URL = "https://github.com/MajorDom-Systems/firmware"
RAW_URL = "https://raw.githubusercontent.com/MajorDom-Systems/firmware"
VALIDITY = timedelta(days=90)
DEV_ROW = ' class="dev"'
YANKED = re.compile(r"(?m)^yanked:\s*true\s*$")
MATCH_LABELS = {"board_json": "OS board profile", "dt_model": "Device-tree model"}


class ManifestError(ValueError):
    pass


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def entry(release: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """One manifest entry: build facts from meta.json, URLs from the release; sizes and hashes must agree."""
    assets = {asset["name"]: asset for asset in release["assets"]}
    files = {}
    for key, suffix in (("gbl", ".gbl"), ("s37_full", "_full.s37"), ("cdx", ".cdx.json")):
        name = f"{meta['package']}_{meta['version']}{suffix}"
        if not (asset := assets.get(name)):
            if key == "gbl":
                raise ManifestError(f"{release['tag_name']}: asset {name} missing")
            continue
        file = {"url": asset["browser_download_url"], "size": asset["size"]}
        if digest := asset.get("digest"):
            file["sha256"] = digest.removeprefix("sha256:")
        if known := meta["files"].get(key):
            if file.setdefault("sha256", known["sha256"]) != known["sha256"] or file["size"] != known["size"]:
                raise ManifestError(f"{release['tag_name']}: {name} differs from its meta.json")
        files[key] = file
    keys = ("chip", "sdk", "stack", "protocol", "serial", "requires", "source")
    return {
        "package": meta["package"],
        "version": meta["version"],
        "stability": "dev" if release["prerelease"] else "stable",
        "released_at": release["published_at"],
        **{key: meta[key] for key in keys if key in meta},
        "files": files,
        "notes_url": release["html_url"],
        "notes": meta.get("summary", ""),
    }


def mirror_entry(package: Package) -> dict[str, Any]:
    """A mirror's entry, straight from package.toml: the upstream URL as is, the upstream version."""
    source, data = package.source, package.data
    url = source["url"]
    keys = ("chip", "sdk", "stack", "protocol", "serial", "requires")
    return {
        "package": package.name,
        "version": package.version,
        "stability": source.get("channel", "stable"),
        **{key: data[key] for key in keys if key in data},
        "source": "url",
        "upstream": source.get("upstream", ""),
        "files": {"gbl": {"url": url, "size": source["size"], "sha256": source["sha256"]}},
        "notes_url": url.replace("/releases/download/", "/releases/tag/").rsplit("/", 1)[0] if "/releases/download/" in url else url,
        "notes": data.get("summary", ""),
    }


@dataclass(frozen=True)
class Tree:
    """A channel's branch: its boards and packages, the host images its matrix publishes, and the commit it is at."""

    boards: dict[str, dict]
    packages: dict[str, Package]
    images: Sequence[dict] = ()
    ref: str = "develop"

    @classmethod
    def load(cls, root: Path, images: Sequence[dict] = (), ref: str = "develop") -> "Tree":
        return cls(load_boards(root / "boards"), load_packages(root / "packages"), images, ref)


def manifests(releases: list[dict], metas: dict[str, dict], trees: dict[str, Tree], now: datetime) -> dict[str, dict]:
    """The channel documents, each from its own tree (`trees`: channel → Tree)."""
    released = []
    for release in releases:
        if release.get("draft") or YANKED.search(release.get("body") or ""):
            continue
        if not (meta := metas.get(release["tag_name"])):
            raise ManifestError(f"{release['tag_name']}: no meta.json")
        released.append(entry(release, meta))
    out = {}
    for channel in CHANNELS:
        tree = trees[channel]
        firmware: dict[str, list] = {}
        mirrors = [mirror_entry(p) for p in tree.packages.values() if p.source["type"] == "url"]
        for item in released + mirrors:
            if channel == "dev" or item["stability"] == "stable":
                firmware.setdefault(item["package"], []).append(item)
        for found in firmware.values():
            found.sort(key=lambda i: tuple(int(x) for x in re.findall(r"\d+", i["version"])[:3]), reverse=True)
        out[channel] = {
            "schema": 2,
            "channel": channel,
            "issued_at": iso(now),
            "expires_at": iso(now + VALIDITY),
            "policy": {"downgrade": channel == "dev"},
            "firmware": dict(sorted(firmware.items())),
            "boards": {key: board for key, board in tree.boards.items() if channel == "dev" or not is_proto(key)},
            "images": list(tree.images),
        }
    return out


def added(stable: Sequence, dev: Sequence) -> list[tuple[Any, bool]]:
    """Stable's entries, then those dev adds or changes, flagged as dev."""
    return [(item, False) for item in stable] + [(item, True) for item in dev if item not in stable]


def render_index(channels: dict[str, dict], refs: dict[str, str], template: str) -> str:
    """Stable, plus what dev adds or changes: those rows carry `class="dev"`, hidden until the page's "Dev" switch is on.
    `refs`: channel → the commit its boards are linked at."""
    stable, dev = channels["stable"], channels["dev"]
    firmware = []
    for package in dev["firmware"]:
        listing = ", ".join(f"{board['name']} ({name})" for board in dev["boards"].values()
                            for name, slot in board["slots"].items() if package in slot.get("firmware", []))
        for item, dev_only in added(stable["firmware"].get(package, []), dev["firmware"][package]):
            links = " ".join(f'<a class="btn" href="{html.escape(f["url"])}">{key}</a>' for key, f in item["files"].items())
            channel = "pre-release" if item["stability"] == "dev" else item["stability"]
            serial = item.get("serial", {})
            firmware.append(
                f"<tr{DEV_ROW if dev_only else ''}><td>{html.escape(package)}</td>"
                f"<td>{html.escape(listing)}</td><td>{html.escape(item.get('protocol', ''))}</td>"
                f"<td><a href=\"{html.escape(item['notes_url'])}\">{html.escape(item['version'])}</a></td>"
                f"<td><span class=\"badge{' dev' if dev_only else ''}\">{channel}</span></td><td>{serial.get('baud', '')} {serial.get('flow', '')}</td>"
                f"<td class=\"nowrap\">{links}</td><td><code class=\"hash\" title=\"{item['files']['gbl']['sha256']}\">{item['files']['gbl']['sha256']}</code></td></tr>")
    board_rows = []
    for (key, board), dev_only in added(list(stable["boards"].items()), list(dev["boards"].items())):
        ref = refs["dev" if dev_only else "stable"]
        slots = "<br>".join(html.escape(f"{name}: {', '.join(slot.get('firmware', [])) or 'recognized only'}")
                            for name, slot in board["slots"].items())
        toml = f"boards/{key}/board.toml"
        files = (f'<a class="btn" href="{REPO_URL}/blob/{ref}/{toml}">board.toml</a> '
                 f'<a class="btn" href="{RAW_URL}/{ref}/{toml}">raw</a>')
        if board_json.has_board_json(board):
            files += f' <a class="btn" href="v1/{key}/board.json">board.json</a>'
        board_rows.append(f"<tr{DEV_ROW if dev_only else ''}><td>{html.escape(board['name'])}<br><span class=\"key\">{html.escape(key)}</span></td>"
                          f"<td>{html.escape(match_text(board['match']))}</td><td>{slots}</td><td class=\"nowrap\">{files}</td></tr>")
    issued = datetime.strptime(dev["issued_at"], "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%d %H:%M UTC")
    image_rows = [f"<tr{DEV_ROW if dev_only else ''}><td><code>{html.escape(i['name'])}</code></td><td><code>{html.escape(i['tag'])}</code></td>"
                  f"<td><code class=\"hash\" title=\"{i['digest']}\">{i['digest']}</code></td><td>{html.escape(', '.join(i['platforms']))}</td></tr>"
                  for i, dev_only in added(stable["images"], dev["images"])]
    return (template.replace("{{firmware}}", "\n".join(firmware)).replace("{{boards}}", "\n".join(board_rows))
            .replace("{{images}}", "\n".join(image_rows)).replace("{{issued_at}}", issued).replace("{{site_url}}", SITE_URL))


def match_text(match: dict[str, Any]) -> str:
    """How the hub recognises a board, in words: `USB 10c4:ea60 (SkyConnect v1.0)`."""
    rules = [f"USB {rule['vid']}:{rule['pid']}" + (f" ({', '.join(rule['product'])})" if rule.get("product") else "")
             for rule in match.get("usb", [])]
    rules += [f"{MATCH_LABELS.get(key, key)}: {value}" for key, value in match.items() if key != "usb"]
    return "; ".join(rules)


def render_llms(dev: dict, profiles: Sequence[str]) -> str:
    """`profiles`: the board keys with a board.json, proto ones marked dev."""
    lines = ["# MajorDom firmware", "",
             "> Signed channel for MajorDom radios and supported sticks (Silicon Labs EFR32/ZGM230): firmware, boards and host images. Files are GitHub Release assets, or pinned upstream URLs for mirrors.", "",
             f"- Feeds: {SITE_URL}/v1/stable.json (from master) and {SITE_URL}/v1/dev.json (from develop), each self-contained, with a minisign signature (.minisig)",
             "- Public key: https://github.com/MajorDom-Systems/firmware/blob/develop/keys/minisign.pub",
             "- Flash a .gbl over UART with universal-silabs-flasher or `cpcd -f`; a _full.s37 over SWD with `commander flash`.", "",
             "## Board profiles"]
    lines += [f"- {SITE_URL}/v1/{key}/board.json" + (" (dev)" if is_proto(key) else "") for key in profiles]
    lines += ["", "## Host images (dev channel)"]
    lines += [f"- {i['name']}:{i['tag']} = {i['name']}@{i['digest']} ({', '.join(i['platforms'])})" for i in dev["images"]]
    lines += ["", "## Builds (dev channel)"]
    lines += [f"- {item['package']} {item['version']} ({item['stability']}): {item['files']['gbl']['url']}"
              for items in dev["firmware"].values() for item in items]
    return "\n".join(lines) + "\n"


def generate(releases: list[dict], metas: dict[str, dict], out: Path, now: datetime, dev: Tree, stable: Tree | None = None,
             template: Path = ROOT / "site" / "index.template.html"):
    """`stable` defaults to `dev` (a local build without a master checkout)."""
    trees = {"stable": stable or dev, "dev": dev}
    channels = manifests(releases, metas, trees, now)
    v1 = out / "v1"
    v1.mkdir(parents=True, exist_ok=True)
    for channel, doc in channels.items():
        (v1 / f"{channel}.json").write_text(json.dumps(doc, indent=2) + "\n")
    profiles = []
    for key in channels["dev"]["boards"]:
        tree = trees["stable"] if key in channels["stable"]["boards"] else dev
        if board_json.has_board_json(tree.boards[key]):
            dest = v1 / key / "board.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(board_json.dumps(board_json.board_json(key, tree.boards[key], tree.packages)))
            profiles.append(key)
    refs = {channel: tree.ref for channel, tree in trees.items()}
    (out / "index.html").write_text(render_index(channels, refs, template.read_text()))
    (out / "llms.txt").write_text(render_llms(channels["dev"], profiles))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--releases", type=Path, required=True, help="JSON list from `gh api repos/:repo/releases`")
    parser.add_argument("--metas", type=Path, required=True, help="dir of downloaded *.meta.json, one per release")
    parser.add_argument("--images", type=Path, required=True, help="JSON list from `python3 -m tools.images`, for dev")
    parser.add_argument("--ref", default="develop", help="the commit the dev channel is built from")
    parser.add_argument("--stable-root", type=Path, help="a checkout of master; without it, stable is built from this tree")
    parser.add_argument("--stable-images", type=Path, help="JSON list from `python3 -m tools.images --root <master>`")
    parser.add_argument("--stable-ref", default="master", help="the commit the stable channel is built from")
    parser.add_argument("--out", type=Path, default=ROOT / "site")
    args = parser.parse_args()

    metas = {}
    for path in args.metas.glob("*.meta.json"):
        meta = json.loads(path.read_text())
        metas[f"{meta['package']}-v{meta['version']}"] = meta
    dev = Tree.load(ROOT, json.loads(args.images.read_text()), args.ref)
    stable = None
    if args.stable_root:
        stable = Tree.load(args.stable_root, json.loads(args.stable_images.read_text()), args.stable_ref)
    generate(json.loads(args.releases.read_text()), metas, args.out, datetime.now(UTC), dev, stable)


if __name__ == "__main__":
    main()
