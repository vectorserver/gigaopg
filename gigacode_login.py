"""First-time interactive GigaCode sign-in.

Runs the device-code flow: prints/opens the GitVerse sign-in URL and polls
until the device is authorised. Safe to run again at any time.

Usage:
    .venv\\Scripts\\python.exe gigacode_login.py
"""

from __future__ import annotations

import logging
import sys

from gigacode_client import GigaCodeAuthRequired, GigaCodeClient, discover_device_code

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")


def main() -> int:
    device_code, source = discover_device_code()
    print("GigaCode device id:", device_code)
    print("device id source :", source or "env/in-memory")
    print()

    client = GigaCodeClient()
    try:
        token = client.login_interactive(open_browser=True)
    except GigaCodeAuthRequired as exc:
        print("\nНе удалось авторизоваться.")
        if exc.signin_url:
            print("Откройте ссылку вручную:", exc.signin_url)
        return 1
    except Exception as exc:
        print("Ошибка авторизации:", exc)
        return 1

    print("\nГотово: устройство авторизовано (token len = %d)." % len(token))
    print("Токен будет обновляться автоматически. Можно запускать start.bat.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
