"""Concrete fetch sources and their shared contract."""

from .interface import ScriptSource, Transaction, TransactionLog

__all__ = ["ScriptSource", "Transaction", "TransactionLog", "Youtube"]


def __getattr__(name: str):
    # Lazy so `python -m scripts.fetch.scripts.youtube` does not import twice.
    if name == "Youtube":
        from .youtube import Youtube

        return Youtube
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
