"""Local OpenAI-compatible proxy that fronts the GigaCode backend.

OpenCode speaks the OpenAI API. GigaCode exposes an OpenAI-compatible
``/api/v2/chat/completions`` endpoint that is guarded by a short-lived bearer
token. This FastAPI app:

  * exposes ``/v1/models`` and ``/v1/chat/completions`` for OpenCode;
  * transparently mints/refreshes the GigaCode token;
  * forwards ``stream=True`` SSE and tool-calls untouched;
  * keeps everything UTF-8 (including Cyrillic) on Windows.

Run:  python proxy.py        (or)  uvicorn proxy:app --host 127.0.0.1 --port 8788
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from gigacode_client import GigaCodeAuthRequired, GigaCodeClient, health_check

try:  # optional .env support
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

logging.basicConfig(
    level=os.getenv("GIGACODE_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
# httpx logs every request at INFO; keep the console focused on our own logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("gigacode.proxy")

app = FastAPI(title="GigaCode OpenAI-compatible proxy", version="1.0.0")
client = GigaCodeClient()


def _error(status: int, message: str, err_type: str = "gigacode_error") -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"message": message, "type": err_type, "code": status}},
    )


@app.get("/health")
def health() -> JSONResponse:
    info = health_check(client)
    status = 200 if info.get("token_ok") else 503
    return JSONResponse(status_code=status, content=info)


@app.get("/v1/models")
def list_models() -> JSONResponse:
    try:
        models = client.list_models()
    except GigaCodeAuthRequired as exc:
        return _error(401, str(exc), "auth_required")
    except Exception as exc:
        return _error(502, f"Failed to list models: {exc}", "backend_error")

    # Also expose the OpenCode-facing alias (GIGACODE_MODEL_ID) so users can
    # select either the raw backend id or the friendly alias.
    alias = os.getenv("GIGACODE_MODEL_ID", "gigacode")
    if alias and all(m["id"] != alias for m in models):
        models.append(
            {
                "id": alias,
                "object": "model",
                "created": 0,
                "owned_by": "gigacode",
                "name": os.getenv("GIGACODE_MODEL_NAME", "GigaCode"),
            }
        )
    return JSONResponse({"object": "list", "data": models})


def _map_model(model: str | None) -> str:
    """Map the OpenCode alias to the real GigaCode model name."""
    backend = os.getenv("GIGACODE_MODEL_NAME", "GigaCode")
    alias = os.getenv("GIGACODE_MODEL_ID", "gigacode")
    if not model or model in (alias, "gigacode", "default"):
        return backend
    return model


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    try:
        payload: dict[str, Any] = await request.json()
    except Exception:
        return _error(400, "Invalid JSON body", "invalid_request")

    payload["model"] = _map_model(payload.get("model"))
    stream = bool(payload.get("stream"))
    session_id = request.headers.get("x-session-id") or f"opencode-{uuid.uuid4().hex[:12]}"

    if not stream:
        try:
            data = client.chat_completion(payload, session_id=session_id)
        except GigaCodeAuthRequired as exc:
            return _error(401, str(exc), "auth_required")
        except Exception as exc:
            logger.exception("chat_completion failed")
            return _error(502, f"GigaCode request failed: {exc}", "backend_error")
        # Keep the client's requested model name in the response for clarity.
        if isinstance(data, dict) and "model" in data:
            data["model"] = payload["model"]
        return JSONResponse(content=data)

    # Streaming: pipe SSE from the backend straight through.
    try:
        stream_iter = client.chat_completion_stream(payload, session_id=session_id)
    except GigaCodeAuthRequired as exc:
        return _error(401, str(exc), "auth_required")

    def sse_generator():
        started = time.time()
        try:
            for chunk in stream_iter:
                yield chunk
        except GigaCodeAuthRequired as exc:
            err = {"error": {"message": str(exc), "type": "auth_required"}}
            yield f"data: {json.dumps(err)}\n\n".encode("utf-8")
        except Exception as exc:  # pragma: no cover - network failures
            logger.exception("streaming failed")
            err = {"error": {"message": f"GigaCode stream failed: {exc}", "type": "backend_error"}}
            yield f"data: {json.dumps(err)}\n\n".encode("utf-8")
        finally:
            logger.debug("stream finished in %.2fs", time.time() - started)

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/")
def root() -> JSONResponse:
    return JSONResponse(
        {
            "service": "gigacode-opencode-proxy",
            "openai_endpoints": ["/v1/models", "/v1/chat/completions"],
            "health": "/health",
        }
    )


def main() -> None:
    import uvicorn

    host = os.getenv("PROXY_HOST", "127.0.0.1")
    port = int(os.getenv("PROXY_PORT", "8788"))
    logger.info("Starting GigaCode proxy on http://%s:%s", host, port)
    logger.info("GigaCode base: %s", client.base_url)
    logger.info("device_code source: %s", client.device_source or "env/in-memory")
    uvicorn.run(app, host=host, port=port, log_level=os.getenv("GIGACODE_LOG_LEVEL", "info").lower())


if __name__ == "__main__":
    main()
