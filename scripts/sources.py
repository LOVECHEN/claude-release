"""仅解析发行索引，不运行安装器。"""
import gzip
import hashlib
import io
import json
import re
import tarfile
from collections import defaultdict
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

from archive import Asset, fetch, gh, version

CDN = "https://downloads.claude.ai"
NATIVE = CDN + "/claude-code-releases"
NPM = "https://registry.npmjs.org/@anthropic-ai"
WINGET = "manifests/a/Anthropic/Claude"
BREW_PATH = "Casks/c/claude.rb"
LEGACY = "https://storage.googleapis.com/osprey-downloads-c02f6a0d-347c-492b-a752-3e0651722e97/nest"
TARGETS = {
    "darwin/universal": ("dmg", "zip"),
    "darwin/arm64": ("dmg", "zip"),
    "darwin/x64": ("dmg", "zip"),
    "win32/arm64": ("exe", "msix"),
    "win32/x64": ("exe", "msix"),
    "linux/arm64": ("deb",),
    "linux/x64": ("deb",),
}


def npm_index():
    return json.loads(fetch(NPM + "%2fclaude-code"))


def native_tags():
    tags = gh("api", "--paginate", "repos/anthropics/claude-code/tags?per_page=100",
              "--jq", ".[].name").splitlines()
    return {tag[1:] for tag in tags if re.fullmatch(r"v\d+\.\d+\.\d+", tag)}


def npm_files(v, meta):
    packages = {"claude-code": meta}
    for key, dep in meta.get("optionalDependencies", {}).items():
        name = key.removeprefix("@anthropic-ai/")
        if not re.fullmatch(r"claude-code-(?:darwin|win32|linux)-[a-z0-9-]+", name):
            continue
        packages[name] = json.loads(fetch(f"{NPM}%2f{name}/{version(dep)}"))
    for name, info in packages.items():
        dist = info["dist"]
        tar = f"{name}-{version(info['version'])}.tgz"
        if info["name"] != "@anthropic-ai/" + name or dist["tarball"] != f"{NPM}/{name}/-/{tar}":
            raise ValueError("Unexpected npm package")
        sri = dist.get("integrity")
        if not sri:
            raise ValueError(f"Missing npm SRI: {tar}")
        yield Asset(tar, dist["tarball"], integrity=sri)


def binaries(v, required):
    for suffix in ("", ".zst"):
        name = f"manifest{suffix}.json"
        base = f"{NATIVE}/{v}"
        url = f"{base}/{name}"
        payload = fetch(url, optional=not required or bool(suffix))
        if not payload:
            continue
        doc = json.loads(payload)
        if doc["version"] != v or not doc["platforms"]:
            raise ValueError("Invalid manifest")
        yield Asset(name, url, data=payload)
        yield Asset(name + ".sig", url + ".sig", optional=True)
        for platform, spec in doc["platforms"].items():
            if not re.fullmatch(r"[a-z0-9_-]+", platform):
                raise ValueError(platform)
            binary = spec.get("binary", "claude.exe" if platform.startswith("win") else "claude")
            if not re.fullmatch(r"claude(?:\.exe)?(?:\.zst)?", binary):
                raise ValueError(binary)
            yield Asset(f"claude-{v}-{platform}{binary[6:]}", f"{base}/{platform}/{binary}",
                        spec["checksum"], spec["size"])
            if "bundle" in spec:
                bundle = spec["bundle"]
                yield Asset(f"claude-{v}-{platform}.app.tar.zst", f"{base}/{platform}/claude.app.tar.zst",
                            bundle["checksum"], bundle["size"])


def desktop_build(url):
    match = re.fullmatch(r"https://downloads\.claude\.ai/releases(?:-offline)?/"
                         r"[\w-]+/[\w-]+/([\d.]+)/Claude-([0-9a-f]{40})(?:-offline)?\.\w+", url)
    if not match:
        raise ValueError(f"Unexpected desktop build: {url}")
    return version(match[1]), match[2]


def current_desktop(offline):
    builds = defaultdict(dict)
    for platform, formats in TARGETS.items():
        if offline and platform.endswith("universal"):
            continue
        if not offline and platform == "darwin/x64":
            continue
        for fmt in (("offline",) if offline else formats[:1]):
            url = fetch(f"https://api.anthropic.com/api/desktop/{platform}/{fmt}/latest/redirect",
                        optional=True, redirect=True)
            if url:
                v, commit = desktop_build(url)
                builds[v][platform] = commit
    if not builds:
        raise ValueError("No desktop builds")
    return builds


def desktop_files(v, builds, offline, hashes=None):
    root = "releases-offline" if offline else "releases"
    suffix = "-offline" if offline else ""
    for platform, formats in TARGETS.items():
        if offline:
            if platform.endswith("universal"):
                continue
            formats = (formats[-1] if not platform.startswith("darwin") else "dmg",)
        commit = builds.get(platform, next(iter(builds.values())))
        for fmt in formats:
            url = f"{CDN}/{root}/{platform}/{v}/Claude-{commit}{suffix}.{fmt}"
            name = f"Claude-{v}-{platform.replace('/', '-')}{suffix}.{fmt}"
            expected = (hashes or {}).get(url, "")
            yield Asset(name, url, sha256=expected, optional=True)


def winget_index():
    items = json.loads(gh("api", f"repos/microsoft/winget-pkgs/contents/{WINGET}"))
    return {i["name"] for i in items if re.fullmatch(r"\d+\.\d+\.\d+", i["name"])}


def cask_index():
    pages = json.loads(gh("api", "--paginate", "--slurp",
                          f"repos/Homebrew/homebrew-cask/commits?path={BREW_PATH}&per_page=100"))
    refs = {}
    for page in pages:
        for item in page:
            match = re.match(r"claude\s+(\d+\.\d+\.\d+)\b", item["commit"]["message"], re.I)
            if match and re.fullmatch("[a-f0-9]{40}", item["sha"]):
                refs.setdefault(match[1], item["sha"])
    if not refs:
        raise ValueError("No Homebrew history")
    return refs


def cask_build(v, ref):
    # 只读取配方中的版本、构建号和哈希，绝不执行 Ruby。
    body = fetch(f"https://raw.githubusercontent.com/Homebrew/homebrew-cask/{ref}/{BREW_PATH}").decode()
    build = re.search(r'^\s*version "' + re.escape(v) + r',([0-9a-f]{40})"', body, re.M)
    checksum = re.search(r'^\s*sha256 "([0-9a-f]{64})"', body, re.M)
    if not build or not checksum:
        raise ValueError(f"Unexpected cask {v} at {ref}")
    commit = build[1]
    if LEGACY in body:
        url = f"{LEGACY}/release-{v}-artifact-{commit}.zip"
    else:
        url = f"{CDN}/releases/darwin/universal/{v}/Claude-{commit}.zip"
    return commit, url, checksum[1]


def mac_feed():
    builds = {}
    for arch in ("universal", "arm64", "x64"):
        body = fetch(f"{CDN}/releases/darwin/{arch}/RELEASES.json", optional=True)
        if body:
            for record in json.loads(body)["releases"]:
                v, commit = desktop_build(record["updateTo"]["url"])
                builds.setdefault(v, {})["darwin/" + arch] = commit
    return builds


def winget_files(v):
    raw = f"https://raw.githubusercontent.com/microsoft/winget-pkgs/master/{WINGET}/{v}"
    yaml = fetch(f"{raw}/Anthropic.Claude.installer.yaml").decode()
    return dict(re.findall(r"InstallerUrl: (https://\S+)\s+InstallerSha256: ([0-9a-fA-F]{64})", yaml))


def historical_desktop(v, offline, win, brew, feed):
    builds = dict(feed.get(v, {}))
    hashes = winget_files(v) if v in win else {}
    extras = []
    for url, sha in list(hashes.items()):
        if url.startswith(CDN + "/releases/win32/"):
            ver, commit = desktop_build(url)
            if ver == v:
                builds["win32/" + url.split("/")[5]] = commit
        elif url.startswith(("https://storage.googleapis.com/claude-desktop/", LEGACY + "/", CDN + "/")):
            extras.append(Asset(f"Claude-{v}-win32-{len(extras)}.{url.rsplit('.',1)[1]}",
                                url, sha, optional=True))
    if v in brew and "darwin/universal" not in builds:
        commit, url, sha = cask_build(v, brew[v])
        builds["darwin/universal"] = commit
        hashes[url] = sha
        if url.startswith(LEGACY):
            extras.append(Asset(f"Claude-{v}-darwin-universal-legacy.zip", url, sha, optional=True))
    if not offline:
        yield from extras
    if builds:
        for mode in ((True,) if offline else (False, True)):
            yield from desktop_files(v, builds, mode, hashes)


def paragraphs(blob, sep):
    for block in blob.decode().strip().split("\n\n"):
        yield dict(line.split(sep, 1) for line in block.splitlines() if sep in line and not line.startswith(" "))


def debs(product, channel):
    base = f"{CDN}/{product}/apt/{channel}"
    for arch in ("amd64", "arm64"):
        blob = fetch(f"{base}/dists/{channel}/main/binary-{arch}/Packages")
        for entry in paragraphs(blob, ": "):
            if entry.get("Package") == product:
                path = entry["Filename"]
                yield version(entry["Version"].split("-")[0]), Asset(
                    PurePosixPath(path).name, f"{base}/{path}", entry["SHA256"], int(entry["Size"]))


def rpms(channel):
    base = f"{CDN}/claude-code/rpm/{channel}"
    root = ET.fromstring(fetch(f"{base}/repodata/repomd.xml"))
    primary = root.find("{*}data[@type='primary']")
    blob = fetch(base + "/" + primary.find("{*}location").get("href"))
    if hashlib.sha256(blob).hexdigest() != primary.findtext("{*}checksum"):
        raise ValueError("Bad RPM index")
    for pkg in ET.fromstring(gzip.decompress(blob)):
        if pkg.findtext("{*}name") != "claude-code":
            continue
        path = pkg.find("{*}location").get("href")
        yield version(pkg.find("{*}version").get("ver")), Asset(
            PurePosixPath(path).name, f"{base}/{path}", pkg.findtext("{*}checksum"),
            int(pkg.find("{*}size").get("package")))


def alpine(channel):
    for arch in ("x86_64", "aarch64"):
        base = f"{CDN}/claude-code/apk/{channel}/{arch}"
        # Alpine 将签名和索引放在连续的 gzip/tar 成员里。
        blob = gzip.decompress(fetch(base + "/APKINDEX.tar.gz"))
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:", ignore_zeros=True) as tar:
            index = tar.extractfile("APKINDEX").read()
        for entry in paragraphs(index, ":"):
            if entry.get("P") == "claude-code":
                revision = entry["V"]
                yield version(revision.split("-")[0]), Asset(
                    f"claude-code-{revision}-alpine-{arch}.apk",
                    f"{base}/claude-code-{revision}.apk", size=int(entry["S"]))


def linux_index(desktop=False):
    index = defaultdict(dict)
    for channel in (("stable",) if desktop else ("latest", "stable")):
        streams = [debs("claude-desktop" if desktop else "claude-code", channel)]
        if not desktop:
            streams.extend([rpms(channel), alpine(channel)])
        for stream in streams:
            for v, asset in stream:
                existing = index[v].get(asset.name)
                if existing and (asset.sha256, asset.size) != (existing.sha256, existing.size):
                    asset.name = channel + "-" + asset.name
                index[v].setdefault(asset.name, asset)
    return index
