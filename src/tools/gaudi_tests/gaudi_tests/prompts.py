# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Interactive prompts. ``input`` is a module attribute so tests can replace it."""

import builtins
from collections.abc import Callable

input_fn: Callable[[str], str] = builtins.input


class Aborted(Exception):
    """The user declined or closed stdin."""


def _read(prompt: str) -> str:
    try:
        return input_fn(prompt)
    except EOFError:
        raise Aborted("stdin closed") from None


def wait_enter(instruction: str) -> None:
    """Show a physical instruction and wait, e.g. ``Cover the fiber input``."""
    _read(f"\n>>> {instruction}, then press Enter (Ctrl-C aborts) ")


def confirm(question: str, default: bool = False) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    while True:
        answer = _read(f"{question} {hint} ").strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = _read(f"{question}{suffix}: ").strip()
    return answer or default
