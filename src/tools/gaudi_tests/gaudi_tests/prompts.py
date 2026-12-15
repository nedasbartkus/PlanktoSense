# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Interactive prompts. ``input_fn``/``sleep_fn`` are module attributes so tests can replace
them.

Physical steps (hold the torch, cover the fiber) use :func:`wait_enter`: press Enter first,
then a countdown (``--countdown``, default 5 s) leaves both hands free before capture starts.
A beep marks the start of the capture and :func:`release` the end.
"""

import builtins
import sys
import time
from collections.abc import Callable

input_fn: Callable[[str], str] = builtins.input
sleep_fn: Callable[[float], None] = time.sleep
#: Seconds between Enter and the start of the capture (set from ``--countdown``).
countdown_s: int = 5


class Aborted(Exception):
    """The user declined or closed stdin."""


def _read(prompt: str) -> str:
    try:
        return input_fn(prompt)
    except EOFError:
        raise Aborted("stdin closed") from None


def _beep() -> None:
    sys.stdout.write("\a")
    sys.stdout.flush()


def wait_enter(instruction: str) -> None:
    """Show a physical instruction, wait for Enter, then count down ``countdown_s`` seconds."""
    print(f"\n>>> Next: {instruction}.")
    if countdown_s > 0:
        _read(f"    Press Enter, then you have {countdown_s} s to get ready (Ctrl-C aborts) ")
        for i in range(countdown_s, 0, -1):
            print(f"    {i} ...", flush=True)
            sleep_fn(1.0)
    else:
        _read("    Do it now, then press Enter (Ctrl-C aborts) ")
    _beep()
    print("    capturing: keep still", flush=True)


def release(message: str = "capture done") -> None:
    """Tell the user the physical step is over (beep + message)."""
    _beep()
    print(f"<<< {message}", flush=True)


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


def instruct(message: str) -> None:
    """A timed instruction during a running capture (no Enter): beep + message."""
    _beep()
    print(f"    >>> {message}", flush=True)
