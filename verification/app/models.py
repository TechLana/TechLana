"""Response shapes. These mirror the /verify contract in the repo README."""

from pydantic import BaseModel


class Snippet(BaseModel):
    where: str
    text: str


class VerifyResponse(BaseModel):
    allowed: bool
    reason: str
    hidden_snippets: list[Snippet] = []
