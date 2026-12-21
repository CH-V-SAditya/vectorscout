"""`key set <name>`, `key remove <name>`, `key status` (PLAN.md Phase 11; docs/API_FLOW.md §6.10).

A key is asked for without echo and stored in the OS keyring; it is never printed, logged or recorded (`key` is
never recorded in a session, and a line that looks like a key is refused before it is parsed).
"""

from __future__ import annotations

from vectorscout.commands.context import CommandContext, CommandError
from vectorscout.keys import KEYS, KeyInfo, KeyStoreError, check_key, key_info, unusual_prefix
from vectorscout.rendering.model import Note, Output, Table

NAMES = ", ".join(KEYS)
STATES = {"environment": "set (environment or .env)", "keyring": "set (keyring)", None: "not set"}


def cmd_key(ctx: CommandContext) -> Output:
    keys = ctx.services.keys
    if keys is None:
        raise CommandError("Keys cannot be managed in this run.")
    sub, rest = ctx.args.subcommand, ctx.args.rest.strip()
    if sub in (None, "status"):
        if rest:
            raise CommandError("Usage: key status")
        return _status(keys)
    info = _info(sub, rest)
    try:
        return _set(ctx, keys, info) if sub == "set" else _remove(ctx, keys, info)
    except KeyStoreError as exc:
        raise CommandError(f"Nothing changed: {exc}. A key in .env still works.") from None


def _info(sub: str, rest: str) -> KeyInfo:
    words = rest.split()
    if len(words) != 1:
        # never repeat what was typed: it may be the key itself
        raise CommandError(f"Usage: key {sub} <name>, where the name is one of: {NAMES}. Paste the key only "
                           "when asked; never type it on the command line.")
    info = key_info(words[0])
    if info is None:
        raise CommandError(f"Unknown key name. Use one of: {NAMES}.")
    return info


def _set(ctx: CommandContext, keys, info: KeyInfo) -> Output:
    ui = ctx.services.ui
    value = ui.secret(f"Paste your {info.label} key (it will not be shown), then press Enter: ")
    if value is None:
        raise CommandError("No key was read (cancelled, or no terminal to type it in). Nothing was stored.")
    problem = check_key(value)
    if problem:
        raise CommandError(f"{problem}. Nothing was stored.")
    if unusual_prefix(info, value) and not ui.confirm(
            f"{info.label} keys usually start with {info.prefix}. Store this one anyway?"):
        return _message(f"Nothing was stored. Run `key set {info.name}` to try again.", "key status")
    keys.store(info.name, value)
    out = _message(f"Stored your {info.label} key in {keys.where}. It is used from now on.", "key status")
    if keys.sources()[info.name] == "environment":
        out.blocks.append(Note(f"{_env_names(info)} is also set in the environment or .env, and that value is used "
                               "while it is there. Remove it there to use the stored key.", "warning"))
    return out


def _remove(ctx: CommandContext, keys, info: KeyInfo) -> Output:
    source = keys.sources()[info.name]
    if source != "keyring" and not _stored(keys, info):
        text = f"No {info.label} key is stored in {keys.where}."
        if source == "environment":
            text += f" The one in use comes from {_env_names(info)} (environment or .env); remove it there."
        return _message(text, "key status")
    if not ctx.services.ui.confirm(f"Remove your stored {info.label} key?"):
        return _message("Nothing was removed.", "key status")
    keys.remove(info.name)
    out = _message(f"Removed your {info.label} key from {keys.where}.", "key status")
    if keys.sources()[info.name] == "environment":
        out.blocks.append(Note(f"{_env_names(info)} is still set in the environment or .env, so a key is still used.",
                               "warning"))
    return out


def _stored(keys, info: KeyInfo) -> bool:
    """A key in the keyring even though the environment's wins (sources() reports 'environment').

    A keyring that cannot be read raises KeyStoreError ("Nothing changed: …"), never "no key is stored"."""
    return keys.has_stored(info.name)


def _env_names(info: KeyInfo) -> str:
    return " or ".join(info.env)


def _status(keys) -> Output:
    sources = keys.sources()
    settings = keys.settings()
    out = Output(command="key", title="API keys", sets_context=False)
    out.blocks.append(Table(["Key", "State", "Used for"],
                            [[k.name, STATES[sources[k.name]], k.used_for] for k in KEYS.values()]))
    provider = settings.ai_provider
    ready = settings.has_api_key or provider == "claude"
    lines = [f"AI provider: {provider} ({'ready' if ready else 'no key: answers are off'})",
             "Web search: " + ("on (Tavily)" if settings.tavily_api_key else
                               "off. Concept research uses structure, the model and Wikipedia; "
                               "`key set tavily` turns it on (free tier: 1,000 searches a month)"),
             "Semantic Scholar: " + ("your own rate limit" if settings.semantic_scholar_api_key else
                                     "the shared public pool, which often turns requests away")]
    out.blocks += [Note(line) for line in lines]
    if keys.problem:
        out.blocks.append(Note(keys.problem, "warning"))
    out.blocks.append(Note("Keys are never shown. A key in the environment or .env wins over a stored one."))
    out.suggestions = ["key set gemini"] if not ready else ["key set tavily"] if not settings.tavily_api_key else []
    return out


def _message(text: str, suggestion: str) -> Output:
    out = Output(command="key", title=None, sets_context=False)
    out.blocks.append(Note(text))
    out.suggestions = [suggestion]
    return out


HANDLERS = {"key": cmd_key}
