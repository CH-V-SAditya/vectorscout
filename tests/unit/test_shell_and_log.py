import pytest

from vectorscout.config import load_settings
from vectorscout.shell.banner import BANNER_WIDTH, render_banner

from conftest import make_console


def test_one_shot_exit_codes(shell_factory):
    shell, _, _ = shell_factory()
    assert shell.run_once("help") == 0
    shell, _, _ = shell_factory(planned=True)
    assert shell.run_once("roadmap status") == 1, "a planned command fails"
    shell, _, _ = shell_factory()
    assert shell.run_once("exit") == 0


def test_prompt_shows_path_and_session(shell_factory):
    shell, _, _ = shell_factory()
    assert shell.prompt_text() == "vectorscout> "
    from vectorscout.commands.context import PathRef, SessionRef

    shell.state.path, shell.state.session = PathRef(1, "rag"), SessionRef(1, "week-1")
    assert shell.prompt_text() == "vectorscout [rag / week-1]> "


def test_usage_log_records_each_step(shell_factory, settings):
    shell, _, _ = shell_factory()
    shell.handle('search "q" ; foundation "q"')
    rows = [(r["command"], r["status"]) for r in shell.usage.rows()]
    assert rows == [("search", "failed"), ("foundation", "ok")]


def test_banner_plain_and_wide():
    console, buffer = make_console(width=BANNER_WIDTH + 10, terminal=True)
    render_banner(console)
    text = buffer.getvalue()
    assert "█" in text and "From foundations to frontier." in text
    console, buffer = make_console(width=40)
    render_banner(console)
    assert "█" not in buffer.getvalue() and "VectorScout" in buffer.getvalue()


def test_settings_from_env(tmp_path):
    s = load_settings({"VECTORSCOUT_HOME": str(tmp_path), "VECTORSCOUT_AI_PROVIDER": "Claude",
                       "ANTHROPIC_API_KEY": "sk-test", "VECTORSCOUT_MODEL_SMALL": "small-x"})
    assert s.home == tmp_path and s.ai_provider == "claude" and s.has_api_key and s.small_model == "small-x"
    assert s.mid_model == "claude-sonnet-5-5"
    assert "sk-test" not in repr(s)


def test_gemini_is_the_default_provider_and_its_key_is_never_shown():
    s = load_settings({"GEMINI_API_KEY": "AIza-secret"})
    assert s.ai_provider == "gemini" and s.has_api_key
    assert s.small_model.startswith("gemini-") and s.mid_model.startswith("gemini-")
    assert "AIza-secret" not in repr(s)
    assert load_settings({"GOOGLE_API_KEY": "g"}).gemini_api_key == "g", "Google's own variable name works too"
    assert not load_settings({"ANTHROPIC_API_KEY": "sk"}).has_api_key, "the key must match the provider"


def test_an_unknown_provider_is_refused_with_the_choices():
    from vectorscout.config import SettingsError

    with pytest.raises(SettingsError, match="gemini, claude"):
        load_settings({"VECTORSCOUT_AI_PROVIDER": "gpt"})


def test_cli_reports_a_bad_provider_without_a_traceback(monkeypatch, capsys):
    from vectorscout.cli import main

    monkeypatch.setenv("VECTORSCOUT_AI_PROVIDER", "nope")
    assert main(["-c", "help"]) == 2
    assert "Unknown AI provider" in capsys.readouterr().err


def test_interactive_loop_falls_back_to_plain_input(settings, monkeypatch):
    import io

    from vectorscout.shell.app import Shell
    from vectorscout.shell.ui import PlainUI

    answers = iter(["help exit", "what is RAG?", "n", "exit"])
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    console, buffer = make_console()
    shell = Shell(settings, console, plain=True)
    assert shell.run() == 0
    text = buffer.getvalue()
    assert isinstance(shell.ui, PlainUI)
    assert "exit: Leave VectorScout" in text and '→ learn "RAG"' in text and "Cancelled." in text
    assert "Goodbye" in text


def test_the_package_and_pyproject_agree_on_the_version():
    import tomllib
    from pathlib import Path

    import vectorscout

    pyproject = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    assert vectorscout.__version__ == pyproject["project"]["version"]
