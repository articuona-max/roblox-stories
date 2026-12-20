"""Wraps the Youtube fetch source for the API."""

from __future__ import annotations

from typing import Any

from scripts.fetch.scripts.youtube import Youtube


class TranscriptService:
    def __init__(
        self,
        *,
        retries: int = 3,
        languages: tuple[str, ...] | list[str] = ("en",),
        prefer_manual: bool = True,
    ) -> None:
        self.retries = retries
        self.languages = tuple(languages)
        self.prefer_manual = prefer_manual

    def fetch(self, url: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return ``(transcript, transaction_report)`` for ``url``."""
        source = Youtube(
            retries=self.retries,
            languages=self.languages,
            prefer_manual=self.prefer_manual,
        )
        data = source.script(url)
        return data, source.transactions.to_dict()
