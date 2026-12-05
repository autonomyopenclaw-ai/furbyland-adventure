from furbyland_adventure.state import StateStore
from furbyland_adventure.polls import extract_poll_options, poll_weight
from furbyland_adventure.textutil import extract_post_block_raw

from tests.conftest import ROOT

APPROVED_OPENING = (
    "Hear ye, loyal subjects! The Golden Nugget has vanished from my throne room, "
    "and a trail of glitter leads into the Whispering Woods. \U0001f451\n"
    "\n"
    "What shall your Queen do? Vote below!"
)
APPROVED_OPTIONS = (
    "Follow the glitter",
    "Question the royal guards",
    "Summon the Oracle Furby",
)


def test_sample_premise_opening_is_the_approved_text():
    premise = (ROOT / "premises" / "sample.md").read_text(encoding="utf-8")
    opening = extract_post_block_raw(premise)
    options = extract_poll_options(premise)
    assert opening == APPROVED_OPENING
    assert options == list(APPROVED_OPTIONS)
    assert all(len(option) <= 25 for option in options)
    assert poll_weight(opening, options) <= 280
    assert "\U0001f451" in opening


def test_seed_state_is_a_story_that_has_not_started():
    state = StateStore(ROOT / "state" / "story.json").load()
    assert state.chapter == 0
    assert state.current_post_id is None
    assert state.chapters == []


def test_schedule_is_commented_out_until_someone_opts_in():
    text = (ROOT / ".github" / "workflows" / "advance-story.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch" in text
    assert "X_API_KEY" in text
    assert "ADVENTURE_ACCESS_TOKEN_SECRET" in text
    assert "QueenOfFurbies" in text
    assert '0 18 * * *' in text
    saw_schedule = False
    for line in text.splitlines():
        stripped = line.strip()
        if "schedule:" in stripped or "cron:" in stripped:
            saw_schedule = True
            assert stripped.startswith("#"), line
    assert saw_schedule


def test_secrets_are_gitignored_and_the_example_is_placeholders():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".secrets/" in ignore
    assert "\n.env\n" in f"\n{ignore}\n"
    assert "!.env.example" in ignore
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in (
        "X_API_KEY",
        "X_API_SECRET",
        "ADVENTURE_ACCESS_TOKEN",
        "ADVENTURE_ACCESS_TOKEN_SECRET",
        "ADVENTURE_USERNAME",
    ):
        assert name in example
    assert "your_api_key_here" in example
    assert "your_api_secret_here" in example
