import os
import sys
import traceback

from archive import fetch, newest, publish, releases, version
from sources import (NATIVE, binaries, current_desktop, desktop_files, historical_desktop,
                     linux_index, npm_files, npm_index, winget_index)

LABELS = {"code": "Claude Code · Native + npm", "linux": "Claude Code · DEB / RPM / Alpine",
          "desktop": "Claude Desktop", "offline": "Claude Desktop · Offline",
          "apt": "Claude Desktop · Linux APT"}


def select(prefix, current, history, known, batch, requested):
    if requested:
        return [version(requested)]
    def missing(v):
        return known.get(f"{prefix}-{v}", {}).get("draft", True)
    heads = [v for v in newest(current) if missing(v)]
    pending = [v for v in newest(set(history) - set(current)) if missing(v)]
    # 失败的草稿不阻塞其余版本，每轮留一个重试位。
    retries = [v for v in pending if f"{prefix}-{v}" in known]
    fresh = [v for v in pending if f"{prefix}-{v}" not in known]
    return heads + (fresh[:max(1, batch-1)] + retries + fresh[max(1, batch-1):])[:batch]


def mirror(scope, batch, requested):
    known = releases()
    if scope == "android":
        from mobile import android
        android(known, requested, batch)
        return

    if scope == "code":
        npm = npm_index()
        native = {version(fetch(f"{NATIVE}/{c}").decode().strip()) for c in ("stable", "latest")}
        current = native | set(npm["dist-tags"].values())
        history = npm["versions"]

        def files(v):
            if v in history:
                yield from npm_files(v, history[v])
            yield from binaries(v, v in native or v not in history)

    elif scope in ("linux", "apt"):
        index = linux_index(scope == "apt")
        current = newest(index)[:1]
        history = index

        def files(v):
            return index[v].values()

    else:
        offline = scope == "offline"
        current = current_desktop(offline)
        history = winget_index() if batch and not offline else set()

        def files(v):
            if v in current:
                return desktop_files(v, current[v], offline)
            items = historical_desktop(v, offline)
            if not offline:
                items.extend(historical_desktop(v, True))
            return items

    todo = select(scope, current, history, known, batch, requested)
    print(scope, "discovered:", len(set(history) | set(current)), "selected:", todo, flush=True)
    failed = []
    for v in todo:
        try:
            latest = scope == "desktop" and v == newest(current)[0]
            publish(known, f"{scope}-{v}", f"{LABELS[scope]} {v}", files(v), latest)
        except Exception:
            traceback.print_exc()
            failed.append(v)
    if failed:
        raise RuntimeError(f"Failed {scope}: {failed}")


if __name__ == "__main__":
    limit = int(os.environ.get("BACKFILL") or 0)
    if not 0 <= limit <= 20:
        raise ValueError("Backfill must be 0-20")
    mirror(sys.argv[1], limit, os.environ.get("VERSION", ""))
