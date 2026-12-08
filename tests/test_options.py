import json

from furbyland_adventure.options import (
    choose_poll_options,
    is_banned_option,
    narrate_choice,
    normalize_option,
    option_key,
)
from furbyland_adventure.state import StoryState
from furbyland_adventure.writer import LLMWriter, TemplateWriter, story_pace

OPENING = [
    "Follow the glitter",
    "Question the royal guards",
    "Summon the Oracle Furby",
]
BANNED_SAMPLES = [
    "Press onward",
    "Continue",
    "Keep going",
    "Go forward",
    "Carry on",
    "Push ahead",
    "Wait and see",
    "press ONWARD",
    "Try a new path",
]


def _simulate(total: int, offered: list[str]) -> list[str]:
    """Polls for chapters 2 through total-1. Chapter total is the finale."""
    history = list(offered)
    for chapter in range(2, total):
        phase = story_pace(chapter, total)
        options = choose_poll_options(history, phase, 3)
        assert len(options) == 3
        keys = [option_key(option) for option in options]
        assert len(set(keys)) == 3
        for option in options:
            assert not is_banned_option(option)
            assert len(option) <= 25
            assert normalize_option(option) not in {normalize_option(item) for item in history}
        history.extend(options)
    return history


def test_banned_generics_never_appear():
    for sample in BANNED_SAMPLES:
        assert is_banned_option(sample)
    offered = list(OPENING) + ["Press onward"]
    history = _simulate(7, offered)
    fresh = history[len(offered) :]
    folded = {normalize_option(item) for item in fresh}
    for sample in BANNED_SAMPLES:
        assert normalize_option(sample) not in folded


def test_no_repeats_across_seven_and_fifty_chapters():
    seven = _simulate(7, list(OPENING))
    fifty = _simulate(50, list(OPENING))
    assert len({normalize_option(item) for item in seven}) == len(seven)
    assert len({normalize_option(item) for item in fifty}) == len(fifty)
    assert len({option_key(item) for item in fifty}) == len(fifty)


def test_narration_does_not_parrot_the_capitalized_option():
    sentence = narrate_choice("Follow the glitter")
    assert sentence == "The Queen chose to follow the glitter."
    assert "followed Follow" not in sentence
    draft = TemplateWriter().next_chapter(
        summary="The nugget is missing.",
        chapter_number=2,
        suggestion="Follow the glitter",
        credit='a loyal subject suggested "Follow the glitter"',
        max_chars=280,
        allow_mentions=False,
        voting="poll",
        total_chapters=7,
        offered_options=list(OPENING),
    )
    assert "followed Follow" not in draft.summary
    assert "chose to follow the glitter" in draft.summary
    assert "I take up" not in draft.text
    assert all(not is_banned_option(option) for option in draft.poll_options)


def test_legacy_state_backfills_offered_options_and_bans_press_onward():
    raw = {
        "version": 1,
        "chapter": 4,
        "current_post_id": "444",
        "thread_root_id": "111",
        "conversation_id": "111",
        "chapter_post_ids": ["111", "222", "333", "444"],
        "current_poll_id": "poll-4",
        "current_poll_options": ["Press onward", "Climb the crystal tree", "Open the music box"],
        "summary": "The Queen followed Follow the glitter.",
        "chapters": [
            {
                "number": 1,
                "post_ids": ["111"],
                "text": "Hear ye.",
                "created_at": "2026-12-05T18:00:00+00:00",
                "poll_options": [
                    "Follow the glitter",
                    "Question the royal guards",
                    "Summon the Oracle Furby",
                ],
            },
            {
                "number": 2,
                "post_ids": ["222"],
                "text": "Onward.",
                "created_at": "2026-12-06T18:00:00+00:00",
                "poll_options": ["Press onward", "Ask the court", "Try a new path"],
            },
        ],
    }
    state = StoryState.from_dict(raw)
    assert state.chapter == 4
    assert "offered_options" not in raw
    assert "Follow the glitter" in state.offered_options
    assert "Press onward" in state.offered_options
    assert "Climb the crystal tree" in state.offered_options
    fresh = choose_poll_options(state.offered_options, "rising", 3)
    folded = {normalize_option(option) for option in fresh}
    assert "press onward" not in folded
    assert "follow the glitter" not in folded
    assert "climb the crystal tree" not in folded
    assert all(not is_banned_option(option) for option in fresh)


def test_xai_generic_options_fall_back_to_templates():
    captured = {}

    def poster(url, api_key, body):
        captured["body"] = body
        content = json.dumps(
            {
                "chapter": "I follow the glitter.\n\nWhat shall your Queen do? Vote below!",
                "summary": "She went on.",
                "options": ["Press onward", "Keep going", "Go forward"],
            }
        )
        return 200, json.dumps({"choices": [{"message": {"content": content}}]})

    writer = LLMWriter(
        provider="xai",
        api_key="test-key",
        model="grok-4",
        base_url="https://api.x.ai/v1",
        fallback=TemplateWriter(),
        poster=poster,
    )
    draft = writer.next_chapter(
        summary="The nugget is missing.",
        chapter_number=5,
        suggestion="Follow the glitter",
        credit='a loyal subject suggested "Follow the glitter"',
        max_chars=280,
        allow_mentions=False,
        voting="poll",
        total_chapters=7,
        offered_options=list(OPENING),
    )
    system = captured["body"]["messages"][0]["content"]
    assert "Press onward" in system
    assert "Follow the glitter" in captured["body"]["messages"][1]["content"]
    assert draft.source == "template"
    assert draft.poll_options
    assert all(not is_banned_option(option) for option in draft.poll_options)
    assert "press onward" not in {normalize_option(option) for option in draft.poll_options}
