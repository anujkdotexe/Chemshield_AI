"""
ChemShield AI: message formats for requests from other agents.

This is a small interface of our own. It is not the official A2A protocol.
"""

import time
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.agentic import TOOLS


class A2AEventType(str, Enum):
    """Lifecycle event types emitted across agent-to-agent sessions."""
    SESSION_INITIALIZED = "session_initialized"
    TOOL_CALL_EXECUTED = "tool_call_executed"
    VERDICT_REACHED = "verdict_reached"
    EVALUATION_COMPLETED = "evaluation_completed"


class A2AMessageEnvelope(BaseModel):
    """Standardized envelope wrapping inter-agent messages."""
    message_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    conversation_id: str
    sender_role: str
    recipient_role: str
    event_type: A2AEventType
    timestamp_ms: int = Field(default_factory=lambda: int(time.time() * 1000))
    payload: dict[str, Any] = Field(default_factory=dict)
    handoff_metadata: dict[str, Any] = Field(default_factory=dict)


class A2AAgentCard(BaseModel):
    """Agent discovery card advertising capabilities and endpoints."""
    agent_id: str = "chemshield-ai"
    name: str = "ChemShield AI"
    version: str = "2.0.0"
    description: str = "Checks a chemical mix for safety problems and drafts a 16 section safety data sheet."
    supported_jurisdictions: list[str] = Field(default_factory=lambda: ["US", "EU", "JP", "CA", "GB"])
    supported_intents: list[str] = Field(default_factory=lambda: ["audit", "sds", "full", "audit_and_sds"])
    input_schema: dict[str, Any] = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "user_input": {"type": "string", "description": "Formulation recipe or raw notes", "maxLength": 2000},
                "intent": {"type": "string", "enum": ["audit", "sds", "full", "audit_and_sds"]},
                "region": {"type": "string", "default": "US"},
                "language": {"type": "string", "default": "en"},
            },
            "required": ["user_input"],
        }
    )
    tools: list[str] = Field(default_factory=lambda: list(TOOLS))


class A2ARequest(BaseModel):
    """External request sent to the A2A endpoint."""
    conversation_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8], max_length=64)
    user_input: str = Field(min_length=1, max_length=2000)
    intent: Literal["audit", "sds", "full", "audit_and_sds"] = "audit"
    region: str = Field(default="US", max_length=32)
    language: str = Field(default="en", max_length=32)


class A2AResponse(BaseModel):
    """A2A protocol execution response."""
    conversation_id: str
    status: str
    verdict: str
    summary: str
    artifacts: dict[str, Any] = Field(default_factory=dict)
    lifecycle_events: list[A2AMessageEnvelope] = Field(default_factory=list)
