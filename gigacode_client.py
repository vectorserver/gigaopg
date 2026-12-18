"""GigaCode backend client.

Implements the reverse-engineered GigaCode protocol (see README.md):

  1. device_id discovery  ->  ~/.gigacode/device_id (64 hex chars)
  2. token minting        ->  POST {base}/api/v2/auth/plugin
  3. config fetch         ->  GET  {base}/api/v2/config            (Bearer)
  4. chat completions     ->  POST {base}/api/v2/chat/completions  (Bearer, OpenAI-compatible)

The minted token is short-lived (~600 s) and is refreshed automatically.
No secrets are hardcoded: the device_code is read from the GigaCode
installation, the login is read from the OS, everything else is configurable
via environment variables / .env.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

import httpx

logger = logging.getLogger("gigacode")

HEX64 = re.compile(r"^[0-9a-f]{64}$")
# Refresh a little before the backend token actually expires.
TOKEN_SAFETY_MARGIN_S = 90.0
# Retry transient backend errors (rate limit / gateway hiccups).
MAX_RETRIES = int(os.getenv("GIGACODE_MAX_RETRIES", "4"))
RETRY_BACKOFF_S = float(os.getenv("GIGACODE_RETRY_BACKOFF_S", "2.0"))
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class GigaCodeAuthRequired(RuntimeError):
    """Raised when the device needs an interactive GitVerse sign-in."""

    def __init__(self, signin_url: str | None):
        self.signin_url = signin_url
        super().__init__(
            "GigaCode authorization required. Open this URL in a browser and "
            f"sign in: {signin_url}" if signin_url else "GigaCode authorization required."
        )


@dataclass
class GigaCodeConfig:
    """Subset of the backend config we care about."""

    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def chat_url(self) -> str | None:
        chat = self.raw.get("chat") or {}
        return chat.get("url")

    @property
    def chat_models(self) -> list[dict[str, Any]]:
        chat = self.raw.get("chat") or {}
        return list(chat.get("models") or [])


def _home() -> Path:
    return Path(os.path.expanduser("~"))


def _candidate_device_files() -> list[Path]:
    home = _home()
    names = [
        home / ".gigacode" / "device_id",
        home / ".gigacode-desktop" / "device_id",
    ]
    # Allow explicit override.
    override = os.getenv("GIGACODE_DEVICE_ID_FILE")
    if override:
        names.insert(0, Path(override))
    return names


def discover_device_code() -> tuple[str, Path | None]:
    """Return (device_code, source_path).

    Reads the 64-hex device id used by GigaCode. If none exists, a new one is
    generated and persisted into ``~/.gigacode/device_id`` so that a later
    interactive sign-in binds to it.
    """
    env = os.getenv("GIGACODE_DEVICE_CODE", "").strip()
    if env:
        if not HEX64.match(env):
            raise ValueError("GIGACODE_DEVICE_CODE must be 64 lowercase hex chars")
        return env, None

    for path in _candidate_device_files():
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if HEX64.match(value):
            return value, path

    # Generate and persist a fresh device id.
    target = _home() / ".gigacode" / "device_id"
    value = secrets.token_hex(32)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
        logger.info("Generated new GigaCode device_id at %s", target)
    except OSError as exc:  # pragma: no cover - best effort
        logger.warning("Could not persist device_id (%s); using in-memory id", exc)
    return value, target


def _resolve_login() -> str:
    env = os.getenv("GIGACODE_LOGIN", "").strip()
    if env:
        return env
    for key in ("USERNAME", "USER", "LOGNAME", "LNAME"):
        val = os.getenv(key, "").strip()
        if val:
            return val
    try:
        import getpass

        return getpass.getuser().strip() or "unknown-user"
    except Exception:  # pragma: no cover
        return "unknown-user"


class GigaCodeClient:
    """Thread-safe GigaCode backend client with automatic token refresh."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float = 120.0,
        verify: bool | str = True,
    ) -> None:
        self.base_url = (base_url or os.getenv("GIGACODE_BASE_URL", "https://gigacode.ru")).rstrip("/")
        self.config_path = os.getenv("GIGACODE_CONFIG_PATH", "/api/v2/config")
        self.auth_path = os.getenv("GIGACODE_AUTH_PATH", "/api/v2/auth/plugin")
        self.chat_path = os.getenv("GIGACODE_CHAT_PATH", "/api/v2/chat/completions")

        self.plugin_name = os.getenv("GIGACODE_PLUGIN_NAME", "gigacode-desktop")
        self.plugin_version = os.getenv("GIGACODE_PLUGIN_VERSION", "26.11.164")
        self.env_name = os.getenv("GIGACODE_ENV_NAME", "win")
        self.env_version = os.getenv("GIGACODE_ENV_VERSION", "v22.21.1")
        self.locale = os.getenv("GIGACODE_LOCALE", "ru")

        self._timeout = timeout
        self._verify = verify
        self._lock = threading.RLock()
        self._token: str | None = None
        self._token_expires_at: float = 0.0
        self._config: GigaCodeConfig | None = None
        self._device_code, self._device_source = discover_device_code()

    # -- low level helpers -------------------------------------------------

    @property
    def device_code(self) -> str:
        return self._device_code

    @property
    def device_source(self) -> Path | None:
        return self._device_source

    def _auth_body(self) -> dict[str, str]:
        return {
            "device_code": self._device_code,
            "env_name": self.env_name,
            "env_version": self.env_version,
            "plugin_name": self.plugin_name,
            "plugin_version": self.plugin_version,
            "login": _resolve_login(),
            "locale": self.locale,
        }

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return f"{self.base_url}{path}"

    # -- token -------------------------------------------------------------

    def _token_valid(self) -> bool:
        return bool(self._token) and time.time() < (self._token_expires_at - TOKEN_SAFETY_MARGIN_S)

    def _mint_token(self) -> str:
        """Mint a fresh short-lived token via the device auth endpoint."""
        body = self._auth_body()
        logger.debug("Minting GigaCode token via %s", self.auth_path)
        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            resp = client.post(
                self._url(self.auth_path),
                json=body,
                headers={"Accept": "*/*", "Content-Type": "application/json"},
            )
        if resp.status_code == 401:
            signin = resp.headers.get("x-signin-gitverse") or resp.headers.get("x-authorization-url")
            raise GigaCodeAuthRequired(signin)
        if resp.status_code != 200:
            raise RuntimeError(f"GigaCode auth failed: HTTP {resp.status_code}: {resp.text[:300]}")

        self._store_token(resp.json())
        return self._token  # type: ignore[return-value]

    def get_token(self, force: bool = False) -> str:
        with self._lock:
            if force or not self._token_valid():
                self._mint_token()
            return self._token  # type: ignore[return-value]

    def login_interactive(
        self,
        *,
        open_browser: bool = True,
        poll_interval: float = 10.0,
        timeout: float = 300.0,
        on_prompt=None,
    ) -> str:
        """Interactive first-time sign-in.

        GigaCode authorises a *device* by polling ``auth/plugin``. On the first
        call it answers 401 and returns a ``x-signin-gitverse`` URL that the user
        opens in a browser to confirm the device. This method prints/opens that
        URL and polls until a token is issued.

        Returns the access token. Raises ``GigaCodeAuthRequired`` if it times out
        without the user confirming.
        """
        import webbrowser

        body = self._auth_body()
        url = self._url(self.auth_path)
        signin_url: str | None = None

        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            # First probe: either a token (already authorised) or a sign-in URL.
            resp = client.post(url, json=body, headers={"Accept": "*/*", "Content-Type": "application/json"})
            if resp.status_code == 200:
                self._store_token(resp.json())
                return self._token  # type: ignore[return-value]
            if resp.status_code == 401:
                signin_url = resp.headers.get("x-signin-gitverse") or resp.headers.get("x-authorization-url")
            else:
                raise RuntimeError(f"GigaCode auth failed: HTTP {resp.status_code}: {resp.text[:300]}")

            if not signin_url:
                raise GigaCodeAuthRequired(None)

            logger.info("Interactive sign-in required: %s", signin_url)
            if on_prompt:
                on_prompt(signin_url)
            else:
                print("\n" + "=" * 72)
                print("GigaCode: требуется вход в браузере.")
                print("Откройте эту ссылку и подтвердите устройство:")
                print(signin_url)
                print("=" * 72 + "\n")
            if open_browser:
                try:
                    webbrowser.open(signin_url)
                except Exception:  # pragma: no cover
                    pass

            deadline = time.time() + timeout
            while time.time() < deadline:
                time.sleep(poll_interval)
                resp = client.post(url, json=body, headers={"Accept": "*/*", "Content-Type": "application/json"})
                if resp.status_code == 200:
                    self._store_token(resp.json())
                    return self._token  # type: ignore[return-value]
                if resp.status_code == 401:
                    # still pending -> keep polling
                    continue
                raise RuntimeError(f"GigaCode auth failed: HTTP {resp.status_code}: {resp.text[:300]}")

        raise GigaCodeAuthRequired(signin_url)

    def _store_token(self, data: dict[str, Any]) -> None:
        token = data.get("access_token")
        expires_in = data.get("expires_in")
        if not isinstance(token, str) or not token:
            raise RuntimeError("GigaCode auth response missing access_token")
        if not isinstance(expires_in, (int, float)) or expires_in <= 0:
            expires_in = 600
        with self._lock:
            self._token = token
            self._token_expires_at = time.time() + float(expires_in)
        logger.info("GigaCode token acquired (expires_in=%ss)", expires_in)

    # -- config ------------------------------------------------------------

    def get_config(self, force: bool = False) -> GigaCodeConfig:
        with self._lock:
            if self._config is not None and not force:
                return self._config
        token = self.get_token(force=force)
        with httpx.Client(timeout=30.0, verify=self._verify) as client:
            resp = client.get(
                self._url(self.config_path),
                headers={"Accept": "*/*", "Authorization": f"Bearer {token}"},
            )
        if resp.status_code == 401:
            # Token may have rotated; retry once with a fresh one.
            token = self.get_token(force=True)
            with httpx.Client(timeout=30.0, verify=self._verify) as client:
                resp = client.get(
                    self._url(self.config_path),
                    headers={"Accept": "*/*", "Authorization": f"Bearer {token}"},
                )
        if resp.status_code != 200:
            raise RuntimeError(f"GigaCode config failed: HTTP {resp.status_code}: {resp.text[:300]}")
        cfg = GigaCodeConfig(raw=resp.json())
        with self._lock:
            self._config = cfg
        return cfg

    def chat_url(self) -> str:
        """Resolve the chat completions URL (from config, else default path)."""
        try:
            cfg = self.get_config()
            if cfg.chat_url:
                return cfg.chat_url
        except Exception as exc:  # pragma: no cover - config is best effort
            logger.warning("Could not read chat url from config (%s); using default", exc)
        return self._url(self.chat_path)

    def list_models(self) -> list[dict[str, Any]]:
        """Return an OpenAI-style model list derived from the backend config."""
        models: list[dict[str, Any]] = []
        try:
            cfg = self.get_config()
        except Exception:
            cfg = GigaCodeConfig()
        for m in cfg.chat_models:
            mid = m.get("model")
            if not mid:
                continue
            models.append(
                {
                    "id": mid,
                    "object": "model",
                    "created": 0,
                    "owned_by": "gigacode",
                    "name": m.get("description") or mid,
                }
            )
        if not models:
            models.append(
                {
                    "id": os.getenv("GIGACODE_MODEL_NAME", "GigaCode"),
                    "object": "model",
                    "created": 0,
                    "owned_by": "gigacode",
                    "name": "GigaCode",
                }
            )
        return models

    # -- chat --------------------------------------------------------------

    def _chat_headers(self, session_id: str) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.get_token()}",
            "x-session-id": session_id,
        }

    def _prepare_body(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = dict(payload)
        # The backend rejects/ignores some fields; keep the request OpenAI-shaped
        # but guarantee a model is present.
        body.setdefault("model", os.getenv("GIGACODE_MODEL_NAME", "GigaCode"))
        return body

    def chat_completion(
        self, payload: dict[str, Any], session_id: str = "gigacode-opencode"
    ) -> dict[str, Any]:
        """Non-streaming chat completion. Returns the raw OpenAI response dict."""
        body = self._prepare_body({**payload, "stream": False})
        url = self.chat_url()
        last_error: str = ""
        for attempt in range(MAX_RETRIES):
            with httpx.Client(timeout=self._timeout, verify=self._verify) as client:
                resp = client.post(url, json=body, headers=self._chat_headers(session_id))
            if resp.status_code == 401:
                # token rotated -> refresh and retry immediately
                self.get_token(force=True)
                continue
            if resp.status_code == 200:
                return resp.json()
            last_error = f"HTTP {resp.status_code}: {resp.text[:500]}"
            if resp.status_code not in RETRYABLE_STATUS:
                break
            logger.warning(
                "GigaCode chat %s (attempt %s/%s); retrying in %.1fs",
                resp.status_code, attempt + 1, MAX_RETRIES, RETRY_BACKOFF_S * (attempt + 1),
            )
            time.sleep(RETRY_BACKOFF_S * (attempt + 1))
        raise RuntimeError(f"GigaCode chat failed: {last_error}")

    def chat_completion_stream(
        self, payload: dict[str, Any], session_id: str = "gigacode-opencode"
    ) -> Iterator[bytes]:
        """Streaming chat completion. Yields raw SSE byte chunks from the backend.

        Retries only on the *initial* response status; once bytes have been
        emitted the stream is passed through untouched.
        """
        body = self._prepare_body({**payload, "stream": True})
        url = self.chat_url()
        last_error = ""
        for attempt in range(MAX_RETRIES):
            headers = self._chat_headers(session_id)
            headers["Accept"] = "text/event-stream"
            with httpx.Client(timeout=self._timeout, verify=self._verify) as client:
                with client.stream("POST", url, json=body, headers=headers) as resp:
                    if resp.status_code == 401:
                        self.get_token(force=True)
                        continue
                    if resp.status_code != 200:
                        last_error = f"HTTP {resp.status_code}: {resp.read()[:500]!r}"
                        if resp.status_code not in RETRYABLE_STATUS:
                            break
                        logger.warning(
                            "GigaCode chat stream %s (attempt %s/%s); retrying in %.1fs",
                            resp.status_code, attempt + 1, MAX_RETRIES,
                            RETRY_BACKOFF_S * (attempt + 1),
                        )
                        time.sleep(RETRY_BACKOFF_S * (attempt + 1))
                        continue
                    for chunk in resp.iter_bytes():
                        yield chunk
                    return
        raise RuntimeError(f"GigaCode chat stream failed: {last_error}")


def health_check(client: GigaCodeClient | None = None) -> dict[str, Any]:
    """Small diagnostic used by tests / CLI."""
    client = client or GigaCodeClient()
    out: dict[str, Any] = {
        "base_url": client.base_url,
        "device_code_source": str(client.device_source) if client.device_source else "env/in-memory",
    }
    try:
        token = client.get_token()
        out["token_ok"] = True
        out["token_len"] = len(token)
    except Exception as exc:
        out["token_ok"] = False
        out["token_error"] = str(exc)
        return out
    try:
        cfg = client.get_config()
        out["config_ok"] = True
        out["chat_url"] = cfg.chat_url
        out["models"] = [m.get("model") for m in cfg.chat_models]
    except Exception as exc:
        out["config_ok"] = False
        out["config_error"] = str(exc)
    return out


if __name__ == "__main__":  # pragma: no cover - manual diagnostic
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(health_check(), ensure_ascii=False, indent=2))
