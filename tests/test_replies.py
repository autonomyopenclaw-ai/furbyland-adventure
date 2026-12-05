import random

from furbyland_adventure.replies import Reply, nudge_text, select_reply
from furbyland_adventure.x_client import XClient

from tests.fakes import FakeSession, tweet, user


def _reply(reply_id, text, likes, created_at, username="reader"):
    return Reply(
        id=reply_id,
        text=text,
        author_id=username,
        username=username,
        display_name=username,
        created_at=created_at,
        like_count=likes,
        replied_to_id="100",
    )


def test_most_liked_wins():
    replies = [
        _reply("1", "walk the quiet stairs", 2, "2026-01-01T00:00:00.000Z"),
        _reply("2", "listen by the mirror pond", 9, "2026-01-03T00:00:00.000Z"),
        _reply("3", "hum with the orchard", 4, "2026-01-02T00:00:00.000Z"),
    ]
    chosen = select_reply(replies, "most_liked", random.Random(0))
    assert chosen.id == "2"


def test_tie_goes_to_the_earliest_reply():
    replies = [
        _reply("20", "take the later bridge", 5, "2026-02-02T00:00:00.000Z"),
        _reply("10", "take the early bridge", 5, "2026-02-01T00:00:00.000Z"),
        _reply("30", "take the last bridge", 1, "2026-01-01T00:00:00.000Z"),
    ]
    chosen = select_reply(replies, "most_liked", random.Random(0))
    assert chosen.id == "10"


def test_numeric_id_breaks_a_remaining_tie():
    replies = [
        _reply("10", "path ten", 3, "2026-02-01T00:00:00.000Z"),
        _reply("2", "path two", 3, "2026-02-01T00:00:00.000Z"),
    ]
    chosen = select_reply(replies, "most_liked", random.Random(0))
    assert chosen.id == "2"


def test_missing_timestamp_loses_a_like_tie():
    replies = [
        _reply("8", "undated idea here", 4, ""),
        _reply("9", "dated idea here", 4, "2026-02-01T00:00:00.000Z"),
    ]
    chosen = select_reply(replies, "most_liked", random.Random(0))
    assert chosen.id == "9"


def test_random_uses_the_rng_instead_of_likes():
    replies = [
        _reply("a", "popular idea here", 10, "2020-01-01T00:00:00.000Z"),
        _reply("b", "quiet idea here", 1, "2020-01-02T00:00:00.000Z"),
    ]

    class Tail:
        def choice(self, items):
            return items[-1]

    assert select_reply(replies, "most_liked", random.Random(0)).id == "a"
    assert select_reply(replies, "random", Tail()).id == "b"


def _read(session, **overrides):
    values = dict(
        user_id="42",
        conversation_id="100",
        after="2026-01-01T00:00:00.000Z",
        own_user_id="42",
        own_post_ids=set(),
        max_reads=100,
        search_fallback=False,
    )
    values.update(overrides)
    return XClient(session).read_story_replies(**values)


def test_mentions_are_parsed_before_selection():
    session = FakeSession()
    session.mention_pages = [
        {
            "data": [
                tweet("10", "walk the quiet stairs", "5", "2026-01-02T00:00:00.000Z", 1, "100", "100"),
                tweet("11", "listen by the mirror pond", "6", "2026-01-02T00:00:01.000Z", 4, "100", "100"),
                tweet("12", "sing beside the mirror pond", "7", "2026-01-01T00:00:01.000Z", 4, "100", "100"),
                tweet("13", "other conversation", "8", "2026-01-03T00:00:00.000Z", 99, "999", "999"),
                tweet("14", "our own note about the path", "42", "2026-01-03T00:00:00.000Z", 99, "100", "100"),
                tweet("15", "too early to count", "5", "2025-12-01T00:00:00.000Z", 80, "100", "100"),
            ],
            "includes": {
                "users": [
                    user("5", "stairsfan"),
                    user("6", "pondfan"),
                    user("7", "earlyfan"),
                    user("8", "other"),
                    user("42", "adventurer"),
                ]
            },
            "meta": {"result_count": 6},
        }
    ]
    result = _read(session)
    assert result.source == "mentions"
    assert result.fallback_used is False
    assert {reply.id for reply in result.replies} == {"10", "11", "12"}
    chosen = select_reply(result.replies, "most_liked", random.Random(0))
    assert chosen.id == "12"
    assert chosen.username == "earlyfan"
    assert chosen.like_count == 4
    mention_calls = [call for call in session.calls if "/mentions" in call[1]]
    assert mention_calls[0][1].endswith("/2/users/42/mentions")
    assert "public_metrics" in mention_calls[0][2]["params"]["tweet.fields"]
    assert not any("search/recent" in call[1] for call in session.calls)


def test_mentions_stop_at_the_read_cap():
    session = FakeSession()
    page = [
        tweet(str(20 + index), f"idea number {index} please", "5", "2026-01-02T00:00:00.000Z", 1, "100", "100")
        for index in range(10)
    ]
    session.mention_pages = [
        {
            "data": page,
            "includes": {"users": [user("5", "one")]},
            "meta": {"result_count": 10, "next_token": "page-2"},
        },
        {
            "data": [tweet("11", "second page idea", "6", "2026-01-02T00:00:00.000Z", 3, "100", "100")],
            "includes": {"users": [user("6", "two")]},
            "meta": {"result_count": 1},
        },
    ]
    result = _read(session, max_reads=10)
    assert len(result.replies) == 10
    assert "11" not in {reply.id for reply in result.replies}
    mention_calls = [call for call in session.calls if "/mentions" in call[1]]
    assert len(mention_calls) == 1
    assert mention_calls[0][2]["params"]["max_results"] == 10


def test_mentions_follow_pagination_token_under_the_cap():
    session = FakeSession()
    session.mention_pages = [
        {
            "data": [tweet("10", "first page idea", "5", "2026-01-02T00:00:00.000Z", 1, "100", "100")],
            "includes": {"users": [user("5", "one")]},
            "meta": {"result_count": 1, "next_token": "page-2"},
        },
        {
            "data": [tweet("11", "second page idea", "6", "2026-01-02T00:00:00.000Z", 3, "100", "100")],
            "includes": {"users": [user("6", "two")]},
            "meta": {"result_count": 1},
        },
    ]
    result = _read(session, max_reads=100)
    assert [reply.id for reply in result.replies] == ["10", "11"]
    mention_calls = [call for call in session.calls if "/mentions" in call[1]]
    assert mention_calls[1][2]["params"]["pagination_token"] == "page-2"


def test_search_fallback_stays_off_unless_asked():
    session = FakeSession()
    session.mention_pages = [{"meta": {"result_count": 0}}]
    session.search_pages = [
        {
            "data": [tweet("11", "search only idea", "6", "2026-01-02T00:00:00.000Z", 3, "100", "100")],
            "includes": {"users": [user("6", "two")]},
            "meta": {"result_count": 1},
        }
    ]
    quiet = _read(session, search_fallback=False)
    assert quiet.replies == []
    assert not any("search/recent" in call[1] for call in session.calls)
    session.calls.clear()
    session._mention_i = 0
    found = _read(session, search_fallback=True)
    assert [reply.id for reply in found.replies] == ["11"]
    assert found.fallback_used is True
    assert any("search/recent" in call[1] for call in session.calls)


def test_nudge_fits_and_names_the_selection_rule():
    liked = nudge_text("most_liked")
    random_nudge = nudge_text("random")
    assert len(liked) <= 280
    assert len(random_nudge) <= 280
    assert "most-liked" in liked
    assert "random" in random_nudge
    assert "@" not in liked
