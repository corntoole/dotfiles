"""Small shared Rex I/O helpers (send, submit, capture) for the rex-team scripts."""

import subprocess
import time

BOTTOM_LINES = 8  # the Pi input area sits at the bottom of the pane


class RexIOError(RuntimeError):
    pass


def _run(runner, command, **kwargs):
    try:
        return runner(command, **kwargs)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise RexIOError(f"command failed: {command[0]} {command[1]}: {error}") from error


def send(runner, rex, session, pane, text):
    _run(runner, [str(rex), "send", "-s", session, "-b", pane, text], check=True)


def key(runner, rex, session, pane, name="enter"):
    _run(runner, [str(rex), "send-key", "-s", session, "-b", pane, name], check=True)


def capture(runner, rex, session, pane):
    completed = _run(
        runner,
        [str(rex), "capture", "-s", session, "-b", pane, "--trim"],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout


def _squash(text):
    return "".join(text.split())


def prompt_still_in_input(output, text, tail=24):
    """True when the tail of text is visible in the bottom input area of the capture."""
    needle = _squash(text)[-tail:]
    if not needle:
        return False
    bottom = _squash("".join(output.rstrip().splitlines(keepends=True)[-BOTTOM_LINES:]))
    return needle in bottom


def send_and_submit(runner, rex, session, pane, text, sleep=None, attempts=3, interval=1.0):
    """Send text and press enter; press enter again while the prompt stays in the input.

    Pi sometimes leaves a sent prompt in its input field. Captures the pane up to
    `attempts` times over about attempts*interval seconds. Returns True when the
    prompt is no longer in the input area, False when it is still there.
    """
    sleep = sleep or time.sleep
    send(runner, rex, session, pane, text)
    key(runner, rex, session, pane)
    for attempt in range(attempts):
        sleep(interval)
        if not prompt_still_in_input(capture(runner, rex, session, pane), text):
            return True
        if attempt < attempts - 1:
            key(runner, rex, session, pane)
    return False
