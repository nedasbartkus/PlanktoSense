import pytest

from gaudi_tests import prompts
from gaudi_tests.cli import main


def test_wait_enter_counts_down_after_enter(monkeypatch, capsys):
    events = []
    monkeypatch.setattr(prompts, "input_fn", lambda p: events.append(("enter", p)) or "")
    monkeypatch.setattr(prompts, "sleep_fn", lambda s: events.append(("sleep", s)))
    monkeypatch.setattr(prompts, "countdown_s", 3)
    prompts.wait_enter("Hold the torch at the fiber")
    assert events[0][0] == "enter" and "3 s to get ready" in events[0][1]
    assert events[1:] == [("sleep", 1.0)] * 3  # countdown only after Enter
    out = capsys.readouterr().out
    assert "Next: Hold the torch at the fiber." in out
    assert "3 ..." in out and "1 ..." in out and "capturing" in out
    assert "\a" in out  # beep when the capture starts


def test_wait_enter_without_countdown(monkeypatch):
    sleeps = []
    monkeypatch.setattr(prompts, "input_fn", lambda _p: "")
    monkeypatch.setattr(prompts, "sleep_fn", sleeps.append)
    monkeypatch.setattr(prompts, "countdown_s", 0)
    prompts.wait_enter("x")
    assert sleeps == []


def test_closed_stdin_aborts(monkeypatch):
    def eof(_p):
        raise EOFError

    monkeypatch.setattr(prompts, "input_fn", eof)
    with pytest.raises(prompts.Aborted):
        prompts.wait_enter("x")


def test_confirm(monkeypatch):
    answers = iter(["maybe", "Y"])
    monkeypatch.setattr(prompts, "input_fn", lambda _p: next(answers))
    assert prompts.confirm("ok?") is True


def test_countdown_option_sets_module_value(monkeypatch, tmp_path):
    monkeypatch.setattr(prompts, "countdown_s", 5)
    monkeypatch.setattr("gaudi_tests.commands.devices.run", lambda args, run: "PASS")
    from gaudi_tests import cli

    monkeypatch.setitem(cli.COMMANDS, "locate", ("devices", "x"))
    main(["locate", "--countdown", "10", "--results-dir", str(tmp_path)])
    assert prompts.countdown_s == 10
