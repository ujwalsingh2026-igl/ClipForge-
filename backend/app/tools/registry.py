"""Controlled Agent Tool Registry with Pydantic validation, agent allow-lists, and audit logging."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import hashlib
import json
import time
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agentic import ToolExecution, WorkflowExecution


class ToolPermissionDenied(PermissionError):
    """Raised when an agent attempts to invoke a disallowed or forbidden tool."""


class ToolValidationError(ValueError):
    """Raised when tool arguments fail strict Pydantic validation."""


@dataclass(frozen=True)
class ToolContext:
    """Server-controlled execution context injected by the Orchestrator (never from LLM)."""

    organization_id: str
    workflow_id: str
    agent_key: str
    agent_execution_id: str
    user_id: str


@dataclass(frozen=True)
class RegisteredTool:
    tool_id: str
    allowed_agents: frozenset[str]
    input_schema: type[BaseModel]
    handler: Callable[[AsyncSession, ToolContext, BaseModel], Awaitable[dict[str, Any]]]


# Explicitly forbidden capability prefixes — never registerable by agents
FORBIDDEN_TOOL_PREFIXES = (
    "tool.approvals.",
    "tool.publish.",
    "tool.social.",
    "tool.shell.",
    "tool.sql.",
)


class StrictToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolRegistry:
    """Centralized Tool Registry enforcing allow-lists, org scoping, idempotency, and audit."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        *,
        tool_id: str,
        allowed_agents: set[str] | frozenset[str],
        input_schema: type[BaseModel],
        handler: Callable[[AsyncSession, ToolContext, BaseModel], Awaitable[dict[str, Any]]],
    ) -> None:
        if any(tool_id.startswith(prefix) for prefix in FORBIDDEN_TOOL_PREFIXES):
            raise ValueError(f"Tool '{tool_id}' violates hard negative security boundary.")
        self._tools[tool_id] = RegisteredTool(
            tool_id=tool_id,
            allowed_agents=frozenset(allowed_agents),
            input_schema=input_schema,
            handler=handler,
        )

    def list_tools_for_agent(self, agent_key: str) -> list[str]:
        return sorted(t.tool_id for t in self._tools.values() if agent_key in t.allowed_agents)

    async def invoke(
        self,
        db: AsyncSession,
        *,
        ctx: ToolContext,
        tool_id: str,
        raw_args: dict[str, Any],
        step_key: str = "step",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        canonical = json.dumps(raw_args, sort_keys=True, separators=(",", ":"))
        args_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        idem_key = hashlib.sha256(
            f"{ctx.workflow_id}:{step_key}:{ctx.agent_key}:{tool_id}:{args_hash}".encode("utf-8")
        ).hexdigest()

        # Check workflow cancellation & tool-call budget
        wf = (
            await db.execute(select(WorkflowExecution).where(WorkflowExecution.id == ctx.workflow_id))
        ).scalar_one_or_none()
        if wf is not None:
            if wf.cancel_requested:
                raise RuntimeError("Workflow cancellation requested; tool invocation halted.")
            max_calls = int((wf.budget_policy or {}).get("max_tool_calls", 120))
            if wf.tool_calls_used >= max_calls:
                raise RuntimeError("Workflow max_tool_calls budget exceeded.")

        tool = self._tools.get(tool_id)
        if tool is None or ctx.agent_key not in tool.allowed_agents:
            db.add(
                ToolExecution(
                    organization_id=ctx.organization_id,
                    workflow_id=ctx.workflow_id,
                    agent_execution_id=ctx.agent_execution_id,
                    tool_id=tool_id,
                    idempotency_key=idem_key,
                    permission_granted=False,
                    args_hash=args_hash,
                    status="denied",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error_code="tool_permission_denied",
                )
            )
            await db.flush()
            raise ToolPermissionDenied(f"Agent '{ctx.agent_key}' is not permitted to invoke '{tool_id}'.")

        try:
            validated = tool.input_schema.model_validate(raw_args)
        except ValidationError as exc:
            db.add(
                ToolExecution(
                    organization_id=ctx.organization_id,
                    workflow_id=ctx.workflow_id,
                    agent_execution_id=ctx.agent_execution_id,
                    tool_id=tool_id,
                    idempotency_key=idem_key,
                    permission_granted=True,
                    args_hash=args_hash,
                    status="validation_error",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error_code="validation_error",
                )
            )
            await db.flush()
            raise ToolValidationError(f"Invalid arguments for '{tool_id}': {exc}") from exc

        try:
            result = await tool.handler(db, ctx, validated)
            if wf is not None:
                wf.tool_calls_used += 1
            db.add(
                ToolExecution(
                    organization_id=ctx.organization_id,
                    workflow_id=ctx.workflow_id,
                    agent_execution_id=ctx.agent_execution_id,
                    tool_id=tool_id,
                    idempotency_key=idem_key,
                    permission_granted=True,
                    args_hash=args_hash,
                    status="succeeded",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
            )
            await db.flush()
            return result
        except Exception as exc:
            db.add(
                ToolExecution(
                    organization_id=ctx.organization_id,
                    workflow_id=ctx.workflow_id,
                    agent_execution_id=ctx.agent_execution_id,
                    tool_id=tool_id,
                    idempotency_key=idem_key,
                    permission_granted=True,
                    args_hash=args_hash,
                    status="failed",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error_code=type(exc).__name__,
                )
            )
            await db.flush()
            raise
