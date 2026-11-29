"""Thread-safe multi-key Groq API rotation pool with HTTP 429 cooldown failover."""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

import requests
from dotenv import load_dotenv

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
PLACEHOLDER_KEYS = {"", "gsk_replace_with_your_real_key"}


class GroqKeyPool:
    """Rotate across up to 5+ free Groq API keys automatically when any key hits HTTP 429."""

    def __init__(self, keys: list[str] | None = None, model: str | None = None) -> None:
        if keys is None:
            load_dotenv()
            raw_multi = os.environ.get("GROQ_API_KEYS", "")
            parsed = [k.strip() for k in raw_multi.split(",") if k.strip() and k.strip() not in PLACEHOLDER_KEYS]
            single = os.environ.get("GROQ_API_KEY", "").strip()
            if single and single not in PLACEHOLDER_KEYS and single not in parsed:
                parsed.append(single)
            keys = parsed
        else:
            keys = [k.strip() for k in keys if k and k.strip() and k.strip() not in PLACEHOLDER_KEYS]

        self._keys: list[str] = keys
        self._cooldown_until: list[float] = [0.0] * len(keys)
        self._cursor: int = 0
        self._lock = threading.Lock()
        env_model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
        self.model = (model or env_model).strip() or DEFAULT_GROQ_MODEL

    @property
    def size(self) -> int:
        return len(self._keys)

    def has_keys(self) -> bool:
        return len(self._keys) > 0

    def _acquire_key(self) -> tuple[int, str, float]:
        """Return (key_index, key_value, wait_seconds) picking the next non-cooled key."""
        with self._lock:
            if not self._keys:
                return -1, "", 0.0
            now = time.monotonic()
            n = len(self._keys)
            for offset in range(n):
                idx = (self._cursor + offset) % n
                if self._cooldown_until[idx] <= now:
                    self._cursor = (idx + 1) % n
                    return idx, self._keys[idx], 0.0
            # All keys are cooling down: pick the one ready soonest
            soonest = min(range(n), key=lambda i: self._cooldown_until[i])
            wait_s = max(0.0, self._cooldown_until[soonest] - now)
            self._cursor = (soonest + 1) % n
            return soonest, self._keys[soonest], wait_s

    def mark_rate_limited(self, idx: int, retry_after: float = 8.0) -> None:
        with self._lock:
            if 0 <= idx < len(self._cooldown_until):
                self._cooldown_until[idx] = max(self._cooldown_until[idx], time.monotonic() + min(retry_after, 30.0))

    def next_key(self) -> tuple[int, str]:
        """Return (index, api_key) for subprocess injection, or (-1, '') if no keys configured."""
        idx, key, _ = self._acquire_key()
        return idx, key

    def post_chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 550,
        json_mode: bool = True,
        timeout: int = 30,
        max_attempts: int | None = None,
        post_fn: Any = None,
    ) -> dict[str, Any]:
        """Send chat completion with automatic key failover on HTTP 429 and JSON nudge on HTTP 400."""
        if not self._keys:
            return {"ok": False, "error": "NoGroqKeys", "detail": "No valid GROQ_API_KEYS or GROQ_API_KEY configured."}

        sender = post_fn or requests.post
        use_model = model or self.model
        attempts = max_attempts or max(len(self._keys) + 2, 4)
        base_payload: dict[str, Any] = {
            "model": use_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            base_payload["response_format"] = {"type": "json_object"}
        if "qwen" in use_model.lower():
            base_payload["reasoning_effort"] = "none"

        last_err = "Unknown error"
        last_status = 0
        tried_indices: list[int] = []

        for attempt in range(attempts):
            idx, key, wait_s = self._acquire_key()
            if wait_s > 0:
                time.sleep(min(wait_s, 15.0))
            tried_indices.append(idx)

            req_body = dict(base_payload)
            if attempt >= 1 and last_status == 400 and json_mode:
                req_body["messages"] = messages + [
                    {"role": "user", "content": "Return ONLY a valid raw JSON object starting with '{'. No prose."}
                ]
                req_body["max_tokens"] = max(max_tokens, 700)

            try:
                resp = sender(
                    GROQ_API_URL,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=req_body,
                    timeout=timeout,
                )
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                last_status = 0
                continue

            last_status = getattr(resp, "status_code", 0)
            if last_status == 429:
                retry_hdr = resp.headers.get("Retry-After", "8") if hasattr(resp, "headers") else "8"
                try:
                    cooldown = float(retry_hdr)
                except ValueError:
                    cooldown = 8.0
                self.mark_rate_limited(idx, cooldown)
                last_err = f"HTTP 429 on key #{idx + 1} (cooldown {cooldown:.1f}s)"
                continue

            if last_status == 400:
                last_err = f"HTTP 400: {getattr(resp, 'text', '')[:240]}"
                continue

            if last_status >= 400:
                last_err = f"HTTP {last_status}: {getattr(resp, 'text', '')[:240]}"
                if last_status in (401, 403):
                    self.mark_rate_limited(idx, 30.0)
                    continue
                break

            try:
                data = resp.json()
                raw = data["choices"][0]["message"]["content"].strip()
            except Exception as exc:
                last_err = f"MalformedResponse: {exc}"
                continue

            if json_mode:
                start, end = raw.find("{"), raw.rfind("}")
                candidate = raw[start : end + 1] if start != -1 and end > start else raw
                try:
                    parsed = json.loads(candidate)
                except json.JSONDecodeError as exc:
                    last_err = f"JSONDecodeError: {exc}"
                    last_status = 400
                    continue
                return {
                    "ok": True,
                    "content": raw,
                    "parsed": parsed,
                    "key_index": idx,
                    "tried_keys": tried_indices,
                    "model": use_model,
                }

            return {
                "ok": True,
                "content": raw,
                "key_index": idx,
                "tried_keys": tried_indices,
                "model": use_model,
            }

        return {
            "ok": False,
            "error": f"GroqPoolExhausted (HTTP {last_status})",
            "detail": last_err,
            "tried_keys": tried_indices,
        }
