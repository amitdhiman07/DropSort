"""Natural spoken requests should do the same task as the short command."""

from __future__ import annotations

import pytest

from dropsort.agent.rules_nlu import parse


@pytest.mark.parametrize(
    "spoken,action",
    [
        ("hey sunny can you open chrome", "launch_thing"),
        ("i want you to open chrome", "launch_thing"),
        ("i would like you to open chrome", "launch_thing"),
        ("i'd like you to open chrome", "launch_thing"),
        ("can you just open chrome", "launch_thing"),
        ("i want you to minimize chrome", "minimize_thing"),
        ("i need you to open downloads", "launch_thing"),
        ("can you show me recent files", "open_window"),
        ("i want you to click Search", "click_screen"),
        ("i want you to type hello in the search field", "type_screen"),
        ("i want you to like this video", "click_screen"),
        ("can you unlike this video", "click_screen"),
        ("can you show me the like button", "point_screen"),
        ("can you go back", "nav_screen"),
        ("can you reload the page", "reload_screen"),
        ("can you save this video", "click_screen"),
        ("can you open a new tab", "tab_screen"),
        ("can you switch to chrome", "switch_screen"),
        ("hey sunny can you scroll up three times", "scroll_screen"),
        ("i want you to find the invoice", "search"),
        ("i would like you to find the invoice", "search"),
        ("can you move the pdfs to taxes", "move_files"),
        ("i want you to move the pdfs to taxes", "move_files"),
        ("go ahead and pause", "pause"),
        ("go ahead and organize downloads", "organize"),
        ("can you pause for 10 minutes", "pause"),
        ("can you set a timer for 5 minutes", "timer_start"),
        ("can you remind me to call mom", "reminder_add"),
        ("can you remember that my office is blue", "memory_remember"),
        ("i want you to open the latest invoice", "open_last"),
        ("can you hide yourself", "hide_agent"),
        ("could you close chrome", "close_thing"),
        ("can you tell me what's on my screen", "look_screen"),
        ("can you press enter", "press_key"),
    ],
)
def test_natural_request_matches_the_task(spoken: str, action: str) -> None:
    assert parse(spoken).action == action


def test_show_me_stays_when_it_is_the_command() -> None:
    assert parse("can you show me the invoice").action == "search"
    assert parse("can you tell me where is the car image in which folder").action == "search"
    assert parse("go ahead").action == "confirm"
    assert parse("how are you").action == "small_talk"
