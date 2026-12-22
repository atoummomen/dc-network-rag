"""Chat completions with a response cache and bounded backoff. Never logs the URL or the key."""

import hashlib
import json
import re
import time
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol

import httpx

from dcrag.config import RESPONSES, RETRIES
from dcrag.env import read_env

RETRY_STATUS = {429, 500, 502, 503, 504}
MAX_WAIT_S = 60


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


def read_saved(path: Path) -> dict[str, Any]:
    saved = json.loads(path.read_text())
    choices = saved["response"].get("choices") or [{}]  # a blocked reply has none
    content = choices[0].get("message", {}).get("content") or ""
    return {"content": content, "latency_s": saved["latency_s"]}


class Gemini:
    @cached_property
    def _http(self) -> httpx.Client:
        """Opened on the first request, so that saved answers need no key."""
        env = read_env()
        if not (env.get("LLM_BASE_URL") and env.get("LLM_API_KEY")):
            raise LLMError("set LLM_BASE_URL and LLM_API_KEY in .env")
        return httpx.Client(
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
            _check(response)
            latency = round(response.elapsed.total_seconds(), 2)  # the attempt that worked
            saved = {"latency_s": latency, "response": response.json()}
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")  # renamed when complete, never half a file
            part.write_text(json.dumps(saved, indent=2) + "\n")
            part.replace(path)
        return read_saved(path)

    def _send(self, method: str, url: str, body: dict[str, Any] | None) -> httpx.Response:
        for attempt in range(RETRIES):
            status, message, wait = 0, "no response", 2 ** (attempt + 1)
            try:
                response = self._http.request(method, url, json=body)
                if response.is_success:
                    return response
                status, message = response.status_code, _message(response)
                asked = response.headers.get("Retry-After", "")
                wait = min(int(asked), MAX_WAIT_S) if asked.isdigit() else wait
            except httpx.HTTPError as err:
                message = type(err).__name__
            except httpx.InvalidURL:
                raise LLMError("LLM_BASE_URL is not a valid URL") from None
            if status and status not in RETRY_STATUS:
                raise LLMError(f"HTTP {status}: {message}")
            if attempt + 1 < RETRIES:
                time.sleep(wait)
        error = QuotaError if status == 429 else LLMError
        raise error(f"HTTP {status} after {RETRIES} attempts: {message}")


def _check(response: httpx.Response) -> None:
    """A payload without a reply is an error. Saving it would keep it for ever.

    A reply that was cut or blocked is the model's answer: it is kept, and scores as invalid.
    """
    try:
        choice = response.json()["choices"][0]
        answered = bool(choice["finish_reason"]) and isinstance(choice["message"], dict)
    except (ValueError, LookupError, TypeError):
        answered = False
    if not answered:
        raise LLMError(f"HTTP 200 without a reply: {_message(response)}")


def _message(response: httpx.Response) -> str:
    """The error text of the endpoint, without the key or anything that looks like one."""
    text = response.text
    for value in read_env().values():
        text = text.replace(value, "[removed]") if value else text
    return re.sub(r"https?://\S+|\b[\w-]{30,}\b", "[removed]", text)[:300]
