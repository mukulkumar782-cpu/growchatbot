"""Pydantic request/response contracts for the chat API.

These models are the stable interface between the backend and the frontend.
Phase 0 only defines them; the chat routes are wired in Phase 5.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

ResponseType = Literal["answer", "refusal", "no_answer", "error"]
GuardrailVerdict = Literal["allow", "pii", "advice", "performance"]


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: Optional[str] = Field(default=None, max_length=128)


class Citation(BaseModel):
    title: str
    url: str


class ChunkTrace(BaseModel):
    section: str
    distance: float
    source_url: str


class Timings(BaseModel):
    guardrail: int = 0
    retrieval: int = 0
    generation: int = 0
    validation: int = 0


class Trace(BaseModel):
    guardrail: GuardrailVerdict = "allow"
    scheme_filter: Optional[str] = None
    chunks: list[ChunkTrace] = Field(default_factory=list)
    timings_ms: Timings = Field(default_factory=Timings)


class ChatResponse(BaseModel):
    id: str
    type: ResponseType
    answer: str
    citation: Optional[Citation] = None
    last_updated: Optional[str] = None
    reason: Optional[str] = None
    trace: Optional[Trace] = None


class SourceEntry(BaseModel):
    slug: str
    title: str
    scheme_name: str
    page_type: str
    url: str


class SourcesResponse(BaseModel):
    sources: list[SourceEntry]


class ExamplesResponse(BaseModel):
    questions: list[str]


class HealthResponse(BaseModel):
    status: str
    collection_count: int
