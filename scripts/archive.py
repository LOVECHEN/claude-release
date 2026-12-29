"""按版本发布。安装包仅落在 runner 临时目录，从不执行。"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

REPO = "LOVECHEN/claude-release"
PART = 1800 * 1024 * 1024
VERSION = r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?"


def version(value):
    if not re.fullmatch(VERSION, value):
        raise ValueError(f"Invalid version: {value!r}")
    return value


def newest(values):
    def key(v):
        main, _, suffix = version(v).partition("-")
        return (*map(int, main.split(".")), not suffix, suffix)
    return sorted(set(values), key=key, reverse=True)


def run(*cmd, **kwargs):
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE, **kwargs).stdout


def fetch(url, dest=None, *, optional=False, redirect=False):
    if urlparse(url).scheme != "https":
        raise ValueError("HTTPS required")
    args = ["curl", "-sS", "--proto", "=https", "--connect-timeout", "20",
            "--retry", "3", "--max-time", "900" if dest else "90"]
    if not redirect:
        args.append("-L")
    if dest or redirect:
        args.extend(["-o", str(dest or os.devnull)])
    result = run(*args, "-w", r"\n%{http_code}:%{redirect_url}", url)
    data, status = result.rsplit(b"\n", 1)
    code, location = status.decode().split(":", 1)
    if optional and code in ("404", "410"):
        return None
    if redirect and code in ("301", "302", "303", "307", "308"):
        return location
    if code != "200" or redirect:
        raise RuntimeError(f"HTTP {code}: {url.split('?')[0]}")
    return data


@dataclass
class Asset:
    name: str
    url: str
    sha256: str = ""
    size: int = 0
    integrity: str = ""
    data: bytes | Path | None = None
    optional: bool = False


def digest(path, algo="sha256"):
    with path.open("rb") as f:
        return hashlib.file_digest(f, algo).digest()


def check(asset, path):
    size = path.stat().st_size
    if not size or (asset.size and asset.size != size):
        raise ValueError(f"Size mismatch: {asset.name}")
    sha = digest(path).hex()
    if asset.sha256 and sha != asset.sha256.lower():
        raise ValueError(f"SHA-256 mismatch: {asset.name}")
    if asset.integrity:
        algo, value = asset.integrity.split("-", 1)
        if algo not in ("sha512", "sha256", "sha1") or digest(path, algo) != base64.b64decode(value):
            raise ValueError(f"npm integrity mismatch: {asset.name}")
    with path.open("rb") as f:
        magic = f.read(512)
        if asset.name.endswith(".dmg"):
            f.seek(-512, 2)
            if f.read(4) != b"koly":
                raise ValueError("Not a DMG")
    types = {".zip": b"PK", ".msix": b"PK", ".exe": b"MZ", ".deb": b"!<arch>",
             ".rpm": b"\xed\xab\xee\xdb", ".apk": (b"PK", b"\x1f\x8b"), ".tgz": b"\x1f\x8b"}
    if not magic.startswith(types.get(path.suffix, b"")) or magic.lstrip().startswith(b"<"):
        raise ValueError(f"Unexpected content: {asset.name}")
    return sha


def parts(path, limit=PART):
    if path.stat().st_size < 2**31 and limit == PART:
        yield path
        return
    with path.open("rb") as source:
        for n in range((path.stat().st_size + limit - 1) // limit):
            target = path.with_name(f"{path.name}.part{n+1:03}")
            with target.open("wb") as out:
                remaining = limit
                while remaining and (chunk := source.read(min(remaining, 1024**2))):
                    out.write(chunk)
                    remaining -= len(chunk)
            yield target
            target.unlink()


def gh(*args):
    return run("gh", *args).decode().strip()


def releases():
    rows = gh("api", "--paginate", f"repos/{REPO}/releases?per_page=100", "--jq",
              '.[] | {tag_name,draft,assets: [.assets[]|{name,digest,state,size}]} | @json')
    return {r["tag_name"]: r for r in map(json.loads, rows.splitlines())}


def report(scope, versions, known, failed=(), unavailable=()):
    versions = set(versions)
    pending, drafts, broken = [], [], []
    for v in sorted(versions):
        release = known.get(f"{scope}-{v}")
        if not release or release["draft"]:
            pending.append(v)
            if release:
                drafts.append(v)
        elif "assets" in release:
            assets = release["assets"]
            if (not {"sources.json", "SHA256SUMS.txt"} <= {a["name"] for a in assets}
                    or len(assets) < 3 or any(a["state"] != "uploaded" or not a["size"] for a in assets)):
                broken.append(v)
    total = len(versions)
    lines = [f"### {scope}: {total - len(pending)}/{total} 已发布",
             f"待补 {len(pending)}（含草稿 {len(drafts)}） · 本轮失败 {len(failed)} · 附件异常 {len(broken)}"]
    for name, values in (("失败", failed), ("附件异常", broken), ("缺少上游文件", unavailable),
                         ("草稿", drafts), ("待补版本", pending)):
        if values:
            lines += ["", f"{name}: " + ", ".join(values)]
    print("\n".join(lines), flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
            print("\n\n".join(lines), file=out)
    if failed or broken:
        raise RuntimeError(f"{scope}: failed {failed}, incomplete {broken}")


def upload_file(tag, path):
    for attempt in range(3):
        try:
            gh("release", "upload", tag, str(path), "-R", REPO, "--clobber")
            return
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            time.sleep(15 * (attempt + 1))


def publish(known, tag, title, assets, latest=False):
    old = known.get(tag)
    if old and not old["draft"]:
        print("Already published:", tag, flush=True)
        return
    uploaded = {a["name"]: a.get("digest") if a.get("state") == "uploaded" else None
                for a in (old or {}).get("assets", [])}
    if not old:
        gh("release", "create", tag, "-R", REPO, "--draft", "--title", title,
           "--target", "main", "--notes", "Verifying assets")
    def upload(path, sha):
        if uploaded.get(path.name) != "sha256:" + sha:
            upload_file(tag, path)

    with tempfile.TemporaryDirectory() as tmp:
        files, sums, whole, names = [], [], [], set()
        for asset in assets:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]+", asset.name) or asset.name in names:
                raise ValueError(f"Invalid/duplicate name: {asset.name}")
            names.add(asset.name)
            path = Path(tmp, asset.name)
            print(tag, asset.name, flush=True)
            if (asset.sha256 and 0 < asset.size < 2**31
                    and uploaded.get(asset.name) == "sha256:" + asset.sha256.lower()):
                files.append(dict(name=asset.name, url=asset.url, bytes=asset.size, sha256=asset.sha256.lower()))
                sums.append(f"{asset.sha256.lower()}  {asset.name}\n")
                continue
            if isinstance(asset.data, Path):
                shutil.copyfile(asset.data, path)
            elif asset.data is not None:
                path.write_bytes(asset.data)
            elif fetch(asset.url, path, optional=asset.optional) is None:
                path.unlink(missing_ok=True)
                continue
            sha = check(asset, path)
            record = dict(name=asset.name, url=asset.url, bytes=path.stat().st_size, sha256=sha)
            if asset.integrity:
                record["integrity"] = asset.integrity
            for part in parts(path):
                checksum = sha if part == path else digest(part).hex()
                upload(part, checksum)
                sums.append(f"{checksum}  {part.name}\n")
                if part != path:
                    record.setdefault("parts", []).append(part.name)
            if "parts" in record:
                whole.append(f"{sha}  {path.name}\n")
            files.append(record)
            path.unlink()
        if not files:
            raise ValueError(f"No downloadable files: {tag}")
        metadata = {"sources.json": json.dumps(files, indent=2) + "\n",
                    "SHA256SUMS.txt": "".join(sums)}
        if whole:
            metadata["SHA256SUMS.full.txt"] = "".join(whole)
        expected = set(metadata) | {s.split("  ")[1].strip() for s in sums}
        for name in uploaded.keys() - expected:
            gh("release", "delete-asset", tag, name, "-R", REPO, "--yes")
        for name, body in metadata.items():
            path = Path(tmp, name)
            path.write_text(body)
            upload(path, digest(path).hex())
        remote = json.loads(gh("release", "view", tag, "-R", REPO, "--json", "assets"))["assets"]
        digests = {name: sha for sha, name in (s.strip().split("  ", 1) for s in sums)}
        digests.update({name: hashlib.sha256(body.encode()).hexdigest() for name, body in metadata.items()})
        if ({a["name"] for a in remote} != expected
                or any(a["state"] != "uploaded" or a.get("digest") != "sha256:" + digests[a["name"]]
                       for a in remote)):
            raise ValueError(f"Remote asset verification failed: {tag}")
        notes = "文件来源及完整哈希见 sources.json，下载后按 SHA256SUMS.txt 校验。"
        if whole:
            notes += "\n\n分卷按编号拼接后，再用 SHA256SUMS.full.txt 校验完整文件。"
        notes += "\n\n| 文件 | MiB | 来源 |\n|---|---:|---|\n"
        for f in files:
            notes += f"| {f['name']} | {f['bytes']/2**20:.1f} | [上游]({f['url']}) |\n"
        gh("release", "edit", tag, "-R", REPO, "--notes", notes,
           "--target", "main", "--draft=false", "--latest=" + str(latest).lower())
        known[tag] = {"draft": False}
        print(f"Published {tag}: {len(files)} files", flush=True)
        return len(expected) + 2
