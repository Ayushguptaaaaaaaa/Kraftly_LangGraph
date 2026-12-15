"""ModelManager: primary / fallback / chat Gemini models (LangChain ChatGoogleGenerativeAI) with per-model rate
limits and cooldowns for quota or overload errors. Tests can inject a fake chat model via `set_test_llm`."""
from __future__ import annotations

import logging
import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.core.events import bus

log = logging.getLogger("app.ai.llm")
PACIFIC = ZoneInfo("America/Los_Angeles")

QUOTA_MARKERS = ("429", "resource_exhausted", "quota", "rate limit", "ratelimit", "too many requests")
OVERLOAD_MARKERS = ("503", "unavailable", "overloaded", "high demand", "try again later", "500 internal", "deadline")

# One LLM job at a time (free-tier friendly).
AI_LOCK = threading.Semaphore(1)


def classify(exc: BaseException) -> str:
    text = f"{type(exc).__name__} {exc}".lower()
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code == 429 or any(m in text for m in QUOTA_MARKERS):
        return "quota_daily" if ("per day" in text or "perday" in text or "daily" in text) else "quota"
    if code in (500, 502, 503, 504) or any(m in text for m in OVERLOAD_MARKERS):
        return "overload"
    if "api key" in text or "permission" in text or "401" in text or "403" in text or "api_key_invalid" in text:
        return "auth"
    return "other"


def _next_pacific_midnight() -> datetime:
    now = datetime.now(PACIFIC)
    nxt = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=PACIFIC)
    return nxt.astimezone(UTC)


class ModelManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: dict[str, object] = {}
        self.cooldown_until: dict[str, datetime | None] = {"primary": None, "fallback": None, "chat": None}
        self.cooldown_reason: dict[str, str | None] = {"primary": None, "fallback": None, "chat": None}
        self.last_error: str | None = None
        self._day = date.today()
        self.runs_today = 0
        self.chat_answers_today = 0
        self._limiters: dict[str, object] = {}
        self._test_llm = None  # tests: a LangChain fake chat model used for every kind

    @property
    def models(self) -> dict[str, str]:
        s = get_settings()
        return {"primary": s.LLM_MODEL, "fallback": s.LLM_FALLBACK_MODEL, "chat": s.LLM_CHAT_MODEL or s.LLM_FALLBACK_MODEL}

    def set_test_llm(self, llm) -> None:
        """Use a (fake) LangChain chat model for every kind, even in mock mode. None switches back."""
        self._test_llm = llm

    def _limiter(self, model: str, rpm: int):
        from langchain_core.rate_limiters import InMemoryRateLimiter

        if model not in self._limiters:  # one limiter per model, shared by all agents and threads
            self._limiters[model] = InMemoryRateLimiter(requests_per_second=max(rpm, 1) / 60.0,
                                                        check_every_n_seconds=0.2, max_bucket_size=max(rpm, 1))
        return self._limiters[model]

    def get_llm(self, kind: str):
        """LangChain chat model for primary / fallback / chat (cached)."""
        if self._test_llm is not None:
            return self._test_llm
        from langchain_google_genai import ChatGoogleGenerativeAI

        s = get_settings()
        model = self.models[kind]
        name = model.split("/", 1)[1] if model.startswith("gemini/") else model
        timeout = s.LLM_CHAT_TIMEOUT_SECONDS if kind == "chat" else s.LLM_TIMEOUT_SECONDS
        # the limiter belongs to the model (Google's limits are per model), so its budget is the model's: the chat
        # model keeps the chat budget even when the insights report uses it as its fallback. Otherwise whichever
        # caller came first set it, and after a report the chat crawled at the main model's 4 requests a minute.
        rpm = s.LLM_CHAT_MAX_RPM if kind == "chat" or model == self.models.get("chat") else s.LLM_MAX_RPM
        key = f"{kind}:{model}"
        with self._lock:
            if key not in self._cache:
                self._cache[key] = ChatGoogleGenerativeAI(
                    model=name, google_api_key=s.api_key, timeout=timeout, max_retries=0,
                    rate_limiter=self._limiter(name, rpm))
            return self._cache[key]

    def _available(self, kind: str) -> bool:
        until = self.cooldown_until.get(kind)
        return until is None or until <= datetime.now(UTC)

    def available(self, kind: str) -> bool:
        return self._available(kind)

    def usable_kinds(self) -> list[str]:
        s = get_settings()
        if self._test_llm is not None:
            return ["primary"]
        if s.LLM_MOCK_MODE or not s.api_key:
            return []
        return ["primary", "fallback"]

    def chat_kinds(self) -> list[str]:
        """Fast chat model first; the main model only as a backup (it has a low per-minute limit)."""
        s = get_settings()
        if self._test_llm is not None:
            return ["chat"]
        if s.LLM_MOCK_MODE or not s.api_key:
            return []
        return ["chat", "primary"] if self.models["chat"] != self.models["primary"] else ["chat"]

    def current_kind(self) -> str:
        if get_settings().LLM_MOCK_MODE:
            return "rule-based"
        if not get_settings().api_key:
            return "rule-based"
        if self._available("primary"):
            return "primary"
        if self._available("fallback"):
            return "fallback"
        return "rule-based"

    def model_name(self, kind: str) -> str:
        if self._test_llm is not None:
            return "test-model"
        return self.models.get(kind, "rule-based").split("/", 1)[-1]

    def report_failure(self, kind: str, exc: BaseException) -> str:
        cls = classify(exc)
        msg = str(exc)[:300]
        now = datetime.now(UTC)
        until = None
        if cls == "quota_daily":
            until = _next_pacific_midnight()
        elif cls == "quota":
            until = now + timedelta(seconds=65)
        elif cls == "overload":
            # a 503 "high demand" / 504 is usually a short busy moment on Google's side: pause briefly, then try again
            # (a 10-minute pause here once sent a whole insights report to the rule-based fallback)
            until = now + (timedelta(seconds=15) if kind == "chat" else timedelta(seconds=60))
        elif cls == "auth":
            until = now + timedelta(hours=1)
        with self._lock:
            self.last_error = f"{kind}: {cls}: {msg}"
            if until and kind in self.cooldown_until:
                self.cooldown_until[kind] = until
                self.cooldown_reason[kind] = cls
        log.warning("LLM %s failed (%s): %s", kind, cls, msg)
        if until:
            bus.publish("global", "ai_status", self.status())
        return cls

    def report_success(self, kind: str) -> None:
        """A call worked: lift a short overload pause (daily-quota and auth pauses stay until they end)."""
        with self._lock:
            until = self.cooldown_until.get(kind)
            if until and until - datetime.now(UTC) < timedelta(minutes=2):
                self.cooldown_until[kind] = None

    def seconds_until_available(self, kinds: list[str]) -> float | None:
        """Seconds until the first of `kinds` comes off a short pause (busy or per-minute limit), or None when
        each is paused for a long reason (daily quota, bad key)."""
        now = datetime.now(UTC)
        waits = []
        for k in kinds:
            until = self.cooldown_until.get(k)
            if until is None or until <= now:
                return 0.0
            if self.cooldown_reason.get(k) in ("overload", "quota"):
                waits.append((until - now).total_seconds())
        return min(waits) if waits else None

    def count(self, what: str) -> None:
        with self._lock:
            if self._day != date.today():
                self._day = date.today()
                self.runs_today = self.chat_answers_today = 0
            if what == "run":
                self.runs_today += 1
            else:
                self.chat_answers_today += 1

    def status(self) -> dict:
        s = get_settings()
        cd = self.cooldown_until
        return {
            "mock_mode": s.LLM_MOCK_MODE,
            "primary_model": s.LLM_MODEL,
            "fallback_model": s.LLM_FALLBACK_MODEL,
            "primary_available": self._available("primary") and not s.LLM_MOCK_MODE,
            "primary_cooldown_until": cd["primary"].isoformat() if cd["primary"] and not self._available("primary") else None,
            "fallback_available": self._available("fallback") and not s.LLM_MOCK_MODE,
            "fallback_cooldown_until": cd["fallback"].isoformat() if cd["fallback"] and not self._available("fallback") else None,
            "last_error": self.last_error,
            "runs_today": self.runs_today,
            "chat_answers_today": self.chat_answers_today,
            "busy": AI_LOCK._value == 0,  # noqa: SLF001
        }


model_manager = ModelManager()


def message_text(content: Any) -> str:
    """LangChain message content can be a string or a list of parts (Gemini)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")
