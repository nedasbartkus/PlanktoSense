import argparse

import pytest

from gaudi_tests import cli


@pytest.mark.parametrize("name", list(cli.COMMANDS))
def test_every_command_has_help(name, capsys):
    with pytest.raises(SystemExit) as e:
        cli.build_parser().parse_args([name, "--help"])
    assert e.value.code == 0
    assert cli.COMMANDS[name][1] in capsys.readouterr().out


def test_all_sequence_is_commands_1_to_10():
    assert cli.ALL_SEQUENCE == [
        "devices",
        "controls",
        "format",
        "locate",
        "dark",
        "noise",
        "linearity",
        "channels",
        "settle",
        "drift",
    ]


def test_drift_defaults():
    args = cli.build_parser().parse_args(["drift"])
    assert args.interval == 10.0
    assert args.duration == 15.0


def test_rows_and_lists_parse():
    args = cli.build_parser().parse_args(["noise", "--rows", "100:140", "--averages", "1,2"])
    assert args.rows == (100, 140)
    assert args.averages == [1, 2]


@pytest.mark.parametrize("bad", ["5", "10:5", "a:b", "-1:3"])
def test_rows_rejects_bad(bad):
    with pytest.raises(argparse.ArgumentTypeError):
        cli._rows(bad)


def test_command_defaults_copies_common_options(tmp_path):
    parser = cli.build_parser()
    base = parser.parse_args(
        ["all", "--device", "/dev/v4l/by-id/x", "--results-dir", str(tmp_path), "--save-raw"]
    )
    args = cli.command_defaults(parser, "noise", base)
    assert args.command == "noise"
    assert args.device == "/dev/v4l/by-id/x"
    assert args.results_dir == tmp_path
    assert args.save_raw is True
    assert args.frames == 512


def test_unimplemented_command_reports_cleanly(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(cli.COMMANDS, "devices", ("does_not_exist", "x"))
    assert cli.main(["devices", "--results-dir", str(tmp_path)]) == 2
    assert "not implemented yet" in capsys.readouterr().err
    assert not any(tmp_path.iterdir())  # no empty run folder


def test_controls_set_option():
    args = cli.build_parser().parse_args(["controls", "--set", "saturation=0", "--set", "hue=5"])
    assert args.set == [("saturation", 0), ("hue", 5)]
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["controls", "--set", "saturation"])
    with pytest.raises(argparse.ArgumentTypeError):
        cli.control_assignment("=3")
