"""第三方传输只作候选来源；仅保留通过官方证书校验的独立 APK。"""
import os
import re
import shutil
import tempfile
from pathlib import Path
from zipfile import ZipFile

from archive import Asset, fetch, publish, run

PACKAGE = "com.anthropic.claude"
# https://claude.ai/.well-known/assetlinks.json
SIGNERS = {
    "305a1e8a432e5ec0c612b2465359c3b88e3c95d6253599ac6088562b818b64a0",
    "ed0b07c55cc0a9a0085e2c7779e6abf85a4c5f1e6b236c940a77fe7b2b1c20cb",
}


def inspect_apk(path, tools):
    output = run(tools / "apksigner", "verify", "--print-certs", path).decode()
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest: (\w+)$", output, re.M)
    if len(certs) != 1 or certs[0].lower() not in SIGNERS:
        raise ValueError("Unknown Android signer")
    info = run(tools / "aapt", "dump", "badging", path).decode().splitlines()[0]
    pkg = re.search(r"package: name='([^']+)' versionCode='(\d+)'", info)
    if not pkg or pkg[1] != PACKAGE:
        raise ValueError("Wrong Android package")
    split = re.search(r" split='([\w.-]+)'", info)
    return pkg[2], certs[0], split[1] if split else "base"


def unpack(bundle):
    with ZipFile(bundle) as z:
        if "AndroidManifest.xml" in z.namelist():
            yield bundle
            return
        members = [i for i in z.infolist() if i.filename.endswith(".apk")]
        if len(members) > 150 or sum(i.file_size for i in members) > 1024**3:
            raise ValueError("Oversized APK bundle")
        for n, member in enumerate(members):
            path = bundle.with_name(f"part-{n}.apk")
            with z.open(member) as src, path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            yield path


def android(known, requested):
    tools = max(p for p in (Path(os.environ["ANDROID_HOME"]) / "build-tools").iterdir()
                if (p / "aapt").is_file() and (p / "apksigner").is_file())
    if requested and not requested.isdecimal():
        raise ValueError("Use Android versionCode")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "candidate.apk"
        for kind in ("XAPK", "APK"):
            url = f"https://d.apkpure.com/b/{kind}/{PACKAGE}?version={requested or 'latest'}"
            try:
                fetch(url, bundle)
                files = {}
                ids = set()
                for path in unpack(bundle):
                    code, signer, name = inspect_apk(path, tools)
                    ids.add((code, signer))
                    if name in files:
                        raise ValueError("Duplicate split")
                    files[name] = Asset(f"claude-{code}-{name}.apk", url, data=path)
                if len(ids) != 1 or "base" not in files or (requested and code != requested):
                    raise ValueError("Incomplete or mixed APK set")
            except Exception as exc:
                print("Candidate unavailable:", type(exc).__name__, flush=True)
                continue
            publish(known, f"android-{code}", f"Claude Android {code}", files.values())
            return
        raise RuntimeError("No Android package passed signature and identity checks")
