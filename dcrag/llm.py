"""Chat completions with a response cache and bounded backoff. Never logs the URL or the key."""

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Protocol

import httpx

from dcrag.config import RESPONSES, RETRIES
from dcrag.env import read_env

RETRY_STATUS = {429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    """The endpoint refused or failed a request."""


class QuotaError(LLMError):
    """Still HTTP 429 after every retry."""


class Client(Protocol):
    def complete(self, body: dict[str, Any], incident: str) -> dict[str, Any]:
        """Return {"content": str, "latency_s": float}."""
        ...


def _cache_path(body: dict[str, Any], incident: str) -> Path:
    """The file of this exact request: any change to the prompt gives another name."""
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:12]
    return RESPONSES / str(body["model"]) / f"{incident}-{key}.json"


def _read(path: Path) -> dict[str, Any]:
    saved = json.loads(path.read_text())
    choices = saved["response"].get("choices") or [{}]  # a blocked reply has none
    content = choices[0].get("message", {}).get("content") or ""
    return {"content": content, "latency_s": saved["latency_s"]}


class Replay:
    """Answers from saved responses only. Needs no key and never opens a connection."""

    def complete(self, body: dict[str, Any], incident: str) -> dict[str, Any]:
        path = _cache_path(body, incident)
        if not path.exists():
            raise LLMError(f"no saved response for incident {incident}")
        return _read(path)


class Gemini:
    def __init__(self) -> None:
        env = read_env()
        self._http = httpx.Client(
            base_url=env["LLM_BASE_URL"].rstrip("/") + "/",
            headers={"Authorization": f"Bearer {env['LLM_API_KEY']}"},
            timeout=120,
        )

    def models(self) -> set[str]:
        response = self._send("GET", "models", None)
        return {m["id"].removeprefix("models/") for m in response.json()["data"]}

    def complete(self, body: dict[str, Any], incident: str) -> dict[str, Any]:
        """Answer from the cache when this exact request was completed before."""
        path = _cache_path(body, incident)
        if not path.exists():
            response = self._send("POST", "chat/completions", body)
            latency = round(response.elapsed.total_seconds(), 2)  # the attempt that worked
            saved = {"latency_s": latency, "response": response.json()}
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(saved, indent=2) + "\n")
        return _read(path)

    def _send(self, method: str, url: str, body: dict[str, Any] | None) -> httpx.Response:
        for attempt in range(RETRIES):
            status, message = 0, "no response"
            try:
                response = self._http.request(method, url, json=body)
                if response.is_success:
                    return response
                status, message = response.status_code, _message(response)
            except httpx.TransportError as err:
                message = type(err).__name__
            if status and status not in RETRY_STATUS:
                raise LLMError(f"HTTP {status}: {message}")
            if attempt + 1 < RETRIES:
                time.sleep(2 ** (attempt + 1))
        error = QuotaError if status == 429 else LLMError
        raise error(f"HTTP {status} after {RETRIES} attempts: {message}")


def _message(response: httpx.Response) -> str:
    """The error text of the endpoint, without anything that looks like a key or a URL."""
    return re.sub(r"https?://\S+|\b[\w-]{30,}\b", "[removed]", response.text)[:300]
