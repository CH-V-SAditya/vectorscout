"""Errors shared by the AI client and its provider backends."""

from __future__ import annotations


class AIUnavailable(Exception):
    """No usable credentials: AI-backed commands cannot run (free commands still work)."""


class AIError(Exception):
    """The call failed or the reply could not be used; the message is shown to the user.

    `detail` holds what went wrong for logs and tests; it may quote the rejected
    answer, so it is never shown (a withheld answer must not leak through an error).
    """

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail
