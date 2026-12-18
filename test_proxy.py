"""Test the GigaCode <-> OpenCode proxy end-to-end.

Runs against a live proxy (default http://127.0.0.1:8788) and verifies:

  * /health                (token + config reachable)
  * /v1/models             (OpenAI-compatible model list)
  * /v1/chat/completions   (non-streaming)
  * /v1/chat/completions   (streaming SSE)
  * Cyrillic / UTF-8 round-trip

Usage:
    .venv\\Scripts\\python.exe test_proxy.py
    .venv\\Scripts\\python.exe test_proxy.py --base http://127.0.0.1:8788 --model gigacode
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx


def _print_header(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)


def test_health(client: httpx.Client) -> bool:
    _print_header("1. /health")
    try:
        r = client.get("/health", timeout=60)
        print("HTTP", r.status_code)
        print(json.dumps(r.json(), ensure_ascii=False, indent=2))
        return r.status_code == 200
    except Exception as exc:
        print("FAILED:", exc)
        return False


def test_models(client: httpx.Client) -> bool:
    _print_header("2. /v1/models")
    try:
        r = client.get("/v1/models", timeout=60)
        print("HTTP", r.status_code)
        data = r.json()
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return r.status_code == 200 and data.get("data")
    except Exception as exc:
        print("FAILED:", exc)
        return False


def test_chat(client: httpx.Client, model: str) -> bool:
    _print_header("3. /v1/chat/completions (non-streaming, Cyrillic)")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Отвечай кратко."},
            {"role": "user", "content": "Привет! Ответь одним словом по-русски."},
        ],
        "stream": False,
        "max_tokens": 64,
    }
    try:
        r = client.post("/v1/chat/completions", json=payload, timeout=180)
        print("HTTP", r.status_code)
        data = r.json()
        print(json.dumps(data, ensure_ascii=False, indent=2)[:1500])
        if r.status_code != 200:
            return False
        choices = data.get("choices") or []
        return bool(choices)
    except Exception as exc:
        print("FAILED:", exc)
        return False


def test_stream(client: httpx.Client, model: str) -> bool:
    _print_header("4. /v1/chat/completions (streaming SSE)")
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Посчитай от 1 до 3."}],
        "stream": True,
        "max_tokens": 64,
    }
    try:
        got_chunk = False
        with client.stream("POST", "/v1/chat/completions", json=payload, timeout=180) as r:
            print("HTTP", r.status_code, "Content-Type:", r.headers.get("content-type"))
            if r.status_code != 200:
                print(r.read().decode("utf-8", "replace")[:500])
                return False
            for line in r.iter_lines():
                if not line:
                    continue
                if line.startswith("data:"):
                    got_chunk = True
                    print(line[:160])
                if "[DONE]" in line:
                    break
        return got_chunk
    except Exception as exc:
        print("FAILED:", exc)
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8788")
    parser.add_argument("--model", default="gigacode")
    args = parser.parse_args()

    print(f"Testing proxy at {args.base} with model '{args.model}'")
    results: dict[str, bool] = {}
    with httpx.Client(base_url=args.base) as client:
        results["health"] = test_health(client)
        results["models"] = test_models(client)
        results["chat"] = test_chat(client, args.model)
        results["stream"] = test_stream(client, args.model)

    _print_header("SUMMARY")
    for name, ok in results.items():
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")

    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
