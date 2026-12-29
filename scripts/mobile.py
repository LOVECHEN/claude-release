"""第三方传输只作候选来源；仅保留通过官方证书校验的独立 APK。"""
import os
import re
import tempfile
import traceback
from pathlib import Path

from archive import Asset, check, fetch, publish, report, run

PACKAGE = "com.anthropic.claude"
# https://claude.ai/.well-known/assetlinks.json
SIGNERS = {
    "305a1e8a432e5ec0c612b2465359c3b88e3c95d6253599ac6088562b818b64a0",
    "ed0b07c55cc0a9a0085e2c7779e6abf85a4c5f1e6b236c940a77fe7b2b1c20cb",
}


def verifier(tmp):
    jar = tmp / "apksig.jar"
    asset = Asset(jar.name, "https://dl.google.com/dl/android/maven2/com/android/tools/build/apksig/9.5.3/apksig-9.5.3.jar",
                  "7ae2e5980c77d853e3513074ee7c822bbdcdcde1668889d17faa7fe8bc8aa821")
    fetch(asset.url, jar)
    check(asset, jar)
    run("javac", "-cp", jar, "-d", tmp, Path(__file__).with_name("Verify.java"))
    return f"{tmp}:{jar}"


def inspect_apk(path, tools, classpath):
    certs = frozenset(run("java", "-cp", classpath, "Verify", path).decode().splitlines())
    if not certs or not certs <= SIGNERS:
        raise ValueError(f"Unknown Android signers: {sorted(certs)}")
    info = run(tools / "aapt", "dump", "badging", path).decode().splitlines()[0]
    pkg = re.search(r"package: name='([^']+)' versionCode='(\d+)'", info)
    if not pkg or pkg[1] != PACKAGE:
        raise ValueError("Wrong Android package")
    split = re.search(r" split='([\w.-]+)'", info)
    return pkg[2], certs, split[1] if split else "base"


INDEX = f"https://androidpot.net/apps/{PACKAGE}"


def available():
    html = fetch(INDEX + "/versions").decode()
    codes = re.findall(r'href="/apps/com\.anthropic\.claude/download/(\d+)"', html)
    if not codes:
        raise ValueError("Missing Android version index")
    return sorted(set(codes), key=int, reverse=True)


def links(html, code):
    urls = re.findall(r'href="(https://dl\.androidpot\.net/apk/com\.anthropic\.claude/'
                      + re.escape(code) + r'/[a-fA-F0-9]+/files/[\w.-]+\.apk)"', html)
    if not 1 <= len(set(urls)) <= 150:
        raise ValueError("Unexpected Android files")
    return sorted(set(urls))


def android(known, requested, batch):
    tools = max(p for p in (Path(os.environ["ANDROID_HOME"]) / "build-tools").iterdir()
                if (p / "aapt").is_file())
    if requested and not re.fullmatch(r"\d+", requested):
        raise ValueError("Use Android versionCode")
    if requested:
        codes = todo = [requested]
    else:
        codes = available()
        pending = [code for code in codes if known.get("android-" + code, {}).get("draft", True)]
        todo = pending[:1] if codes[0] in pending else []
        rest = pending[len(todo):]
        if rest:
            offset = int(os.environ.get("GITHUB_RUN_NUMBER", "0")) % len(rest)
            todo.extend((rest[offset:] + rest[:offset])[:batch])
    print("Android:", todo, flush=True)
    if not todo:
        report("android", codes, known)
        return
    with tempfile.TemporaryDirectory() as work:
        classpath = verifier(Path(work))
        failed = []
        for code in todo:
            try:
                sync_version(known, tools, classpath, code)
            except Exception:
                traceback.print_exc()
                failed.append(code)
        report("android", codes, known, failed)


def sync_version(known, tools, classpath, code):
    urls = links(fetch(f"{INDEX}/download/{code}").decode(), code)
    with tempfile.TemporaryDirectory() as tmp:
        files = {}
        signers = set()
        for n, url in enumerate(urls):
            path = Path(tmp) / f"{n}.apk"
            fetch(url, path)
            actual, signer, name = inspect_apk(path, tools, classpath)
            if name in files or actual != code:
                raise ValueError("Duplicate split or wrong Android version")
            signers.add(signer)
            files[name] = Asset(f"claude-{code}-{name}.apk", url, data=path)
        if len(signers) != 1 or "base" not in files:
            raise ValueError("Incomplete or mixed APK set")
        publish(known, f"android-{code}", f"Claude Android {code}", files.values())
