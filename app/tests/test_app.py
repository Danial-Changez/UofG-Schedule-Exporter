# The window's poll loop and buttons, driven with stand-ins so no Tk window opens.
import queue
from types import SimpleNamespace

from uofg_schedule_exporter import app


def test_keeps_polling_after_an_update_fails():
    shown, scheduled = [], []
    messages = queue.Queue()
    messages.put(("schedule", {"raw": {"Terms": []}, "current": [], "earlier": []}))

    def show_terms(raw, current, earlier):
        raise ValueError("bad page")

    window = SimpleNamespace(
        messages=messages,
        raw=None,
        show_terms=show_terms,
        message=SimpleNamespace(configure=lambda text: shown.append(text), grid=lambda: None),
        open_button=SimpleNamespace(state=lambda states: shown.append(states)),
        after=lambda delay, callback: scheduled.append(delay),
        poll=None,
    )
    app.App.poll(window)

    assert shown == [
        "Something went wrong. The details are in the terminal.",
        ["!disabled"],
    ]
    assert scheduled == [100]


def test_turns_buttons_off_with_no_term_ticked_and_while_their_job_runs():
    ticked, states, hint = ["W26"], {}, []
    window = SimpleNamespace(
        selected_terms=lambda: ticked,
        no_terms=SimpleNamespace(grid=lambda: hint.append("shown"), grid_remove=lambda: hint.append("hidden")),
        buttons={
            target: SimpleNamespace(state=lambda flags, target=target: states.update({target: flags}))
            for target in app.BUTTONS
        },
        jobs={"google": {"status": "running"}, "outlook": {"status": "signing-in"}, "ics": {"status": "done"}},
    )
    app.App.update_buttons(window)

    assert hint == ["hidden"]
    assert states == {"google": ["disabled"], "outlook": ["disabled"], "ics": ["!disabled"]}
    ticked.clear()
    app.App.update_buttons(window)
    assert hint == ["hidden", "shown"]
    assert states["ics"] == ["disabled"]
