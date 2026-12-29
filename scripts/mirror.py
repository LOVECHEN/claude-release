import os
import sys
import time
import traceback

from archive import fetch, newest, publish, releases, report, version
from sources import (NATIVE, binaries, cask_index, current_desktop, desktop_files, historical_desktop,
                     linux_index, mac_feed, native_tags, npm_files, npm_index, winget_index)

# 每轮按实际附件数限制写入，给同仓库的其它任务和重试预留余量。
BUDGET = {"code": 100, "desktop": 50, "apt": 25, "linux": 35, "offline": 20}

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
    # 新旧两端同时向中间推进，草稿轮转，避免上游撤包堵住整个队列。
    retries = [v for v in pending if f"{prefix}-{v}" in known]
    fresh = [v for v in pending if f"{prefix}-{v}" not in known]
    queue = []
    for i in range(len(fresh)):
        queue.append(fresh[i // 2 if i % 2 == 0 else -(i // 2 + 1)])
    if retries:
        start = int(os.environ.get("GITHUB_RUN_NUMBER", "0")) % len(retries)
        retries = retries[start:] + retries[:start]
        queue[1:1] = retries[:1]
        queue.extend(retries[1:])
    return heads + queue[:batch]


def mirror(scope, batch, requested, automatic=False):
    known = releases()
    if scope == "android":
        from mobile import android
        android(known, requested, 2 if automatic else batch)
        return

    unavailable = set()
    if scope == "code":
        npm = npm_index()
        native = {version(fetch(f"{NATIVE}/{c}").decode().strip()) for c in ("stable", "latest")}
        current = native | set(npm["dist-tags"].values())
        history = set(npm["versions"])
        if batch:
            for v in native_tags() - history - current:
                if any(fetch(f"{NATIVE}/{v}/manifest{s}.json", optional=True) for s in ("", ".zst")):
                    history.add(v)
                else:
                    unavailable.add(v)

        def files(v):
            if v in npm["versions"]:
                yield from npm_files(v, npm["versions"][v])
            found = False
            for asset in binaries(v, v in native):
                found = True
                yield asset
            if not found and v not in npm["versions"]:
                raise ValueError(f"Missing native release: {v}")

    elif scope in ("linux", "apt"):
        index = linux_index(scope == "apt")
        current = newest(index)[:1]
        history = index

        def files(v):
            return index[v].values()

    else:
        offline = scope == "offline"
        current = current_desktop(offline)
        win, brew, feed = set(), {}, {}
        if (batch and not offline) or (requested and requested not in current):
            win, brew, feed = winget_index(), cask_index(), mac_feed()
        history = win | set(brew) | set(feed)

        def files(v):
            if v in current:
                return desktop_files(v, current[v], offline)
            return historical_desktop(v, offline, win, brew, feed)

    todo = select(scope, current, history, known, batch, requested)
    print(scope, "discovered:", len(set(history) | set(current)), "selected:", todo, flush=True)
    failed = []
    spent = 0
    deadline = time.monotonic() + 45 * 60
    for v in todo:
        if automatic and v not in current and (spent >= BUDGET[scope] or time.monotonic() >= deadline):
            break
        try:
            latest = scope == "desktop" and v == newest(current)[0]
            spent += publish(known, f"{scope}-{v}", f"{LABELS[scope]} {v}", files(v), latest) or 0
        except Exception:
            traceback.print_exc()
            failed.append(v)
            spent += 20
    report(scope, set(history) | set(current) | set(todo), known, failed, sorted(unavailable))


if __name__ == "__main__":
    auto = os.environ.get("BACKFILL") == "auto"
    limit = 20 if auto else int(os.environ.get("BACKFILL") or 0)
    if not 0 <= limit <= 20:
        raise ValueError("Backfill must be 0-20")
    mirror(sys.argv[1], limit, os.environ.get("VERSION", ""), auto)
