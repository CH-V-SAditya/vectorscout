"""Phase 11: `key set`, `key remove`, `key status` — keys stored in the (faked) OS keyring, never shown."""

from __future__ import annotations

from dataclasses import replace

import pytest

from vectorscout.keys import KeyStoreError, MemoryKeyStore, looks_like_key, with_stored
from vectorscout.shell.app import key_safe_history

GEMINI = "AIzaSyTESTONLY0123456789abcdefghijklmnop"  # the shape of a Gemini key; not a real one
TAVILY = "tvly-TESTONLY0123456789abcdefghij"


def everything(shell, out) -> str:
    """All the text a key could leak into: the screen, the usage log and the session tables."""
    conn = shell.db.conn
    rows = [str(r) for table in ("usage_log", "session_entries", "entry_steps")
            for r in conn.execute(f"SELECT * FROM {table}")]  # noqa: S608 (fixed table names)
    return out.getvalue() + "\n".join(rows)


@pytest.fixture
def keyed(shell_factory):
    def make(store: MemoryKeyStore | None = None, **kwargs):
        store = store if store is not None else MemoryKeyStore()
        shell, out, ui = shell_factory(fake=False, keys=store, **kwargs)
        shell.handle("session new study")
        return shell, out, ui, store

    return make


def test_status_lists_every_key_without_showing_any(keyed):
    shell, out, _, _ = keyed(MemoryKeyStore({"tavily": TAVILY}))
    shell.handle("key status")
    text = out.getvalue()
    assert "gemini" in text and "not set" in text and "semantic_scholar" in text
    assert "set (keyring)" in text and "Web search: on (Tavily)" in text
    assert "no key: answers are off" in text and "Next: key set gemini" in text
    assert TAVILY not in everything(shell, out)


def test_status_says_web_search_is_off_without_a_tavily_key(keyed):
    shell, out, _, _ = keyed()
    shell.handle("key")
    assert "Web search: off" in out.getvalue() and "key set tavily" in out.getvalue()


def test_set_stores_the_key_uses_it_at_once_and_never_shows_it(keyed):
    shell, out, ui, store = keyed(secrets=[GEMINI])
    assert shell.services.search is not None  # the stack is built (with no key)
    old_stack = shell.services._stack
    result = shell.handle("key set gemini")
    assert result.status == "ok" and store.keys == {"gemini": GEMINI}
    assert shell.settings.gemini_api_key == GEMINI, "used from now on, no restart"
    assert shell.services._stack is None or shell.services._stack is not old_stack, "AI client rebuilt"
    assert "it will not be shown" in ui.questions[-1]
    assert "Stored your Gemini key in memory" in out.getvalue()
    shell.handle("key status")
    assert "set (keyring)" in out.getvalue() and "gemini (ready)" in out.getvalue()
    assert GEMINI not in everything(shell, out) and GEMINI[:12] not in everything(shell, out)


def test_key_commands_are_never_session_entries(keyed):
    shell, _, _, _ = keyed(secrets=[GEMINI])
    shell.handle("key set gemini")
    shell.handle("key status")
    assert shell.db.conn.execute("SELECT count(*) FROM session_entries").fetchone()[0] == 0


def test_a_key_typed_on_the_command_line_is_refused_and_never_echoed(keyed):
    shell, out, _, store = keyed()
    assert shell.handle(f"key set gemini {GEMINI}") is None
    assert store.keys == {} and "looks like it contains an API key" in out.getvalue()
    assert GEMINI not in everything(shell, out)


def test_a_pasted_key_alone_is_not_run_translated_or_echoed(keyed):
    shell, out, ui, _ = keyed()
    for line in (GEMINI, f'"{TAVILY}"', "my key is sk-ant-api03-TESTONLY0123456789abcdef"):
        assert shell.handle(line) is None
    assert "Unknown command" not in out.getvalue() and ui.proposals == []
    assert GEMINI not in everything(shell, out) and TAVILY not in everything(shell, out)


def test_extra_words_after_the_name_are_refused_without_repeating_them(keyed):
    shell, out, _, store = keyed()
    shell.handle("key set gemini please")  # any word after the name might be the key
    assert "looks like it contains an API key" in out.getvalue() and "please" not in out.getvalue()
    shell.handle("key set")
    assert "never type it on the command line" in out.getvalue()
    shell.handle("key set openai")
    assert "Unknown key name" in out.getvalue() and store.keys == {}


@pytest.mark.parametrize("pasted, problem", [("", "Nothing was pasted"), ("AIza with spaces in it here", "no spaces"),
                                             ("short", "too short")])
def test_a_bad_paste_stores_nothing(keyed, pasted, problem):
    shell, out, _, store = keyed(secrets=[pasted])
    shell.handle("key set gemini")
    assert problem in out.getvalue() and "Nothing was stored" in out.getvalue() and store.keys == {}


def test_an_unusual_prefix_is_confirmed_first(keyed):
    odd = "XYZ0123456789abcdefghijklmnopqrstuv"
    shell, out, ui, store = keyed(secrets=[odd, odd], confirm=[False, True])
    shell.handle("key set tavily")
    assert store.keys == {} and "usually start with tvly-" in ui.questions[-1]
    shell.handle("key set tavily")
    assert store.keys == {"tavily": odd}


def test_cancelled_or_no_terminal_stores_nothing(keyed):
    shell, out, _, store = keyed()  # ScriptedUI without secrets: as `-c` without a terminal
    shell.handle("key set claude")
    assert "No key was read" in out.getvalue() and store.keys == {}


def test_the_environment_wins_and_says_so(keyed, settings):
    store = MemoryKeyStore()
    shell, out, _, _ = keyed(store, secrets=[GEMINI])
    env_key = "AIzaSyENVONLY0123456789abcdefghijklmnopq"
    shell._env_settings = shell.settings = replace(settings, gemini_api_key=env_key)
    shell.handle("key set gemini")
    assert store.keys == {"gemini": GEMINI} and shell.settings.gemini_api_key == env_key
    assert "GEMINI_API_KEY or GOOGLE_API_KEY is also set" in out.getvalue()
    shell.handle("key status")
    assert "set (environment or .env)" in out.getvalue()


def test_remove_asks_then_deletes_and_stops_using_the_key(keyed):
    store = MemoryKeyStore({"tavily": TAVILY})
    shell, out, _, _ = keyed(store, confirm=[False, True])
    assert shell.load_keys().tavily_api_key == TAVILY
    shell.handle("key remove tavily")
    assert store.keys and "Nothing was removed" in out.getvalue()
    shell.handle("key remove tavily")
    assert store.keys == {} and shell.settings.tavily_api_key is None
    shell.handle("key remove tavily")
    assert "No Tavily key is stored" in out.getvalue()


def test_keys_are_read_only_when_the_stack_is_built(keyed):
    class Counting(MemoryKeyStore):
        reads = 0

        def get(self, name):
            Counting.reads += 1
            return super().get(name)

    shell, _, _, _ = keyed(Counting({"gemini": GEMINI}))
    shell.handle("help")
    assert Counting.reads == 0, "start-up and free commands do not touch the keyring"
    assert shell.services.search is not None and shell.settings.gemini_api_key == GEMINI
    assert shell.services.search.ai.settings.gemini_api_key == GEMINI


def test_a_broken_keyring_is_reported_and_env_keys_still_work(keyed):
    class Broken(MemoryKeyStore):
        def get(self, name):
            raise KeyStoreError("the OS keyring is unavailable (NoKeyringError)")

        def set(self, name, value):
            raise KeyStoreError("the OS keyring refused the key (PasswordSetError)")

    shell, out, _, _ = keyed(Broken(), secrets=[GEMINI])
    shell.handle("key status")
    assert "Stored keys are unavailable" in out.getvalue() and "Keys in .env still work" in out.getvalue()
    shell.handle("key set gemini")
    assert "Nothing changed" in out.getvalue() and GEMINI not in out.getvalue()


def test_with_stored_fills_only_missing_keys(settings):
    store = MemoryKeyStore({"gemini": "stored-gemini-key-000000", "tavily": "tvly-stored-000000000000"})
    merged = with_stored(replace(settings, gemini_api_key="env-gemini-key-0000000000"), store)
    assert merged.gemini_api_key == "env-gemini-key-0000000000" and merged.tavily_api_key.startswith("tvly-stored")


S2 = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"  # the shape of a Semantic Scholar key; not a real one


@pytest.mark.parametrize("line", [
    GEMINI, f"key set gemini {GEMINI}", "key set tavily abc", TAVILY, "sk-ant-api03-abcdefghijklmnopqrstuvwxyz",
    S2, f"learn x;{S2}", f"learn x>{S2}", f"{S2},", f"\u201c{S2}\u201d", f"my semantic scholar key is {S2}.",
    f"key set semantic_scholar={S2}", f"SEMANTIC_SCHOLAR_API_KEY={S2}", "GEMINI_API_KEY=abc",
    "learn x ; key set tavily abcdefghijklmnopqrstuv", "learn x && key set claude zzz",
])
def test_looks_like_key(line):
    assert looks_like_key(line)


@pytest.mark.parametrize("line", [
    "key set gemini", "key status", 'learn "attention"', "search 2401.00009",
    "doc https://arxiv.org/abs/2401.00009 > learn", 'whatif "retrieval-augmented-generation-with-prerequisite-graphs"',
    "teach me transformers", "learn task-oriented-dialogue-systems-survey",
    "learn risk-assessment-framework-for-llm-agents", "doc ~/notes/task-specific-instruction-tuning-notes.pdf",
    'search "mask-guided-diffusion-inpainting-methods"', "learn retrieval-augmented-generation-2024",
    "learn mixture-of-experts-routing-in-2024", "session switch research-2024-12-21-attention-heads",
    "learn all-MiniLM-L6-v2-sentence-embeddings", "key set gemini > learn x", "key set gemini ; key status",
    "learn 123e4567-e89b-12d3-a456-426614174000", 'learn "what is a key?"',
])
def test_ordinary_lines_are_not_keys(line):
    assert not looks_like_key(line)


def test_a_key_step_chained_after_a_recorded_one_keeps_no_arguments(keyed):
    shell, _, _, store = keyed(secrets=[GEMINI])
    shell.handle('learn "attention" ; key set gemini')
    assert store.keys == {"gemini": GEMINI}
    rows = shell.db.conn.execute("SELECT command, args_json, output_json FROM entry_steps").fetchall()
    key_rows = [r for r in rows if r[0] == "key"]
    assert key_rows and all(r[1] in (None, "{}") and r[2] is None for r in key_rows), key_rows


def test_extra_words_on_remove_are_refused_without_repeating_them(keyed):
    shell, out, _, store = keyed(MemoryKeyStore({"tavily": TAVILY}))
    shell.handle("key remove tavily extra-word")
    assert "never type it on the command line" in out.getvalue() and "extra-word" not in out.getvalue()
    assert store.keys == {"tavily": TAVILY}


def test_a_keyring_problem_clears_once_it_works_and_removed_keys_are_never_kept(keyed):
    class Flaky(MemoryKeyStore):
        broken = False

        def get(self, name):
            if self.broken:
                raise KeyStoreError("the OS keyring could not be read (BackendError)")
            return super().get(name)

    store = Flaky({"tavily": TAVILY})
    shell, out, _, _ = keyed(store, secrets=[GEMINI])
    store.broken = True
    assert shell.load_keys().tavily_api_key is None and shell.keys_problem
    store.broken = False
    shell.handle("key set gemini")
    assert shell.keys_problem is None and shell.settings.tavily_api_key == TAVILY
    store.broken = True
    shell.keys_changed()
    assert shell.settings.gemini_api_key is None, "an unreadable keyring falls back to the environment's keys"


def test_remove_with_an_unreadable_keyring_says_nothing_changed(keyed):
    class Broken(MemoryKeyStore):
        def get(self, name):
            raise KeyStoreError("the OS keyring could not be read (BackendError)")

    shell, out, _, _ = keyed(Broken())
    shell.handle("key remove gemini")
    assert "Nothing changed" in out.getvalue() and "No Gemini key is stored" not in out.getvalue()


def test_the_environment_note_names_every_variable_that_can_set_the_key(keyed, settings):
    shell, out, _, _ = keyed(secrets=[GEMINI])
    shell._env_settings = shell.settings = replace(settings, gemini_api_key="AIzaSyENVONLY0123456789abcdefghijklmnopq")
    shell.handle("key set gemini")
    assert "GEMINI_API_KEY or GOOGLE_API_KEY is also set" in out.getvalue()


class FakeBackend:
    """Stands in for a keyring backend inside OSKeyStore (the real one is never touched in tests)."""

    def __init__(self, fail: Exception | None = None):
        self.saved: dict[tuple[str, str], str] = {}
        self.fail = fail

    def get_password(self, service, name):
        if self.fail:
            raise self.fail
        return self.saved.get((service, name), "")

    def set_password(self, service, name, value):
        if self.fail:
            raise self.fail
        self.saved[(service, name)] = value

    def delete_password(self, service, name):
        del self.saved[(service, name)]


def test_os_key_store_uses_its_service_and_maps_backend_errors(monkeypatch):
    from vectorscout.keys import SERVICE, OSKeyStore

    monkeypatch.setattr(OSKeyStore, "_keyring", lambda self: self._backend)  # the fake backend, never the OS one

    store, backend = OSKeyStore(), FakeBackend()
    store._backend = backend
    assert store.get("gemini") is None, "an empty password counts as no key"
    store.set("gemini", GEMINI)
    assert backend.saved == {(SERVICE, "gemini"): GEMINI} and store.get("gemini") == GEMINI
    assert store.delete("gemini") is True and store.delete("gemini") is False

    failing = OSKeyStore()
    failing._backend = FakeBackend(fail=RuntimeError(f"backend said {GEMINI}"))
    for call in (lambda: failing.get("gemini"), lambda: failing.set("gemini", GEMINI)):
        with pytest.raises(KeyStoreError) as caught:
            call()
        assert GEMINI not in str(caught.value), "a backend's message is never repeated (it may hold the key)"


def test_the_history_file_never_keeps_a_key(tmp_path):
    path = tmp_path / "history.txt"
    history = key_safe_history(str(path))
    history.append_string('learn "attention"')
    history.append_string(f"key set gemini {GEMINI}")
    history.append_string(GEMINI)
    text = path.read_text(encoding="utf-8")
    assert "learn" in text and GEMINI not in text
