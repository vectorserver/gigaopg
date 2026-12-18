"""Configure OpenCode to use the local GigaCode proxy.

* Locates the OpenCode config file (``opencode.json``).
* Makes a ``.bak`` backup before touching anything.
* Injects/updates a ``gigacode`` provider that points at the local Python
  proxy (``http://127.0.0.1:<port>/v1``).
* Never removes existing providers or settings.

Usage:
    .venv\\Scripts\\python.exe configure_opencode.py            # patch config
    .venv\\Scripts\\python.exe configure_opencode.py --print    # show target paths only
    .venv\\Scripts\\python.exe configure_opencode.py --set-default
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

PROVIDER_ID = "gigacode"
MODEL_ID = os.getenv("GIGACODE_MODEL_ID", "gigacode")
MODEL_NAME = os.getenv("GIGACODE_MODEL_NAME", "GigaCode")
PROXY_HOST = os.getenv("PROXY_HOST", "127.0.0.1")
PROXY_PORT = os.getenv("PROXY_PORT", "8788")


def candidate_config_paths() -> list[Path]:
    home = Path(os.path.expanduser("~"))
    appdata = os.getenv("APPDATA", str(home / "AppData" / "Roaming"))
    localappdata = os.getenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    xdg = os.getenv("XDG_CONFIG_HOME")
    paths = [
        # SourceCraft / OpenCode fork (Windows)
        Path(appdata) / "sourcecraft" / "opencode" / "opencode.json",
        # Standard OpenCode locations
        home / ".config" / "opencode" / "opencode.json",
        Path(appdata) / "opencode" / "opencode.json",
        Path(localappdata) / "opencode" / "opencode.json",
    ]
    if xdg:
        paths.insert(0, Path(xdg) / "opencode" / "opencode.json")
    env = os.getenv("OPENCODE_CONFIG")
    if env:
        paths.insert(0, Path(env))
    return paths


def find_config() -> Path | None:
    existing = [p for p in candidate_config_paths() if p.exists()]
    if existing:
        return existing[0]
    return None


def build_provider() -> dict:
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "GigaCode (local proxy)",
        "options": {
            "baseURL": f"http://{PROXY_HOST}:{PROXY_PORT}/v1",
            "apiKey": "gigacode-local",
        },
        "models": {
            MODEL_ID: {
                "name": MODEL_NAME,
                "attachment": False,
                "limit": {"context": 262144, "output": 32768},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {"forceReasoning": True},
                "provider": {"npm": "@ai-sdk/openai-compatible"},
            }
        },
    }


def patch_config(config_path: Path, set_default: bool) -> dict:
    raw = config_path.read_text(encoding="utf-8")
    try:
        cfg = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Refusing to modify invalid JSON in {config_path}: {exc}")

    # Back up (never delete existing files).
    backup = config_path.with_suffix(config_path.suffix + ".bak")
    if not backup.exists():
        shutil.copy2(config_path, backup)
        print(f"Backup written: {backup}")
    else:
        print(f"Backup already exists (kept): {backup}")

    providers = cfg.setdefault("provider", {})
    existing = providers.get(PROVIDER_ID)
    providers[PROVIDER_ID] = build_provider()
    print(f"{'Updated' if existing else 'Added'} provider '{PROVIDER_ID}' -> "
          f"http://{PROXY_HOST}:{PROXY_PORT}/v1")

    if set_default:
        cfg["model"] = f"{PROVIDER_ID}/{MODEL_ID}"
        print(f"Set default model to {PROVIDER_ID}/{MODEL_ID}")

    config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--print", dest="do_print", action="store_true",
                        help="Only show candidate/target paths.")
    parser.add_argument("--set-default", action="store_true",
                        help="Also set gigacode as the default model.")
    parser.add_argument("--path", help="Explicit config path to patch.")
    args = parser.parse_args()

    if args.do_print:
        print("Candidate OpenCode config paths:")
        for p in candidate_config_paths():
            print(f"  {'[exists]' if p.exists() else '[missing]'} {p}")
        return 0

    target = Path(args.path) if args.path else find_config()
    if target is None:
        # Create the standard location if nothing exists yet.
        target = candidate_config_paths()[-1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{\n  "$schema": "https://opencode.ai/config.json"\n}\n', encoding="utf-8")
        print(f"Created new config: {target}")

    print(f"Patching: {target}")
    patch_config(target, set_default=args.set_default)
    print("\nDone. Start the proxy and run:  opencode --model gigacode/%s" % MODEL_ID)
    return 0


if __name__ == "__main__":
    sys.exit(main())
