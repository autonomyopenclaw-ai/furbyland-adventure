from furbyland_adventure.engine import Adventure, render_status
from furbyland_adventure.state import StateStore, StoryState
from furbyland_adventure.writer import finale_variants, queen_poll_chapter, story_pace
from furbyland_adventure.x_client import XClient

from tests.conftest import ROOT
from tests.fakes import FakeSession, make_settings, template_writer


def _close(session, tweet_id, votes):
    poll = session.polls[tweet_id]
    poll["voting_status"] = "closed"
    for option, count in zip(poll["options"], votes):
        option["votes"] = count


def test_template_finales_thank_the_subjects_and_fit():
    choice = "Question the royal guards"
    variants = finale_variants(choice)
    assert len(variants) >= 3
    for text in variants:
        assert len(text) <= 280
        assert "Golden Nugget" in text
        assert "thank" in text.lower()
        assert choice in text
        assert "A)" not in text


def test_closing_chapter_nears_the_nugget():
    assert story_pace(2, 3) == "closing"
    assert story_pace(3, 5) == "rising"
    assert story_pace(4, 5) == "closing"
    text, options = queen_poll_chapter(
        "Follow the glitter",
        "a loyal subject",
        280,
        phase="closing",
    )
    assert "close" in text.lower()
    assert "Golden Nugget" in text
    assert "Vote below" in text
    assert "A)" not in text
    assert len(text) + sum(len(option) for option in options) <= 280


def test_finale_has_no_poll_and_later_advance_is_a_no_op(tmp_path):
    session = FakeSession()
    settings = make_settings(tmp_path, voting="poll", total_chapters=3)
    store = StateStore(settings.state_path)
    adventure = Adventure(settings, XClient(session), template_writer(), store)
    premise = (ROOT / "premises" / "sample.md").read_text(encoding="utf-8")
    adventure.start(premise, dry_run=False)
    _close(session, "1001", [5, 1, 0])
    second = adventure.advance(dry_run=False)
    assert second.chapter == 2
    assert "Golden Nugget" in second.posts[0]
    assert "close" in second.posts[0].lower()
    assert [call for call in session.calls if call[0] == "POST"][-1][2]["json"]["poll"]
    _close(session, "1002", [0, 4, 1])
    before = len(session.posted_texts())
    finale = adventure.advance(dry_run=False)
    assert finale.action == "finale"
    assert finale.chapter == 3
    assert finale.poll_options == []
    body = [call for call in session.calls if call[0] == "POST"][-1][2]["json"]
    assert "poll" not in body
    assert body["reply"]["in_reply_to_tweet_id"] == "1002"
    assert len(body["text"]) <= 280
    assert "Golden Nugget" in body["text"]
    assert "thank" in body["text"].lower()
    winner = store.load().chapters[1].winning_option or ""
    assert winner
    assert winner in body["text"]
    assert "Press onward" not in winner
    assert len(session.posted_texts()) == before + 1
    state = store.load()
    assert state.status == "finished"
    assert state.finished_at
    assert state.current_poll_id is None
    assert state.chapter == 3
    again = adventure.advance(dry_run=True)
    assert again.action == "finished"
    assert "story is finished" in again.message
    assert len(session.posted_texts()) == before + 1


def test_model_prompt_includes_chapter_and_total():
    from furbyland_adventure.writer import LLMWriter, TemplateWriter

    captured = {}

    def poster(url, api_key, body):
        captured["body"] = body
        return 500, "nope"

    writer = LLMWriter(
        provider="xai",
        api_key="test-key",
        model="grok-4",
        base_url="https://api.x.ai/v1",
        fallback=TemplateWriter(),
        poster=poster,
    )
    writer.next_chapter(
        summary="The nugget is missing.",
        chapter_number=4,
        suggestion="Follow the glitter",
        credit='a loyal subject suggested "Follow the glitter"',
        max_chars=280,
        allow_mentions=False,
        voting="poll",
        total_chapters=5,
    )
    system = captured["body"]["messages"][0]["content"]
    assert "chapter 4 of 5" in system
    assert "Golden Nugget" in system


def test_status_shows_chapter_of_total(tmp_path):
    settings = make_settings(tmp_path, total_chapters=5)
    state = StoryState(chapter=2, current_post_id="222", thread_root_id="111", summary="On the trail.")
    text = render_status(settings, state)
    assert "chapter 2 of 5" in text


def test_legacy_state_without_finale_fields_loads():
    raw = {
        "version": 1,
        "chapter": 2,
        "current_post_id": "222",
        "thread_root_id": "111",
        "conversation_id": "111",
        "chapter_post_ids": ["111", "222"],
        "current_poll_id": "poll-open",
        "current_poll_options": [
            "Follow the glitter",
            "Question the royal guards",
            "Summon the Oracle Furby",
        ],
        "summary": "The Golden Nugget is missing.",
        "chapters": [
            {
                "number": 1,
                "post_ids": ["111"],
                "text": "Hear ye.",
                "created_at": "2026-12-05T18:00:00+00:00",
            },
            {
                "number": 2,
                "post_ids": ["222"],
                "text": "The trail glitters.",
                "created_at": "2026-12-06T18:00:00+00:00",
            },
        ],
    }
    state = StoryState.from_dict(raw)
    assert state.chapter == 2
    assert state.status == ""
    assert state.finished_at is None
    assert state.chapter_post_ids == ["111", "222"]
    assert state.current_poll_options[1] == "Question the royal guards"
    assert state.chapters[1].poll_id is None
    assert state.chapters[1].winning_option is None
