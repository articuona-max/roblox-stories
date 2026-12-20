"""Exception hierarchy for the fetch layer.

Retryable errors are transient (network flake, rate limit) and safe to repeat.
Permanent errors mean the request itself is wrong, so retrying only wastes time.
"""

from __future__ import annotations


class FetchError(Exception):
    """Base class for every failure raised by a fetch source."""


class InvalidRequest(FetchError):
    """The caller handed over something the source cannot handle."""


class PermanentFetchError(FetchError):
    """The remote refused in a way another attempt will not fix."""


class RetryableFetchError(FetchError):
    """Transient failure that deserves another attempt."""


class RetryExhausted(FetchError):
    """Every attempt failed; carries the last underlying error."""


class TranscriptUnavailable(FetchError):
    """The video exists but exposes no usable captions."""


class ValidationError(FetchError):
    """The parsed payload does not satisfy the source contract."""
