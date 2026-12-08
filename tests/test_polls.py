import json

from furbyland_adventure.cli import main
from furbyland_adventure.engine import Adventure
from furbyland_adventure.errors import ConfigError, UsernameMismatch
from furbyland_adventure.polls import PollChoice, PollSnapshot, choose_poll_winner, poll_weight
from furbyland_adventure.state import StateStore
from furbyland_adventure.x_client import XClient

from tests.conftest import ROOT
from tests.fakes import FakeSession, make_settings, template_writer

import pytest


OPENING = (
    "Hear ye, loyal subjects! The Golden Nugget has vanished from my throne room, "
    "and a trail of glitter leads into the Whispering Woods. \U0001f451\n"
    "\n"
    "What shall your Queen do? Vote below!"
)
OPTIONS = ("Follow the glitter", "Question the royal guards", "Summon the Oracle Furby")


def _adventure(tmp_path, session, **overrides):
    settings = make_settings(tmp_path, voting="poll", **overrides)
    store = StateStore(settings.state_path)
    adventure = Adventure(settings, XClient(session), template_writer(), store)
    return adventure, store


def _close(session, tweet_id, votes):
    poll = session.polls[tweet_id]
    poll["voting_status"] = "closed"
    for option, count in zip(poll["options"], votes):
        option["votes"] = count


def test_start_dry_run_shows_the_poll_opening(capsys):
    code = main(["start", "--dry-run", "--premise", str(ROOT / "premises" / "sample.md")])
    assert code == 0
    out = capsys.readouterr().out
    assert OPENING in out
    for option in OPTIONS:
        assert option in out
    assert "A) Follow" not in out
    assert poll_weight(OPENING, OPTIONS) <= 280


def test_start_posts_the_poll_on_the_opening(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session)
    premise = (ROOT / "premises" / "sample.md").read_text(encoding="utf-8")
    result = adventure.start(premise, dry_run=False)
    assert result.posts == [OPENING]
    assert result.poll_options == list(OPTIONS)
    body = [call for call in session.calls if call[0] == "POST"][0][2]["json"]
    assert body["text"] == OPENING
    assert "reply" not in body
    assert body["poll"]["options"] == list(OPTIONS)
    assert body["poll"]["duration_minutes"] == 1440
    assert all(len(option) <= 25 for option in body["poll"]["options"])
    state = store.load()
    assert state.current_poll_id == "poll1"
    assert state.current_poll_options == list(OPTIONS)
    assert state.chapters[0].poll_options == list(OPTIONS)
    assert state.chapter_post_ids == ["1001"]


def test_open_poll_does_not_post(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session)
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    before = len(session.posted_texts())
    result = adventure.advance(dry_run=False)
    assert result.action == "wait"
    assert "still open" in result.message
    assert len(session.posted_texts()) == before
    assert store.load().chapter == 1


def test_closed_poll_takes_the_most_votes_and_replies_to_her_post(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session)
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    _close(session, "1001", [1, 9, 3])
    result = adventure.advance(dry_run=False)
    posted = result.posts[0]
    assert "question the royal guards" in posted.lower()
    assert "Vote below" in posted
    assert "A)" not in posted
    body = [call for call in session.calls if call[0] == "POST"][-1][2]["json"]
    assert body["reply"]["in_reply_to_tweet_id"] == "1001"
    assert body["poll"]["options"]
    assert all(len(option) <= 25 for option in body["poll"]["options"])
    assert poll_weight(body["text"], body["poll"]["options"]) <= 280
    state = store.load()
    assert state.chapters[0].winning_option == "Question the royal guards"
    assert state.current_poll_id == "poll2"
    assert state.chapter == 2
    assert state.current_post_id == "1002"


def test_tie_goes_to_the_earlier_option(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session)
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    _close(session, "1001", [4, 4, 1])
    adventure.advance(dry_run=False)
    assert store.load().chapters[0].winning_option == "Follow the glitter"


def test_zero_votes_picks_at_random(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session, random_seed=0)
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    _close(session, "1001", [0, 0, 0])
    before = len(session.posted_texts())
    result = adventure.advance(dry_run=False)
    assert len(session.posted_texts()) == before + 1
    assert store.load().chapters[0].winning_option in OPTIONS
    assert "random" in result.message


def test_zero_votes_can_nudge_instead(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session, no_votes="nudge")
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    _close(session, "1001", [0, 0, 0])
    result = adventure.advance(dry_run=False)
    assert result.action == "nudge"
    assert store.load().chapter == 1
    assert store.load().current_post_id == "1001"
    assert "poll" not in [call for call in session.calls if call[0] == "POST"][-1][2]["json"]


def test_choose_poll_winner_unit():
    poll = PollSnapshot(
        id="p",
        voting_status="closed",
        end_datetime=None,
        options=(
            PollChoice(1, "Follow the glitter", 2),
            PollChoice(2, "Question the royal guards", 2),
            PollChoice(3, "Summon the Oracle Furby", 0),
        ),
    )
    label, how = choose_poll_winner(poll, __import__("random").Random(1), "random")
    assert label == "Follow the glitter"
    assert how == "tie"


def test_reset_requires_yes_and_can_delete_then_start_again(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("X_API_KEY", "key")
    monkeypatch.setenv("X_API_SECRET", "secretvalue")
    monkeypatch.setenv("ADVENTURE_ACCESS_TOKEN", "token")
    monkeypatch.setenv("ADVENTURE_ACCESS_TOKEN_SECRET", "tokensecret")
    monkeypatch.setenv("ADVENTURE_USERNAME", "adventurer")
    monkeypatch.setenv("ADVENTURE_STATE_PATH", str(tmp_path / "story.json"))
    session = FakeSession()
    monkeypatch.setattr(
        "furbyland_adventure.cli.build_x_client",
        lambda settings: XClient(session, secrets=["secretvalue"]),
    )
    premise = str(ROOT / "premises" / "sample.md")
    assert main(["start", "--premise", premise]) == 0
    assert main(["reset"]) == 2
    assert "without --yes" in capsys.readouterr().err
    assert session.deleted == []
    assert main(["reset", "--yes", "--delete-post"]) == 0
    assert session.deleted == ["1001"]
    state = json.loads((tmp_path / "story.json").read_text(encoding="utf-8"))
    assert state["chapter"] == 0
    assert state["chapter_post_ids"] == []
    assert main(["start", "--premise", premise]) == 0
    assert session.polls["1002"]["id"] == "poll2"


def test_reset_refuses_the_wrong_account(tmp_path):
    session = FakeSession()
    adventure, store = _adventure(tmp_path, session)
    adventure.start((ROOT / "premises" / "sample.md").read_text(encoding="utf-8"), dry_run=False)
    session.me["username"] = "someoneelse"
    with pytest.raises(UsernameMismatch):
        adventure.reset(dry_run=False, delete_posts=True)
    assert session.deleted == []
    assert store.load().chapter == 1


def test_start_still_refuses_a_second_opening(tmp_path):
    session = FakeSession()
    adventure, _store = _adventure(tmp_path, session)
    premise = (ROOT / "premises" / "sample.md").read_text(encoding="utf-8")
    adventure.start(premise, dry_run=False)
    with pytest.raises(ConfigError):
        adventure.start(premise, dry_run=False)
    assert len(session.posted_texts()) == 1


def test_option_over_25_characters_is_rejected():
    from furbyland_adventure.polls import validate_poll_options

    with pytest.raises(ConfigError):
        validate_poll_options(["Follow the glitter", "Question every royal guard in the palace"])
