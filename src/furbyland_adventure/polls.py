"""X poll options and the vote that leads the next chapter."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from furbyland_adventure.errors import ConfigError
from furbyland_adventure.textutil import clean_whitespace

_POLL_BLOCK = re.compile(r"<!--\s*poll\s*-->(.*?)<!--\s*/poll\s*-->", re.IGNORECASE | re.DOTALL)
_LETTERED = re.compile(r"(?m)^[ABC]\s*[).:\-]")

OPTION_LIMIT = 25
POLL_LIMIT = 280


@dataclass(frozen=True)
class PollChoice:
    position: int
    label: str
    votes: int


@dataclass(frozen=True)
class PollSnapshot:
    id: str
    options: tuple[PollChoice, ...]
    voting_status: str
    end_datetime: str | None

    @property
    def is_open(self) -> bool:
        return self.voting_status.lower() != "closed"


def extract_poll_options(premise: str) -> list[str]:
    """Lines inside a premise's poll block, in order."""
    match = _POLL_BLOCK.search(premise or "")
    if not match:
        return []
    options = []
    for line in match.group(1).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        text = clean_whitespace(line)
        if text:
            options.append(text)
    return options


def validate_poll_options(options: list[str]) -> tuple[str, ...]:
    cleaned = [clean_whitespace(option) for option in options]
    cleaned = [option for option in cleaned if option]
    if not 2 <= len(cleaned) <= 4:
        raise ConfigError(
            f"A poll needs 2 to 4 options. This one has {len(cleaned)}."
        )
    for option in cleaned:
        if len(option) > OPTION_LIMIT:
            raise ConfigError(
                f'Poll option "{option}" is {len(option)} characters. '
                f"Each option must be {OPTION_LIMIT} or fewer."
            )
    folded = [option.casefold() for option in cleaned]
    if len(set(folded)) != len(folded):
        raise ConfigError("Poll options must be different from each other.")
    return tuple(cleaned)


def poll_weight(text: str, options: tuple[str, ...] | list[str]) -> int:
    """Characters in the post plus the poll labels.

    X counts the post toward 280 and limits each label to 25. This project
    also keeps the post and the labels together inside 280.
    """
    return len(text) + sum(len(option) for option in options)


def poll_fits(text: str, options: tuple[str, ...] | list[str], limit: int = POLL_LIMIT) -> bool:
    if len(text) > limit:
        return False
    if any(len(option) > OPTION_LIMIT for option in options):
        return False
    return poll_weight(text, options) <= limit


def lists_lettered_choices(text: str) -> bool:
    return _LETTERED.search(text) is not None


def fit_poll_option(label: str) -> str:
    """Shorten one label to the 25-character poll limit."""
    text = clean_whitespace(label)
    if len(text) <= OPTION_LIMIT:
        return text
    cut = text[:OPTION_LIMIT]
    if " " in cut:
        shorter = cut.rsplit(" ", 1)[0].rstrip(" .,;:-")
        if len(shorter) >= 8:
            cut = shorter
    return cut[:OPTION_LIMIT].rstrip(" .,;:-")


def choose_poll_winner(
    poll: PollSnapshot,
    rng: random.Random,
    no_votes: str,
) -> tuple[str | None, str]:
    """Pick the winning label.

    Most votes wins. A tie goes to the earlier option (lower position).
    Zero votes returns `(None, "nudge")` when no_votes is nudge, otherwise a
    random option and `"random"`.
    """
    if poll.is_open:
        raise ConfigError("The poll is still open.")
    if not poll.options:
        raise ConfigError("The closed poll has no options.")
    total = sum(max(option.votes, 0) for option in poll.options)
    ordered = tuple(sorted(poll.options, key=lambda option: option.position))
    if total <= 0:
        if no_votes == "nudge":
            return None, "nudge"
        return rng.choice(list(ordered)).label, "random"
    winner = min(ordered, key=lambda option: (-option.votes, option.position))
    leaders = [option for option in ordered if option.votes == winner.votes]
    how = "tie" if len(leaders) > 1 else "votes"
    return winner.label, how
