"""Abstract source contract plus transaction bookkeeping.

Every call a source makes to the outside world is wrapped in a Transaction.
The log counts attempts, responses, retries and outcomes so a failed run can be
explained without digging through logs.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ScriptSource(ABC):
    """Contract a transcript source has to satisfy."""

    @abstractmethod
    def fetch(self, url: str) -> dict[str, Any]:
        """Resolve metadata for ``url`` without downloading media."""

    @abstractmethod
    def script(self, url: str) -> dict[str, Any]:
        """Return the transcript for ``url`` as validated cue data."""

    @abstractmethod
    def validate(self, data: dict[str, Any]) -> bool:
        """Return True when ``data`` matches this source's contract."""

    def fetch_and_script(self, url: str) -> dict[str, Any]:
        """Metadata plus transcript; sources sharing a round-trip override it."""
        self.fetch(url)
        return self.script(url)


@dataclass
class Transaction:
    """One logical operation (fetch, caption download, ...) and its attempts."""

    id: int
    operation: str
    target: str
    attempts: int = 0
    status: str = "pending"
    error: str | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    responses: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return (self.finished_at or time.time()) - self.started_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "operation": self.operation,
            "target": self.target,
            "attempts": self.attempts,
            "status": self.status,
            "error": self.error,
            "duration": round(self.duration, 3),
            "responses": list(self.responses),
            "events": list(self.events),
        }


class TransactionLog:
    """Thread-safe registry of transactions and their response counters."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_id = 1
        self._items: list[Transaction] = []

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)

    def begin(self, operation: str, target: str) -> Transaction:
        with self._lock:
            transaction = Transaction(self._next_id, operation, target)
            self._next_id += 1
            self._items.append(transaction)
            return transaction

    def event(
        self,
        transaction: Transaction,
        attempt: int,
        outcome: str,
        error: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._lock:
            transaction.attempts = max(transaction.attempts, attempt)
            transaction.events.append(
                {
                    "attempt": attempt,
                    "outcome": outcome,
                    "error": error,
                    "at": time.time(),
                    "detail": detail or {},
                }
            )

    def finish(self, transaction: Transaction, status: str, error: str | None = None) -> None:
        with self._lock:
            transaction.status = status
            transaction.error = error
            transaction.finished_at = time.time()

    @property
    def items(self) -> list[Transaction]:
        with self._lock:
            return list(self._items)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            items = list(self._items)

        by_operation: dict[str, dict[str, int]] = {}
        totals = {
            "transactions": len(items),
            "succeeded": 0,
            "failed": 0,
            "pending": 0,
            "attempts": 0,
            "retries": 0,
            "responses": 0,
        }
        for transaction in items:
            totals["attempts"] += transaction.attempts
            totals["retries"] += sum(1 for e in transaction.events if e["outcome"] == "retry")
            totals["responses"] += len(transaction.responses)
            if transaction.status == "success":
                totals["succeeded"] += 1
            elif transaction.status == "failed":
                totals["failed"] += 1
            else:
                totals["pending"] += 1

            bucket = by_operation.setdefault(
                transaction.operation,
                {"transactions": 0, "succeeded": 0, "failed": 0, "retries": 0},
            )
            bucket["transactions"] += 1
            bucket["retries"] += sum(1 for e in transaction.events if e["outcome"] == "retry")
            if transaction.status == "success":
                bucket["succeeded"] += 1
            elif transaction.status == "failed":
                bucket["failed"] += 1

        totals["by_operation"] = by_operation
        return totals

    def to_dict(self) -> dict[str, Any]:
        return {"stats": self.stats(), "transactions": [t.to_dict() for t in self.items]}
