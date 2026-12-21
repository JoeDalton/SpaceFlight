"""The comms prompt's state: open, pick, close."""

from space_flight.ui.comms_choice import CommsPrompt


def test_a_new_prompt_is_closed():
    prompt = CommsPrompt()
    assert not prompt.is_open
    assert prompt.picked is None


def test_open_then_pick():
    prompt = CommsPrompt()
    prompt.open("Spare them?", ["Let them go", "Open fire"], speaker="Red Leader")
    assert prompt.is_open
    assert prompt.text == "Spare them?"
    assert prompt.labels == ["Let them go", "Open fire"]
    assert prompt.speaker == "Red Leader"
    prompt.pick(1)
    prompt.pick(0)  # the first pick counts
    assert prompt.picked == 1


def test_pick_out_of_range_or_closed_is_ignored():
    prompt = CommsPrompt()
    prompt.pick(0)
    assert prompt.picked is None
    prompt.open("?", ["a", "b"])
    prompt.pick(2)
    prompt.pick(-1)
    assert prompt.picked is None


def test_close_resets_and_reopen_starts_fresh():
    prompt = CommsPrompt()
    prompt.open("?", ["a", "b"])
    prompt.pick(1)
    prompt.close()
    assert not prompt.is_open and prompt.picked is None and prompt.labels == []
    prompt.open("again?", ["c", "d"])
    assert prompt.picked is None


def test_listeners_hear_every_change():
    prompt = CommsPrompt()
    seen = []
    prompt.on_change = lambda: seen.append((prompt.is_open, prompt.picked))
    prompt.open("?", ["a", "b"])
    prompt.pick(0)
    prompt.close()
    assert seen == [(True, None), (True, 0), (False, None)]
