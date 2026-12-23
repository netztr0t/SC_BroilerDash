"""Update from GitHub, for the button in the PC view.

A git checkout is fast-forwarded: local changes are never overwritten, git refuses instead. The installed app has no
source files to pull, so it only learns whether a newer release exists.

After an update of the bridge itself the process ends with RESTART; supervise(), a small parent process in the same
console, then starts it again with the new code.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "netztr0t/SC_BroilerDash"
PAGE = f"https://github.com/{REPO}"
RESTART = 42
CHILD = "SC_BRIDGE_CHILD"
PROTO = ("proto/sc/game/telemetry/v1/api.proto", "proto/sc/game/telemetry/v1/types.proto")
_lock = threading.Lock()


def _git(*args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    # never ask for a login (nobody sees the prompt), and answer in English whatever the system language is
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C"}
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=HERE, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _pull() -> dict:
    if not (HERE / ".git").exists():
        return {"state": "nogit", "url": PAGE}
    try:
        if _git("rev-parse", "--abbrev-ref", "@{u}").returncode:
            return {"state": "noupstream", "url": PAGE}
        got = _git("fetch", "--quiet", timeout=90)
        if got.returncode:
            return {"state": "error", "message": got.stderr.strip()[-300:], "url": PAGE}
        old, new = (_git("rev-parse", ref).stdout.strip() for ref in ("HEAD", "@{u}"))
        if not _git("merge-base", "--is-ancestor", new, old).returncode:
            return {"state": "current", "rev": old[:7]}  # the same, or only own commits on top
        if _git("merge-base", "--is-ancestor", old, new).returncode:
            return {"state": "diverged"}
        done = _git("-c", "merge.autostash=false", "merge", "--ff-only", "--quiet", new, timeout=60)
        if done.returncode:
            files = re.findall(r"^\t(.+)$", done.stderr, re.M)
            return {"state": "blocked", "files": files} if files else {"state": "error", "message": done.stderr.strip()[-300:]}
        titles = _git("log", "--format=%s", f"{old}..{new}").stdout.splitlines()
        files = _git("diff", "--name-only", old, new).stdout.splitlines()
    except FileNotFoundError:
        return {"state": "nogit", "url": PAGE}
    except subprocess.TimeoutExpired:
        return {"state": "error", "message": "Zeitüberschreitung", "url": PAGE}
    restart = any(re.match(r"[^/]+\.py$|requirements\.txt$|proto/|web/signatures\.json$", f) for f in files)
    print(f"[bridge] Update: {old[:7]} -> {new[:7]}, {len(titles)} Änderungen")
    return {"state": "updated", "rev": new[:7], "count": len(titles), "titles": titles[:12], "restart": restart,
            "supervised": CHILD in os.environ}


def _release(bundle: Path) -> dict:
    try:
        have = (bundle / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        have = ""
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest", headers={"User-Agent": "sc-telemetrie"})
        with urllib.request.urlopen(req, timeout=15) as r:
            latest = str(json.load(r).get("tag_name", "")).lstrip("v")
    except (OSError, ValueError) as err:
        return {"state": "error", "message": str(err), "url": f"{PAGE}/releases/latest"}
    num = lambda v: tuple(int(n) for n in re.findall(r"\d+", v))
    if have and num(latest) <= num(have):
        return {"state": "current", "rev": have}
    return {"state": "release", "have": have, "latest": latest, "url": f"{PAGE}/releases/latest"}


def update(frozen: bool, bundle: Path) -> dict:
    if not _lock.acquire(blocking=False):
        return {"state": "busy"}
    try:
        return _release(bundle) if frozen else _pull()
    finally:
        _lock.release()


def _read(names) -> list:
    return [(HERE / n).read_bytes() if (HERE / n).exists() else b"" for n in names]


def supervise() -> int:
    """Runs the bridge as a child and starts it again after an update."""
    args = sys.argv[1:]
    env = {**os.environ, CHILD: "1"}
    while True:
        needs, proto = _read(["requirements.txt"]), _read(PROTO)
        child = subprocess.Popen([sys.executable, str(HERE / "bridge.py"), *args], env=env)
        while True:
            try:
                code = child.wait()
                break
            except KeyboardInterrupt:  # Ctrl+C reaches the child as well: wait until it is done
                continue
        if code != RESTART:
            return code
        print("[bridge] Neustart nach dem Update ...", flush=True)
        if _read(["requirements.txt"]) != needs:
            subprocess.call([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], cwd=HERE)
        if _read(PROTO) != proto:
            subprocess.call([sys.executable, "-m", "grpc_tools.protoc", "-Iproto", "--python_out=generated",
                             "--grpc_python_out=generated", *PROTO], cwd=HERE)
        if "--no-open" not in args:
            args = [a for a in args if a != "--open"] + ["--no-open"]  # the page is open already and reloads itself
