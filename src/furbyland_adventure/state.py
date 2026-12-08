"""Story memory. The file holds post ids and a short summary, never secrets."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from furbyland_adventure.errors import ConfigError


@dataclass
class ChapterRecord:
    number: int
    post_ids: list[str]
    text: str
    created_at: str
    chosen_reply_id: str | None = None
    idea: str | None = None
    credit: str | None = None
    poll_id: str | None = None
    poll_options: list[str] = field(default_factory=list)
    winning_option: str | None = None

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "post_ids": list(self.post_ids),
            "text": self.text,
            "created_at": self.created_at,
            "chosen_reply_id": self.chosen_reply_id,
            "idea": self.idea,
            "credit": self.credit,
            "poll_id": self.poll_id,
            "poll_options": list(self.poll_options),
            "winning_option": self.winning_option,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> ChapterRecord:
        return cls(
            number=int(raw.get("number") or 0),
            post_ids=[str(item) for item in raw.get("post_ids") or []],
            text=str(raw.get("text") or ""),
            created_at=str(raw.get("created_at") or ""),
            chosen_reply_id=_optional_str(raw.get("chosen_reply_id")),
            idea=_optional_str(raw.get("idea")),
            credit=_optional_str(raw.get("credit")),
            poll_id=_optional_str(raw.get("poll_id")),
            poll_options=[str(item) for item in raw.get("poll_options") or [] if str(item).strip()],
            winning_option=_optional_str(raw.get("winning_option")),
        )


@dataclass
class StoryState:
    version: int = 1
    chapter: int = 0
    current_post_id: str | None = None
    thread_root_id: str | None = None
    conversation_id: str | None = None
    chapter_post_ids: list[str] = field(default_factory=list)
    current_poll_id: str | None = None
    current_poll_options: list[str] = field(default_factory=list)
    offered_options: list[str] = field(default_factory=list)
    summary: str = ""
    chapters: list[ChapterRecord] = field(default_factory=list)
    nudged_chapter: int | None = None
    last_nudge_post_id: str | None = None
    username: str | None = None
    updated_at: str | None = None
    status: str = ""
    finished_at: str | None = None

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "chapter": self.chapter,
            "current_post_id": self.current_post_id,
            "thread_root_id": self.thread_root_id,
            "conversation_id": self.conversation_id,
            "chapter_post_ids": list(self.chapter_post_ids),
            "current_poll_id": self.current_poll_id,
            "current_poll_options": list(self.current_poll_options),
            "offered_options": list(self.offered_options),
            "summary": self.summary,
            "chapters": [chapter.to_dict() for chapter in self.chapters],
            "nudged_chapter": self.nudged_chapter,
            "last_nudge_post_id": self.last_nudge_post_id,
            "username": self.username,
            "updated_at": self.updated_at,
            "status": self.status,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> StoryState:
        chapters = []
        for item in raw.get("chapters") or []:
            if isinstance(item, dict):
                chapters.append(ChapterRecord.from_dict(item))
        thread_root_id = _optional_str(raw.get("thread_root_id"))
        conversation_id = _optional_str(raw.get("conversation_id")) or thread_root_id
        chapter_post_ids = [str(item) for item in raw.get("chapter_post_ids") or [] if str(item).strip()]
        if not chapter_post_ids:
            for chapter in chapters:
                for post_id in chapter.post_ids:
                    if post_id not in chapter_post_ids:
                        chapter_post_ids.append(post_id)
            nudge_id = _optional_str(raw.get("last_nudge_post_id"))
            if nudge_id and nudge_id not in chapter_post_ids:
                chapter_post_ids.append(nudge_id)
        return cls(
            version=int(raw.get("version") or 1),
            chapter=int(raw.get("chapter") or 0),
            current_post_id=_optional_str(raw.get("current_post_id")),
            thread_root_id=thread_root_id,
            conversation_id=conversation_id,
            chapter_post_ids=chapter_post_ids,
            current_poll_id=_optional_str(raw.get("current_poll_id")),
            current_poll_options=[
                str(item) for item in raw.get("current_poll_options") or [] if str(item).strip()
            ],
            offered_options=_offered_options(raw, chapters),
            summary=str(raw.get("summary") or ""),
            chapters=chapters,
            nudged_chapter=_optional_int(raw.get("nudged_chapter")),
            last_nudge_post_id=_optional_str(raw.get("last_nudge_post_id")),
            username=_optional_str(raw.get("username")),
            updated_at=_optional_str(raw.get("updated_at")),
            status=_status(raw.get("status")),
            finished_at=_optional_str(raw.get("finished_at")),
        )


def story_started(state: StoryState) -> bool:
    """True when state/story.json already records an opening."""
    return bool(
        state.chapter
        or state.current_post_id
        or state.conversation_id
        or state.thread_root_id
        or state.chapter_post_ids
        or state.chapters
    )


def own_post_ids(state: StoryState) -> list[str]:
    """Every post id this bot has published for the current story."""
    found: list[str] = []

    def add(post_id: str | None) -> None:
        if post_id and post_id not in found:
            found.append(post_id)

    for post_id in state.chapter_post_ids:
        add(post_id)
    for chapter in state.chapters:
        for post_id in chapter.post_ids:
            add(post_id)
    add(state.thread_root_id)
    add(state.current_post_id)
    add(state.last_nudge_post_id)
    return found


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> StoryState:
        if not self.path.exists():
            return StoryState()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(
                f"State file {self.path} is not valid JSON ({exc}). "
                "Fix it, or move it aside, before running the bot again."
            ) from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"State file {self.path} must contain a JSON object.")
        return StoryState.from_dict(raw)

    def save(self, state: StoryState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state.to_dict(), indent=2, ensure_ascii=False) + "\n"
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(self.path)


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _offered_options(raw: dict, chapters: list[ChapterRecord]) -> list[str]:
    """Keep a list of every poll choice so far.

    Older save files have no offered_options. Recover whatever poll labels
    were stored on chapters and on the current poll.
    """
    if "offered_options" in raw and isinstance(raw.get("offered_options"), list):
        return [str(item).strip() for item in raw["offered_options"] if str(item).strip()]
    found: list[str] = []

    def add(text: str) -> None:
        cleaned = text.strip()
        if cleaned and cleaned not in found:
            found.append(cleaned)

    for chapter in chapters:
        for option in chapter.poll_options:
            add(option)
    for option in raw.get("current_poll_options") or []:
        add(str(option))
    return found


def _status(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip().lower()
    if text in {"", "in_progress", "finished"}:
        return text
    return ""


def _optional_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    return int(value)
