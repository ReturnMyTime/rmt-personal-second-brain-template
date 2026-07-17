"""Immutable records shared by repository verification modules."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    category: str
    path: str
    source: str


@dataclass(frozen=True)
class Payload:
    path: str
    source: str
    data: bytes
    mode: str
