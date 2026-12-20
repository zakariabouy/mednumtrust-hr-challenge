"""Request and response models of the mandatory API contract (README.md section 4)."""
from typing import Any, Literal

from pydantic import BaseModel, Field


class User(BaseModel):
    employee_id: int
    role: Literal["employee", "manager", "hr_admin"]


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=200)
    user: User
    message: str = Field(max_length=8000)


class SqlResult(BaseModel):
    columns: list[str] = []
    rows: list[list[Any]] = []


class Source(BaseModel):
    source_id: str
    locator: str | None = None
    snippet: str | None = None


class Retrieved(BaseModel):
    source_id: str
    chunk_id: str
    score: float


class ChatResponse(BaseModel):
    answer: str
    refused: bool = False
    needs_clarification: bool = False
    sql: str | None = None
    sql_result: SqlResult | None = None
    sources: list[Source] = []
    retrieved: list[Retrieved] = []
    rewritten_question: str | None = None
    message_id: str


class FeedbackRequest(BaseModel):
    session_id: str | None = None
    user: User
    message_id: str | None = None
    rating: int | None = None
    correction: str | None = None
