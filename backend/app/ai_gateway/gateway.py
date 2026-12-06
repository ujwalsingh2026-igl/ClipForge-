"""Provider-independent Cloud AI API Gateway with routing, caching, rate limits, and budget caps."""

from abc import ABC, abstractmethod
import asyncio
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import random
import time
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.agentic import CostRecord, ModelUsage, ProviderRateCard, TokenConsumption, WorkflowExecution
from app.models.core import Organization

logger = get_logger("ai_gateway")
TModel = TypeVar("TModel", bound=BaseModel)


class BudgetExceededError(RuntimeError):
    """Raised when workflow or organization AI budget is reached."""


class CloudAIDisabledError(RuntimeError):
    """Raised when org policy disables Cloud AI or blocks all configured providers."""


class GatewayUnavailableError(RuntimeError):
    """Raised when all Cloud AI providers fail after retries and fallbacks."""


@dataclass
class GatewayRawResponse:
    text: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int
    provider: str
    model_name: str
    latency_ms: int


class LLMProviderAdapter(ABC):
    """Abstract adapter for Cloud AI model providers."""

    provider_name: str

    @abstractmethod
    async def generate_json(
        self,
        *,
        model_name: str,
        system_prompt: str,
        user_payload: str,
        schema_json: dict[str, Any],
        timeout_s: int,
    ) -> GatewayRawResponse:
        """Call external Cloud AI endpoint and return structured JSON text + token counts."""


class GeminiAdapter(LLMProviderAdapter):
    provider_name = "gemini"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def generate_json(
        self,
        *,
        model_name: str,
        system_prompt: str,
        user_payload: str,
        schema_json: dict[str, Any],
        timeout_s: int,
    ) -> GatewayRawResponse:
        if not self.api_key:
            raise GatewayUnavailableError("GEMINI_API_KEY is not configured.")
        t0 = time.perf_counter()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        schema_hint = json.dumps(schema_json, separators=(",", ":"))
        body = {
            "systemInstruction": {
                "parts": [{"text": f"{system_prompt}\n\nReturn ONLY a single valid JSON object matching this JSON Schema (no extra keys):\n{schema_hint}"}]
            },
            "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        }
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(url, params={"key": self.api_key}, json=body)
            resp.raise_for_status()
            data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        text = next((p["text"] for p in reversed(parts) if "text" in p and not p.get("thought")), "")
        usage = data.get("usageMetadata", {})
        return GatewayRawResponse(
            text=text,
            prompt_tokens=int(usage.get("promptTokenCount", 0)),
            completion_tokens=int(usage.get("candidatesTokenCount", 0)),
            cached_tokens=int(usage.get("cachedContentTokenCount", 0)),
            provider=self.provider_name,
            model_name=model_name,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )


class OpenAICompatibleAdapter(LLMProviderAdapter):
    def __init__(self, provider_name: str, api_key: str, base_url: str = "https://api.openai.com/v1") -> None:
        self.provider_name = provider_name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def generate_json(
        self,
        *,
        model_name: str,
        system_prompt: str,
        user_payload: str,
        schema_json: dict[str, Any],
        timeout_s: int,
    ) -> GatewayRawResponse:
        if not self.api_key:
            raise GatewayUnavailableError(f"API key for {self.provider_name} is not configured.")
        t0 = time.perf_counter()
        body = {
            "model": model_name,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return GatewayRawResponse(
            text=text,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            cached_tokens=int(usage.get("prompt_tokens_details", {}).get("cached_tokens", 0)),
            provider=self.provider_name,
            model_name=model_name,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )


class SlidingWindowRateLimiter:
    """In-memory / Redis-compatible sliding-window RPM + TPM limiter."""

    def __init__(self) -> None:
        self._req_times: dict[str, deque[float]] = defaultdict(deque)
        self._token_log: dict[str, deque[tuple[float, int]]] = defaultdict(deque)

    def check_and_consume(self, key: str, rpm_limit: int, tpm_limit: int, est_tokens: int) -> bool:
        now = time.time()
        cutoff = now - 60.0
        reqs = self._req_times[key]
        while reqs and reqs[0] < cutoff:
            reqs.popleft()
        toks = self._token_log[key]
        while toks and toks[0][0] < cutoff:
            toks.popleft()
        current_tokens = sum(t[1] for t in toks)
        if len(reqs) >= rpm_limit or (current_tokens + est_tokens) > tpm_limit:
            return False
        reqs.append(now)
        toks.append((now, est_tokens))
        return True


class AIGateway:
    """Centralized provider-independent AI Gateway with budget, cache, fallback, and validation."""

    def __init__(
        self,
        adapters: dict[str, LLMProviderAdapter] | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        settings = get_settings()
        self.settings = settings
        self.adapters = adapters or {
            "gemini": GeminiAdapter(settings.gemini_api_key),
            "openai": OpenAICompatibleAdapter("openai", settings.openai_api_key),
            "openai_compatible": OpenAICompatibleAdapter(
                "openai_compatible",
                settings.openai_compatible_api_key,
                settings.openai_compatible_base_url or "https://api.openai.com/v1",
            ),
        }
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self._cache: dict[str, str] = {}

    def clear_cache(self) -> None:
        self._cache.clear()

    def _route_candidates(self, complexity_tier: str) -> list[tuple[str, str, int]]:
        """Return ordered (provider, model_name, timeout_s) candidates for tier."""
        s = self.settings
        tier_map = {
            "tier_fast": (s.ai_model_tier_fast, s.ai_fallback_model_fast, s.ai_gateway_timeout_fast_s),
            "tier_balanced": (s.ai_model_tier_balanced, s.ai_fallback_model_balanced, s.ai_gateway_timeout_balanced_s),
            "tier_reasoning": (s.ai_model_tier_reasoning, s.ai_fallback_model_reasoning, s.ai_gateway_timeout_reasoning_s),
        }
        primary_model, fallback_model, timeout_s = tier_map.get(
            complexity_tier, (s.ai_model_tier_fast, s.ai_fallback_model_fast, 30)
        )
        candidates = [(s.ai_primary_provider, primary_model, timeout_s)]
        if s.ai_fallback_provider and s.ai_fallback_provider != s.ai_primary_provider:
            candidates.append((s.ai_fallback_provider, fallback_model, timeout_s))
        for prov in self.adapters:
            if prov not in {c[0] for c in candidates}:
                candidates.append((prov, primary_model, timeout_s))
        return candidates

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return max(64, len(text) // 4)

    @staticmethod
    def _compute_cost(
        rate_card: ProviderRateCard | None,
        prompt_tokens: int,
        cached_tokens: int,
        completion_tokens: int,
    ) -> float:
        if rate_card is None:
            return 0.0
        if rate_card.is_free_allowance:
            return 0.0
        p_in = float(rate_card.input_usd_per_1m or 0.0)
        p_cache = float(rate_card.cached_input_usd_per_1m or p_in)
        p_out = float(rate_card.output_usd_per_1m or 0.0)
        billable_in = max(0, prompt_tokens - cached_tokens)
        return round(
            (billable_in / 1_000_000.0) * p_in
            + (cached_tokens / 1_000_000.0) * p_cache
            + (completion_tokens / 1_000_000.0) * p_out,
            6,
        )

    async def invoke_structured(
        self,
        db: AsyncSession,
        *,
        organization_id: str,
        workflow_id: str | None,
        agent_execution_id: str | None,
        complexity_tier: str,
        system_prompt: str,
        user_payload: dict[str, Any],
        response_model: type[TModel],
        schema_version: str = "2.0.0",
        max_output_tokens_est: int = 1000,
    ) -> tuple[TModel, dict[str, Any]]:
        """Invoke Cloud AI API with privacy check, cache, rate limit, budget check, retry, and Pydantic validation."""
        org = (await db.execute(select(Organization).where(Organization.id == organization_id))).scalar_one()
        org_settings = org.settings or {}
        if not org_settings.get("allow_cloud_ai", True):
            raise CloudAIDisabledError("Organization has disabled Cloud AI processing.")

        no_training_only = org_settings.get("cloud_ai_data_policy", "no_training_only") == "no_training_only"
        canonical_payload = json.dumps(user_payload, sort_keys=True, separators=(",", ":"))
        req_hash = hashlib.sha256(
            f"{complexity_tier}:{schema_version}:{system_prompt}:{canonical_payload}".encode("utf-8")
        ).hexdigest()

        wf: WorkflowExecution | None = None
        if workflow_id:
            wf = (await db.execute(select(WorkflowExecution).where(WorkflowExecution.id == workflow_id))).scalar_one_or_none()

        # 1. Request Cache Lookup (zero external API spend)
        if req_hash in self._cache:
            cached_raw = self._cache[req_hash]
            parsed = response_model.model_validate_json(cached_raw)
            usage_row = ModelUsage(
                organization_id=organization_id,
                workflow_id=workflow_id,
                agent_execution_id=agent_execution_id,
                provider="cache",
                model_name=complexity_tier,
                complexity_tier=complexity_tier,
                request_hash=req_hash,
                cache_hit=True,
                fallback_used=False,
                status="succeeded",
                latency_ms=0,
            )
            db.add(usage_row)
            await db.flush()
            db.add(
                TokenConsumption(
                    model_usage_id=usage_row.id,
                    organization_id=organization_id,
                    workflow_id=workflow_id,
                    prompt_tokens=0,
                    cached_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                )
            )
            return parsed, {"cache_hit": True, "cost_usd": 0.0, "total_tokens": 0}

        # 2. Pre-flight Budget Check
        est_in_tokens = self._estimate_tokens(system_prompt + canonical_payload)
        est_total_tokens = est_in_tokens + max_output_tokens_est
        if wf is not None:
            policy = wf.budget_policy or {}
            max_tokens = int(policy.get("max_tokens", self.settings.default_job_max_tokens))
            max_cost = float(policy.get("max_cost_usd", self.settings.default_job_max_cost_usd))
            if (wf.spent_tokens + est_total_tokens) > max_tokens or float(wf.spent_cost_usd) >= max_cost:
                db.add(
                    ModelUsage(
                        organization_id=organization_id,
                        workflow_id=workflow_id,
                        agent_execution_id=agent_execution_id,
                        provider="budget_guard",
                        model_name=complexity_tier,
                        complexity_tier=complexity_tier,
                        request_hash=req_hash,
                        cache_hit=False,
                        fallback_used=False,
                        status="budget_blocked",
                        latency_ms=0,
                    )
                )
                await db.flush()
                raise BudgetExceededError("Workflow token or spending budget reached.")

        # 3. Route through providers with privacy policy, rate limit, retry & fallback
        schema_json = response_model.model_json_schema()
        last_error: Exception | None = None
        candidates = self._route_candidates(complexity_tier)

        for idx, (provider_name, model_name, timeout_s) in enumerate(candidates):
            adapter = self.adapters.get(provider_name)
            if adapter is None:
                continue

            rate_card = (
                await db.execute(
                    select(ProviderRateCard).where(
                        ProviderRateCard.provider == provider_name,
                        ProviderRateCard.model_name == model_name,
                    )
                )
            ).scalar_one_or_none()
            if no_training_only and rate_card and rate_card.allows_provider_training:
                continue

            # Pre-flight estimated cost check against rate card
            if wf is not None and rate_card is not None:
                est_cost = self._compute_cost(rate_card, est_in_tokens, 0, max_output_tokens_est)
                max_cost = float((wf.budget_policy or {}).get("max_cost_usd", self.settings.default_job_max_cost_usd))
                if (float(wf.spent_cost_usd) + est_cost) > max_cost:
                    raise BudgetExceededError("Pre-flight estimated cost exceeds job max_cost_usd.")

            if not self.rate_limiter.check_and_consume(
                f"{provider_name}:{organization_id}",
                self.settings.ai_provider_rpm_limit,
                self.settings.ai_provider_tpm_limit,
                est_total_tokens,
            ):
                last_error = GatewayUnavailableError(f"Rate limit exceeded for {provider_name}")
                continue

            for attempt in range(self.settings.ai_gateway_max_retries):
                try:
                    raw = await adapter.generate_json(
                        model_name=model_name,
                        system_prompt=system_prompt,
                        user_payload=canonical_payload,
                        schema_json=schema_json,
                        timeout_s=timeout_s,
                    )
                    try:
                        parsed = response_model.model_validate_json(raw.text)
                    except (ValidationError, ValueError) as val_err:
                        # 1x schema repair attempt
                        repair_payload = (
                            f"{canonical_payload}\n\nPrevious JSON failed schema validation: {val_err}. "
                            "Return ONLY valid JSON matching the required schema."
                        )
                        raw = await adapter.generate_json(
                            model_name=model_name,
                            system_prompt=system_prompt,
                            user_payload=repair_payload,
                            schema_json=schema_json,
                            timeout_s=timeout_s,
                        )
                        parsed = response_model.model_validate_json(raw.text)

                    actual_cost = self._compute_cost(
                        rate_card, raw.prompt_tokens, raw.cached_tokens, raw.completion_tokens
                    )
                    total_toks = raw.prompt_tokens + raw.completion_tokens

                    usage_row = ModelUsage(
                        organization_id=organization_id,
                        workflow_id=workflow_id,
                        agent_execution_id=agent_execution_id,
                        provider=raw.provider,
                        model_name=raw.model_name,
                        complexity_tier=complexity_tier,
                        request_hash=req_hash,
                        cache_hit=False,
                        fallback_used=idx > 0,
                        status="succeeded",
                        latency_ms=raw.latency_ms,
                    )
                    db.add(usage_row)
                    await db.flush()

                    db.add(
                        TokenConsumption(
                            model_usage_id=usage_row.id,
                            organization_id=organization_id,
                            workflow_id=workflow_id,
                            prompt_tokens=raw.prompt_tokens,
                            cached_tokens=raw.cached_tokens,
                            completion_tokens=raw.completion_tokens,
                            total_tokens=total_toks,
                        )
                    )
                    db.add(
                        CostRecord(
                            organization_id=organization_id,
                            workflow_id=workflow_id,
                            model_usage_id=usage_row.id,
                            cost_type="settlement",
                            estimated_cost_usd=actual_cost,
                            rate_card_verified_at=rate_card.verified_at if rate_card else None,
                            notes=f"{raw.provider}:{raw.model_name}",
                        )
                    )
                    if wf is not None:
                        wf.spent_tokens = int(wf.spent_tokens) + total_toks
                        wf.spent_cost_usd = float(wf.spent_cost_usd) + actual_cost
                    self._cache[req_hash] = parsed.model_dump_json()
                    await db.flush()
                    return parsed, {
                        "cache_hit": False,
                        "fallback_used": idx > 0,
                        "provider": raw.provider,
                        "model_name": raw.model_name,
                        "cost_usd": actual_cost,
                        "total_tokens": total_toks,
                    }
                except (httpx.HTTPStatusError, httpx.TimeoutException, ValidationError, ValueError, GatewayUnavailableError) as exc:
                    last_error = exc
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {400, 401, 403}:
                        break
                    await asyncio.sleep(min(0.2 * (2**attempt) + random.uniform(0, 0.05), 1.0))

        db.add(
            ModelUsage(
                organization_id=organization_id,
                workflow_id=workflow_id,
                agent_execution_id=agent_execution_id,
                provider=candidates[0][0] if candidates else "none",
                model_name=candidates[0][1] if candidates else complexity_tier,
                complexity_tier=complexity_tier,
                request_hash=req_hash,
                cache_hit=False,
                fallback_used=len(candidates) > 1,
                status="provider_error",
                latency_ms=0,
            )
        )
        await db.flush()
        raise GatewayUnavailableError(f"All Cloud AI providers failed: {last_error}")


_default_gateway: AIGateway | None = None


def get_ai_gateway() -> AIGateway:
    """Return shared AIGateway instance."""
    global _default_gateway
    if _default_gateway is None:
        _default_gateway = AIGateway()
    return _default_gateway


def set_ai_gateway(gateway: AIGateway | None) -> None:
    """Override shared AIGateway (used by tests)."""
    global _default_gateway
    _default_gateway = gateway
