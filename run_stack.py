"""Portable GigaCode <-> OpenCode launcher.

Does everything the batch files used to do, but robustly (no fragile JSON
escaping) and portably (works from any folder):

  1. loads .env if present;
  2. starts the local GigaCode OpenAI-compatible proxy;
  3. waits until it is healthy;
  4. starts a PRIVATE OpenCode server on its own port, injecting the whole
     `gigacode` provider via OPENCODE_CONFIG_CONTENT (no need to guess or
     edit the user's config file);
  5. launches OpenCode connected to that server with the GigaCode model.

Because the provider is injected through OPENCODE_CONFIG_CONTENT, this works on
any PC regardless of where OpenCode keeps its config.

Usage:
    python run_stack.py                 # interactive TUI
    python run_stack.py run "prompt"    # headless one-shot
    python run_stack.py --no-proxy      # reuse an already running proxy
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

APP_DIR = Path(__file__).resolve().parent
VENV_PY = APP_DIR / ".venv" / "Scripts" / "python.exe"
if not VENV_PY.exists():
    VENV_PY = Path(sys.executable)


def env(name: str, default: str) -> str:
    return os.getenv(name, default)


PROXY_HOST = env("PROXY_HOST", "127.0.0.1")
PROXY_PORT = int(env("PROXY_PORT", "8788"))
OC_PORT = int(env("OC_PORT", "61999"))
OC_PASSWORD = env("OC_PASSWORD", "gigacode-local-secret")
MODEL = env("GIGACODE_MODEL_ID", "gigacode")
MODEL_NAME = env("GIGACODE_MODEL_NAME", "GigaCode")
FULL_MODEL = f"{MODEL}/{MODEL}"  # providerID/modelID


def log(msg: str) -> None:
    print(msg, flush=True)


def find_opencode() -> str | None:
    """Locate the OpenCode executable across common install locations."""
    candidates = [
        Path(os.getenv("APPDATA", "")) / "sourcecraft" / "bin" / "opencode.exe",
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "opencode" / "opencode.exe",
        Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "sourcecraft" / "bin" / "opencode.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which("opencode") or shutil.which("opencode.exe")
    return found


def port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex((host, port)) == 0


def wait_port(host: str, port: int, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(host, port):
            return True
        time.sleep(1)
    return False


def wait_health(timeout: float) -> bool:
    url = f"http://{PROXY_HOST}:{PROXY_PORT}/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def provider_config() -> dict:
    """The full OpenCode config injected into the private server.

    Injecting the whole provider (not just the model) means OpenCode can resolve
    `gigacode/gigacode` even on machines where we don't know the config path.
    """
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": FULL_MODEL,
        "provider": {
            MODEL: {
                "npm": "@ai-sdk/openai-compatible",
                "name": "GigaCode (local proxy)",
                "options": {
                    "baseURL": f"http://{PROXY_HOST}:{PROXY_PORT}/v1",
                    "apiKey": "gigacode-local",
                },
                "models": {
                    MODEL: {
                        "name": MODEL_NAME,
                        "attachment": False,
                        "limit": {"context": 262144, "output": 32768},
                        "modalities": {"input": ["text"], "output": ["text"]},
                    }
                },
            }
        },
    }


def start_proxy() -> subprocess.Popen | None:
    if port_open(PROXY_HOST, PROXY_PORT):
        log(f"      Proxy already running on {PROXY_PORT} - reusing it.")
        return None
    log(f"[1/4] Starting GigaCode proxy on http://{PROXY_HOST}:{PROXY_PORT} ...")
    out = open(APP_DIR / "proxy.out.log", "w", encoding="utf-8")
    err = open(APP_DIR / "proxy.err.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(VENV_PY), str(APP_DIR / "proxy.py")],
        stdout=out,
        stderr=err,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc


def start_oc_server(opencode_bin: str) -> subprocess.Popen | None:
    if port_open(PROXY_HOST, OC_PORT):
        log(f"      OpenCode server already running on {OC_PORT} - reusing it.")
        return None
    log(f"[3/4] Starting private OpenCode server on port {OC_PORT} ...")
    child_env = dict(os.environ)
    child_env["OPENCODE_PASSWORD"] = OC_PASSWORD
    child_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(provider_config(), ensure_ascii=False)
    out = open(APP_DIR / "oc_srv.out.log", "w", encoding="utf-8")
    err = open(APP_DIR / "oc_srv.err.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        [opencode_bin, "serve", "--port", str(OC_PORT)],
        env=child_env,
        stdout=out,
        stderr=err,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-proxy", action="store_true", help="Do not start the proxy.")
    parser.add_argument("--no-config", action="store_true",
                        help="Do not touch the OpenCode config file (injection is enough).")
    parser.add_argument("args", nargs=argparse.REMAINDER,
                        help="Arguments passed through to OpenCode (e.g. run \"hi\").")
    opts = parser.parse_args()

    opencode_bin = find_opencode()
    if not opencode_bin:
        log("[ERROR] OpenCode not found.")
        log("        Install SourceCraft / OpenCode, then run: src code")
        log(f"        Expected: {os.getenv('APPDATA')}\\sourcecraft\\bin\\opencode.exe")
        return 1

    # 1) Proxy
    proxy_proc = None
    if not opts.no_proxy:
        proxy_proc = start_proxy()
    log("[2/4] Waiting for the proxy to become healthy ...")
    if not wait_health(timeout=60):
        log("[ERROR] Proxy is not healthy.")
        log("        First run? Sign in:  gigacode_login.bat")
        log(f"        See {APP_DIR / 'proxy.err.log'} for details.")
        return 1
    log("      Proxy is healthy.")

    # 2) Best-effort config patch (kept for users who want it in their file).
    if not opts.no_config:
        log("[2b] Registering the 'gigacode' provider in the OpenCode config (best effort) ...")
        subprocess.run([str(VENV_PY), str(APP_DIR / "configure_opencode.py")],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        log("[2b] Skipping config file patch (provider is injected).")

    # 3) Private OpenCode server (with the provider injected)
    start_oc_server(opencode_bin)
    if not wait_port(PROXY_HOST, OC_PORT, timeout=60):
        log(f"[ERROR] OpenCode server did not start on port {OC_PORT}.")
        log(f"        See {APP_DIR / 'oc_srv.err.log'} for details.")
        return 1
    log("      OpenCode server is listening.")

    # 4) Launch OpenCode
    log(f"[4/4] Launching OpenCode with model {FULL_MODEL} ...")
    child_env = dict(os.environ)
    child_env["OPENCODE_PASSWORD"] = OC_PASSWORD

    passthrough = list(opts.args)
    if passthrough and passthrough[0] == "--":
        passthrough = passthrough[1:]

    subcommands = {"run", "serve", "mini", "acp", "api", "debug", "auth", "mcp",
                   "plugin", "models", "stats", "session", "web", "reload", "pair",
                   "upgrade", "update", "uninstall"}
    if passthrough and passthrough[0] in subcommands:
        cmd = [opencode_bin, passthrough[0],
               "--server", f"http://{PROXY_HOST}:{OC_PORT}",
               "-m", FULL_MODEL, *passthrough[1:]]
    else:
        # Interactive TUI: seed a dedicated session bound to GigaCode, then open it
        # so the TUI never restores another provider's session for this folder.
        session = "ses_gigacode_ui"
        subprocess.run(
            [opencode_bin, "run", "--server", f"http://{PROXY_HOST}:{OC_PORT}",
             "-s", session, "-m", FULL_MODEL, "ok"],
            env=child_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cmd = [opencode_bin, "--server", f"http://{PROXY_HOST}:{OC_PORT}",
               "-s", session, "-m", FULL_MODEL, *passthrough]

    try:
        rc = subprocess.call(cmd, env=child_env)
    except KeyboardInterrupt:
        rc = 130

    log("")
    log("OpenCode exited. Stop background servers with:  stop.bat")
    return rc


if __name__ == "__main__":
    sys.exit(main())
