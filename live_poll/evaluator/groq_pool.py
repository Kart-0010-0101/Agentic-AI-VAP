"""Thread-safe multi-key (5+) Groq API rotation pool with HTTP 429 cooldown failover."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

import requests
from dotenv import load_dotenv

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
PLACEHOLDER_KEYS = {"", "gsk_replace_with_your_real_key"}
_RETRY_BODY_RE = re.compile(r"try again in\s+(?:(\d+)m)?([\d.]+)\s*s", re.IGNORECASE)


def _clean_key(raw: str) -> str:
    val = raw.strip().strip('"').strip("'").strip()
    return "" if val in PLACEHOLDER_KEYS else val


def _load_keys_from_env() -> list[str]:
    """Load Groq keys from GROQ_API_KEYS, GROQ_API_KEY_1..10, GROQ_KEY_1..10, and GROQ_API_KEY (deduplicated)."""
    load_dotenv()
    ordered: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        k = _clean_key(raw)
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)

    raw_multi = os.environ.get("GROQ_API_KEYS", "")
    if raw_multi:
        for tok in re.split(r"[,;\s]+", raw_multi):
            _add(tok)

    for prefix in ("GROQ_API_KEY_", "GROQ_KEY_"):
        for i in range(1, 11):
            _add(os.environ.get(f"{prefix}{i}", ""))

    _add(os.environ.get("GROQ_API_KEY", ""))
    return ordered


def _parse_429_cooldown(resp: Any, consecutive_hits: int) -> float:
    """Extract exact retry cooldown seconds from Retry-After header or Groq error body."""
    headers = getattr(resp, "headers", None) or {}
    retry_hdr = headers.get("Retry-After") or headers.get("retry-after")
    if retry_hdr is not None:
        try:
            secs = float(str(retry_hdr).strip())
            if secs > 0:
                return min(secs + 0.5, 90.0)
        except ValueError:
            pass

    body_text = str(getattr(resp, "text", "") or "")
    m = _RETRY_BODY_RE.search(body_text)
    if m:
        mins = int(m.group(1) or 0)
        secs = float(m.group(2) or 0.0)
        total = mins * 60.0 + secs
        if total > 0:
            return min(total + 0.5, 90.0)

    # Escalating default cooldown when Groq gives no Retry-After hint
    backoff_table = (10.0, 20.0, 35.0, 60.0)
    return backoff_table[min(max(consecutive_hits - 1, 0), len(backoff_table) - 1)]


class GroqKeyPool:
    """Rotate across 5+ free Groq API keys automatically with per-key HTTP 429 cooldown failover."""

    def __init__(self, keys: list[str] | None = None, model: str | None = None) -> None:
        if keys is None:
            loaded = _load_keys_from_env()
        else:
            seen: set[str] = set()
            loaded = []
            for raw in keys:
                k = _clean_key(str(raw or ""))
                if k and k not in seen:
                    seen.add(k)
                    loaded.append(k)

        self._keys: list[str] = loaded
        self._cooldown_until: list[float] = [0.0] * len(loaded)
        self._consecutive_429: list[int] = [0] * len(loaded)
        self._cursor: int = 0
        self._lock = threading.Lock()
        env_model = os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL).strip() or DEFAULT_GROQ_MODEL
        self.model = (model or env_model).strip() or DEFAULT_GROQ_MODEL
        if self._keys:
            print(f"[GROQ] Pool ready: {len(self._keys)} API key(s) configured (model={self.model})", flush=True)

    @property
    def size(self) -> int:
        return len(self._keys)

    def has_keys(self) -> bool:
        return len(self._keys) > 0

    def status_summary(self) -> dict[str, Any]:
        """Safe non-secret summary of pool size and live cooldown state."""
        with self._lock:
            now = time.monotonic()
            cooling = sum(1 for ts in self._cooldown_until if ts > now)
            return {
                "total_keys": len(self._keys),
                "healthy_keys": len(self._keys) - cooling,
                "cooling_down_keys": cooling,
                "model": self.model,
            }

    def _acquire_key(self) -> tuple[int, str, float]:
        """Return (key_index, key_value, wait_seconds) picking the next non-cooled key immediately."""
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

    def mark_rate_limited(self, idx: int, retry_after: float = 10.0) -> None:
        with self._lock:
            if 0 <= idx < len(self._cooldown_until):
                self._consecutive_429[idx] += 1
                cooldown = max(1.0, min(float(retry_after), 90.0))
                self._cooldown_until[idx] = max(self._cooldown_until[idx], time.monotonic() + cooldown)

    def mark_healthy(self, idx: int) -> None:
        with self._lock:
            if 0 <= idx < len(self._cooldown_until):
                self._consecutive_429[idx] = 0
                self._cooldown_until[idx] = 0.0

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
        max_total_wait: float = 45.0,
        post_fn: Any = None,
        sleep_fn: Any = None,
    ) -> dict[str, Any]:
        """Send chat completion with automatic 5-key failover on HTTP 429 cooldown and JSON nudge on HTTP 400."""
        if not self._keys:
            return {
                "ok": False,
                "status_code": 0,
                "error": "NoGroqKeys",
                "detail": "No valid GROQ_API_KEYS, GROQ_API_KEY_1..5, or GROQ_API_KEY configured.",
            }

        sender = post_fn or requests.post
        sleeper = sleep_fn or time.sleep
        use_model = model or self.model
        n_keys = len(self._keys)
        # Allow trying every key immediately + a full recovery round after soonest cooldown clears
        attempts = max_attempts or max(n_keys * 2 + 2, 6)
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
        total_waited = 0.0

        for attempt in range(attempts):
            idx, key, wait_s = self._acquire_key()
            if wait_s > 0:
                remaining_budget = max(0.0, max_total_wait - total_waited)
                if remaining_budget <= 0.0:
                    last_err = (
                        f"All {n_keys} Groq key(s) cooling down after HTTP 429 "
                        f"(next key ready in {wait_s:.1f}s; waited {total_waited:.1f}s)"
                    )
                    break
                sleep_for = min(wait_s + 0.25, remaining_budget)
                print(
                    f"[GROQ] All {n_keys} key(s) on 429 cooldown — waiting {sleep_for:.1f}s for key #{idx + 1}",
                    flush=True,
                )
                sleeper(sleep_for)
                total_waited += sleep_for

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
                with self._lock:
                    hits = self._consecutive_429[idx] + 1
                cooldown = _parse_429_cooldown(resp, hits)
                self.mark_rate_limited(idx, cooldown)
                last_err = f"HTTP 429 on key #{idx + 1}/{n_keys} (cooldown {cooldown:.1f}s)"
                print(f"[GROQ] {last_err} — failing over to next healthy key", flush=True)
                continue

            if last_status == 413:
                last_err = f"HTTP 413 (Request Too Large / TPM limit): {getattr(resp, 'text', '')[:240]}"
                break

            if last_status == 400:
                last_err = f"HTTP 400: {getattr(resp, 'text', '')[:240]}"
                continue

            if last_status >= 400:
                last_err = f"HTTP {last_status}: {getattr(resp, 'text', '')[:240]}"
                if last_status in (401, 403):
                    self.mark_rate_limited(idx, 60.0)
                    continue
                if last_status >= 500:
                    self.mark_rate_limited(idx, 5.0)
                    continue
                break

            try:
                data = resp.json()
                raw = data["choices"][0]["message"]["content"].strip()
            except Exception as exc:
                last_err = f"MalformedResponse: {exc}"
                continue

            self.mark_healthy(idx)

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
                    "status_code": 200,
                    "content": raw,
                    "parsed": parsed,
                    "key_index": idx,
                    "tried_keys": tried_indices,
                    "model": use_model,
                }

            return {
                "ok": True,
                "status_code": 200,
                "content": raw,
                "key_index": idx,
                "tried_keys": tried_indices,
                "model": use_model,
            }

        return {
            "ok": False,
            "status_code": last_status,
            "error": f"GroqPoolExhausted (HTTP {last_status})",
            "detail": last_err,
            "tried_keys": tried_indices,
            "pool_size": n_keys,
        }
