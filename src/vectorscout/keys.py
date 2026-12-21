"""API keys kept in the OS keyring (`key set`, `key remove`, `key status`; PLAN.md Phase 11).

A key in the environment (or a `.env` file) wins over the keyring, so a development setup keeps working.
Keys are never printed, logged or recorded: only whether one is set, and where it comes from.

The keyring is read when the AI and fetch stack is built (in the background while the user types), not at
start-up: loading a keyring backend takes about half a second.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, replace
from typing import Protocol

from vectorscout.config import Settings

SERVICE = "vectorscout"


@dataclass(frozen=True)
class KeyInfo:
    name: str  # the name typed in `key set <name>`
    field: str  # the Settings field it fills
    env: tuple[str, ...]  # environment variables that override the keyring
    label: str
    used_for: str
    prefix: str | None = None  # how this provider's keys usually start (a hint, not a rule)


KEYS: dict[str, KeyInfo] = {k.name: k for k in (
    KeyInfo("gemini", "gemini_api_key", ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "Gemini", "AI answers (default)",
            "AIza"),
    KeyInfo("claude", "anthropic_api_key", ("ANTHROPIC_API_KEY",), "Claude", "AI answers (optional)", "sk-ant-"),
    KeyInfo("tavily", "tavily_api_key", ("TAVILY_API_KEY",), "Tavily", "web search", "tvly-"),
    KeyInfo("semantic_scholar", "semantic_scholar_api_key", ("SEMANTIC_SCHOLAR_API_KEY",), "Semantic Scholar",
            "paper search with your own rate limit"),
)}
ALIASES = {"google": "gemini", "anthropic": "claude", "s2": "semantic_scholar", "semantic-scholar": "semantic_scholar",
           "semanticscholar": "semantic_scholar"}


def key_info(name: str) -> KeyInfo | None:
    name = name.strip().lower()
    return KEYS.get(ALIASES.get(name, name))


class KeyStoreError(Exception):
    """The OS keyring cannot be used (none installed, locked, or refused)."""


class KeyStore(Protocol):
    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> bool: ...

    @property
    def where(self) -> str: ...


class OSKeyStore:
    """The OS keyring: Windows Credential Manager, macOS Keychain, or the Secret Service on Linux."""

    def __init__(self) -> None:
        self._backend = None

    @property
    def where(self) -> str:
        return {"win32": "Windows Credential Manager", "darwin": "macOS Keychain"}.get(sys.platform, "your keyring")

    def _keyring(self):
        if self._backend is None:
            try:
                if sys.platform == "win32":  # the direct backend: keyring's discovery takes ~2 s
                    from keyring.backends.Windows import WinVaultKeyring

                    self._backend = WinVaultKeyring()
                elif sys.platform == "darwin":
                    from keyring.backends.macOS import Keyring

                    self._backend = Keyring()
                else:
                    import keyring

                    self._backend = keyring.get_keyring()
            except Exception as exc:  # no backend, a missing system library...
                raise KeyStoreError(f"the OS keyring is unavailable ({type(exc).__name__})") from None
        return self._backend

    def get(self, name: str) -> str | None:
        try:
            return self._keyring().get_password(SERVICE, name) or None
        except KeyStoreError:
            raise
        except Exception as exc:
            raise KeyStoreError(f"the OS keyring could not be read ({type(exc).__name__})") from None

    def set(self, name: str, value: str) -> None:
        try:
            self._keyring().set_password(SERVICE, name, value)
        except KeyStoreError:
            raise
        except Exception as exc:
            raise KeyStoreError(f"the OS keyring refused the key ({type(exc).__name__})") from None

    def delete(self, name: str) -> bool:
        if self.get(name) is None:
            return False
        try:
            self._keyring().delete_password(SERVICE, name)
        except Exception as exc:
            raise KeyStoreError(f"the OS keyring could not remove the key ({type(exc).__name__})") from None
        return True


class MemoryKeyStore:
    """Keys in memory only (tests)."""

    where = "memory"

    def __init__(self, keys: dict[str, str] | None = None) -> None:
        self.keys = dict(keys or {})

    def get(self, name: str) -> str | None:
        return self.keys.get(name)

    def set(self, name: str, value: str) -> None:
        self.keys[name] = value

    def delete(self, name: str) -> bool:
        return self.keys.pop(name, None) is not None


def from_environment(settings: Settings) -> set[str]:
    """Names whose key the environment (or `.env`) already sets: those settings were loaded from it."""
    return {k.name for k in KEYS.values() if getattr(settings, k.field)}


def with_stored(settings: Settings, store: KeyStore) -> Settings:
    """`settings` (from the environment) with each missing key filled from the keyring."""
    stored = {k.field: store.get(k.name) for k in KEYS.values() if not getattr(settings, k.field)}
    return replace(settings, **{f: v for f, v in stored.items() if v})


def check_key(value: str) -> str | None:
    """Why `value` cannot be a key (None when it can)."""
    if not value:
        return "Nothing was pasted"
    if any(ch.isspace() for ch in value):
        return "A key has no spaces or line breaks"
    if not 16 <= len(value) <= 256:
        return "That is too short or too long to be an API key"
    return None


def unusual_prefix(info: KeyInfo, value: str) -> bool:
    return info.prefix is not None and not value.startswith(info.prefix)


_EDGE = r"(?<![A-Za-z0-9_\-])"  # a key starts a word: "task-…" or "risk-…" never match "sk-"
_KNOWN = re.compile(_EDGE + r"(?:AIza[0-9A-Za-z_\-]{30,}|sk-ant-[\w\-]{20,}|tvly-[\w\-]{20,}|sk-[A-Za-z0-9_\-]{30,})")
_RUN = re.compile(r"[A-Za-z0-9_\-]{20,}")  # runs split on anything else: quotes, dots, =, ;, >, brackets
_SET_WITH_VALUE = re.compile(r"(?:^|[;&>])\s*key\s+set\s+\S+\s+[^\s;&>]", re.IGNORECASE)
_ASSIGNMENT = re.compile(r"\b[A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET)\s*[=:]\s*\S", re.IGNORECASE)


def _random(run: str) -> bool:
    """A long run that reads like a generated secret: one unbroken piece of 20+ characters mixing letters and
    digits (a slug such as `mixture-of-experts-2024` or a model name breaks into short pieces)."""
    return any(len(piece) >= 20 and any(c.isdigit() for c in piece) and any(c.isalpha() for c in piece)
               for piece in re.split(r"[-_]", run))


def looks_like_key(text: str) -> bool:
    """True when a typed line seems to contain a secret: a provider's key, a long random token, a value after
    `key set <name>` (anywhere in a chain), or a pasted `SOME_API_KEY=value` line."""
    if _KNOWN.search(text) or _SET_WITH_VALUE.search(text) or _ASSIGNMENT.search(text):
        return True
    return any(_random(run) for run in _RUN.findall(text))
