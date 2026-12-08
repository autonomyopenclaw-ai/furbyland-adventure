"""Turn a premise and replies into the next post, then remember it."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timezone

from furbyland_adventure.polls import (
    choose_poll_winner,
    extract_poll_options,
    lists_lettered_choices,
    poll_fits,
    validate_poll_options,
)
from furbyland_adventure.config import Settings
from furbyland_adventure.errors import ConfigError, UsernameMismatch
from furbyland_adventure.replies import Reply, nudge_text, select_reply
from furbyland_adventure.safety import format_ignored, rejection_reason
from furbyland_adventure.state import (
    ChapterRecord,
    StateStore,
    StoryState,
    own_post_ids,
    story_started,
)
from furbyland_adventure.textutil import (
    credit_phrase,
    excerpt,
    extract_post_block_raw,
    fit_posts,
    idea_in_text,
    resolve_player_reply,
    roll_summary,
    safe_handle,
    scrub_mentions,
    split_own_thread,
)
from furbyland_adventure.writer import TemplateWriter, has_choice_menu
from furbyland_adventure.x_client import User, XClient

GENERIC_CHAPTER = (
    "The travelers take a kinder turn and wait for a better idea. What should happen next?"
)


@dataclass
class RunResult:
    action: str
    dry_run: bool
    message: str
    posts: list[str] = field(default_factory=list)
    post_ids: list[str] = field(default_factory=list)
    chapter: int = 0
    username: str = ""
    selected_reply_id: str | None = None
    ignored: dict[str, int] = field(default_factory=dict)
    poll_options: list[str] = field(default_factory=list)
    poll_minutes: int = 0


class Adventure:
    def __init__(
        self,
        settings: Settings,
        client: XClient | None,
        writer: object,
        store: StateStore,
        now=None,
        rng: random.Random | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        self.writer = writer
        self.template = TemplateWriter()
        self.store = store
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.rng = rng

    def start(self, premise: str, *, dry_run: bool, force: bool = False) -> RunResult:
        del force  # A second opening is never posted, even if a caller asks.
        state = self.store.load()
        if story_started(state):
            raise ConfigError(
                "A story is already started "
                f"(chapter {state.chapter}, post {state.current_post_id}). "
                "Refusing to post another opening. `adventure start` does not post "
                "while state/story.json shows a story in progress."
            )
        segments, summary, source, poll_options = self._opening_segments(premise)
        if dry_run:
            return RunResult(
                action="start",
                dry_run=True,
                posts=segments,
                chapter=1,
                poll_options=list(poll_options),
                poll_minutes=self.settings.poll_minutes if poll_options else 0,
                message=(
                    "Dry run: nothing will be posted and the state file will not change.\n"
                    f"Writer: {source}.\n"
                    f"{self._progress(1)}."
                ),
            )
        me = require_user(self._client(), self.settings.username)
        ids, poll_id = self._client().post_thread(
            segments,
            reply_to=None,
            allowed_reply_ids=set(),
            poll=self._poll_payload(poll_options),
        )
        created_at = self._iso()
        new_state = StoryState(
            version=1,
            chapter=1,
            current_post_id=ids[-1],
            thread_root_id=ids[0],
            conversation_id=ids[0],
            chapter_post_ids=list(ids),
            current_poll_id=poll_id,
            current_poll_options=list(poll_options),
            offered_options=list(poll_options),
            summary=summary,
            chapters=[
                ChapterRecord(
                    number=1,
                    post_ids=ids,
                    text="\n\n".join(segments),
                    created_at=created_at,
                    poll_id=poll_id,
                    poll_options=list(poll_options),
                )
            ],
            username=me.username,
            updated_at=created_at,
        )
        self.store.save(new_state)
        return RunResult(
            action="start",
            dry_run=False,
            posts=segments,
            post_ids=ids,
            chapter=1,
            username=me.username,
            poll_options=list(poll_options),
            poll_minutes=self.settings.poll_minutes if poll_options else 0,
            message=(
                f"Posted chapter 1 as @{me.username}. "
                f"State saved to {self.settings.state_path}."
            ),
        )

    def advance(self, *, dry_run: bool) -> RunResult:
        state = self.store.load()
        if state.status == "finished":
            return RunResult(
                action="finished",
                dry_run=dry_run,
                chapter=state.chapter,
                message=(
                    f"The story is finished ({self._progress(state.chapter)}). "
                    "No further chapter will be posted."
                ),
            )
        conversation_id = state.conversation_id or state.thread_root_id
        if state.chapter < 1 or not state.current_post_id or not conversation_id:
            raise ConfigError(
                "There is no story yet. Edit the premise and run `adventure start` first."
            )
        me = require_user(self._client(), self.settings.username)
        ours = set(own_post_ids(state))
        if state.current_post_id not in ours:
            raise ConfigError(
                "The latest chapter post is not in chapter_post_ids, so this run "
                "will not reply. Fix state/story.json before advancing."
            )
        if self.settings.voting == "poll":
            return self._advance_poll(state, dry_run=dry_run, me=me, ours=ours)
        read = self._client().read_story_replies(
            user_id=me.id,
            conversation_id=conversation_id,
            after=state.chapters[-1].created_at if state.chapters else "",
            own_user_id=me.id,
            own_post_ids=ours,
            max_reads=self.settings.max_reads,
            search_fallback=self.settings.search_fallback,
        )
        fetched = read.replies
        read_note = (
            f"Read {read.posts_read} post(s) via {read.source}"
            + (" (recent-search fallback)." if read.fallback_used else " (mentions).")
        )
        kept: list[Reply] = []
        ignored: dict[str, int] = {}
        for reply in fetched:
            reason = rejection_reason(reply.text)
            if reason is None:
                kept.append(reply)
            else:
                ignored[reason] = ignored.get(reason, 0) + 1
        if not kept:
            return self._no_replies(
                state,
                dry_run=dry_run,
                ignored=ignored,
                username=me.username,
                read_note=read_note,
            )
        chosen = select_reply(kept, self.settings.selection, self._rng())
        previous = state.chapters[-1].text if state.chapters else ""
        _letter, resolved_idea = resolve_player_reply(chosen.text, previous)
        allow_handle = safe_handle(chosen.username) if self.settings.credit_mentions else None
        credit = credit_phrase(resolved_idea, chosen.username, allow_handle is not None)
        if self._is_finale(state.chapter + 1):
            return self._publish_finale(
                state,
                dry_run=dry_run,
                me=me,
                ours=ours,
                winning=resolved_idea,
                note=f"reply {chosen.id}",
            )
        draft = self.writer.next_chapter(
            summary=state.summary,
            chapter_number=state.chapter + 1,
            suggestion=chosen.text,
            credit=credit,
            max_chars=self.settings.max_chars,
            allow_mentions=allow_handle is not None,
            previous_chapter=previous,
            total_chapters=self.settings.total_chapters,
            offered_options=list(state.offered_options),
        )
        segments = finalize_chapter(
            draft.text,
            max_chars=self.settings.max_chars,
            split=self.settings.split_long,
            allow_handle=allow_handle,
            scrub=True,
        )
        if not _chapter_ok(segments, resolved_idea, allow_handle):
            draft = self.template.next_chapter(
                summary=state.summary,
                chapter_number=state.chapter + 1,
                suggestion=chosen.text,
                credit=credit,
                max_chars=self.settings.max_chars,
                allow_mentions=allow_handle is not None,
                previous_chapter=previous,
                total_chapters=self.settings.total_chapters,
                offered_options=list(state.offered_options),
            )
            segments = finalize_chapter(
                draft.text,
                max_chars=self.settings.max_chars,
                split=self.settings.split_long,
                allow_handle=allow_handle,
                scrub=True,
            )
        summary = roll_summary(state.summary, draft.summary)
        new_chapter = state.chapter + 1
        ignored_note = format_ignored(ignored)
        choice = (
            f"reply {chosen.id} by @{chosen.username} "
            f"({chosen.like_count} likes, {self.settings.selection})"
        )
        if dry_run:
            return RunResult(
                action="advance",
                dry_run=True,
                posts=segments,
                chapter=new_chapter,
                username=me.username,
                selected_reply_id=chosen.id,
                ignored=ignored,
                message=(
                    "Dry run: nothing will be posted and the state file will not change.\n"
                    f"{read_note} Usable replies: {len(kept)}. {ignored_note}"
                    f"Would continue from {choice}.\n"
                    f"Writer: {draft.source}.\n"
                    f"{self._progress(new_chapter)}."
                ),
            )
        ids, _poll_id = self._client().post_thread(
            segments,
            reply_to=state.current_post_id,
            allowed_reply_ids=ours,
        )
        state.chapter = new_chapter
        state.current_post_id = ids[-1]
        state.conversation_id = conversation_id
        for post_id in ids:
            if post_id not in state.chapter_post_ids:
                state.chapter_post_ids.append(post_id)
        state.summary = summary
        state.nudged_chapter = None
        state.last_nudge_post_id = None
        state.username = me.username
        state.updated_at = self._iso()
        state.chapters.append(
            ChapterRecord(
                number=new_chapter,
                post_ids=ids,
                text="\n\n".join(segments),
                created_at=state.updated_at,
                chosen_reply_id=chosen.id,
                idea=excerpt(resolved_idea, 120),
                credit=credit,
            )
        )
        self.store.save(state)
        warning = getattr(self.writer, "last_warning", "")
        extra = f" {warning}" if warning else ""
        return RunResult(
            action="advance",
            dry_run=False,
            posts=segments,
            post_ids=ids,
            chapter=new_chapter,
            username=me.username,
            selected_reply_id=chosen.id,
            ignored=ignored,
            message=(
                f"Posted chapter {new_chapter} as @{me.username} from {choice}. "
                f"{read_note} {ignored_note}State saved to {self.settings.state_path}.{extra}"
            ),
        )

    def _no_replies(
        self,
        state: StoryState,
        *,
        dry_run: bool,
        ignored: dict[str, int],
        username: str,
        read_note: str,
    ) -> RunResult:
        ignored_note = format_ignored(ignored)
        already_nudged = state.nudged_chapter == state.chapter
        if self.settings.no_replies == "skip" or already_nudged:
            if self.settings.no_replies == "skip":
                why = "ADVENTURE_NO_REPLIES=skip, so nothing was posted."
            else:
                why = "A nudge was already posted for this chapter, so nothing new was posted."
            return RunResult(
                action="skip",
                dry_run=dry_run,
                chapter=state.chapter,
                username=username,
                ignored=ignored,
                message=f"No usable replies. {read_note} {ignored_note}{why}",
            )
        segments = fit_posts(nudge_text(self.settings.selection), self.settings.max_chars, False)
        if dry_run:
            return RunResult(
                action="nudge",
                dry_run=True,
                posts=segments,
                chapter=state.chapter,
                username=username,
                ignored=ignored,
                message=(
                    "Dry run: nothing will be posted and the state file will not change.\n"
                    f"No usable replies. {read_note} {ignored_note}Would post a nudge."
                ),
            )
        ids, _poll_id = self._client().post_thread(
            segments,
            reply_to=state.current_post_id,
            allowed_reply_ids=set(own_post_ids(state)),
        )
        state.nudged_chapter = state.chapter
        state.last_nudge_post_id = ids[-1]
        for post_id in ids:
            if post_id not in state.chapter_post_ids:
                state.chapter_post_ids.append(post_id)
        state.updated_at = self._iso()
        state.username = username
        self.store.save(state)
        return RunResult(
            action="nudge",
            dry_run=False,
            posts=segments,
            post_ids=ids,
            chapter=state.chapter,
            username=username,
            ignored=ignored,
            message=(
                f"No usable replies. {read_note} {ignored_note}"
                "Posted a nudge and left the chapter where it is, "
                f"so later replies to it still count. State saved to {self.settings.state_path}."
            ),
        )

    def _publish_finale(
        self,
        state: StoryState,
        *,
        dry_run: bool,
        me,
        ours: set[str],
        winning: str,
        note: str,
    ) -> RunResult:
        next_number = state.chapter + 1
        draft = self.writer.finale(
            winning_choice=winning,
            summary=state.summary,
            chapter_number=next_number,
            total_chapters=self.settings.total_chapters,
            max_chars=self.settings.max_chars,
        )
        if not _finale_ok(draft.text, winning, self.settings.max_chars):
            draft = self.template.finale(
                winning_choice=winning,
                summary=state.summary,
                chapter_number=next_number,
                total_chapters=self.settings.total_chapters,
                max_chars=self.settings.max_chars,
            )
        progress = self._progress(next_number)
        if dry_run:
            return RunResult(
                action="finale",
                dry_run=True,
                posts=[draft.text],
                chapter=next_number,
                username=me.username,
                message=(
                    "Dry run: nothing will be posted and the state file will not change.\n"
                    f"Would post the finale, {progress}, from {note}.\n"
                    f"Writer: {draft.source}."
                ),
            )
        if state.chapters:
            state.chapters[-1].winning_option = winning
        ids, poll_id = self._client().post_thread(
            [draft.text],
            reply_to=state.current_post_id,
            allowed_reply_ids=ours,
            poll=None,
        )
        if poll_id:
            raise ConfigError("The finale was posted with a poll. Refusing to save that as the ending.")
        created_at = self._iso()
        state.chapter = next_number
        state.current_post_id = ids[-1]
        state.current_poll_id = None
        state.current_poll_options = []
        state.status = "finished"
        state.finished_at = created_at
        state.summary = roll_summary(state.summary, draft.summary)
        state.nudged_chapter = None
        state.last_nudge_post_id = None
        state.username = me.username
        state.updated_at = created_at
        for post_id in ids:
            if post_id not in state.chapter_post_ids:
                state.chapter_post_ids.append(post_id)
        state.chapters.append(
            ChapterRecord(
                number=next_number,
                post_ids=ids,
                text=draft.text,
                created_at=created_at,
                idea=winning,
                poll_options=[],
            )
        )
        self.store.save(state)
        return RunResult(
            action="finale",
            dry_run=False,
            posts=[draft.text],
            post_ids=ids,
            chapter=next_number,
            username=me.username,
            message=(
                f"Posted the finale, {progress}, as @{me.username}. "
                "The story is finished. "
                f"State saved to {self.settings.state_path}."
            ),
        )

    def _is_finale(self, next_chapter: int) -> bool:
        total = self.settings.total_chapters
        return total > 0 and next_chapter >= total

    def _progress(self, chapter: int) -> str:
        total = self.settings.total_chapters
        if total and chapter:
            return f"chapter {chapter} of {total}"
        if chapter:
            return f"chapter {chapter}"
        return "not started"

    def _opening_segments(self, premise: str) -> tuple[list[str], str, str, tuple[str, ...]]:
        raw = extract_post_block_raw(premise)
        options: tuple[str, ...] = ()
        if self.settings.voting == "poll":
            options = validate_poll_options(extract_poll_options(premise))
        if raw is not None:
            # The owner's post block is posted verbatim. Over 280 characters,
            # it becomes a short thread of replies to our own posts.
            segments = split_own_thread(raw, self.settings.max_chars)
            if options:
                self._require_poll_chapter(segments[-1], options)
            summary = excerpt(raw.replace("\n", " "), 240)
            return segments, summary, "the premise file", options
        draft = self.writer.opening(premise, self.settings.max_chars)
        segments = split_own_thread(draft.text, self.settings.max_chars)
        return segments, roll_summary("", draft.summary or segments[0]), draft.source, options

    def _advance_poll(self, state: StoryState, *, dry_run: bool, me, ours: set[str]) -> RunResult:
        poll = self._client().get_poll(state.current_post_id or "")
        if poll.is_open:
            when = f" until {poll.end_datetime}" if poll.end_datetime else ""
            return RunResult(
                action="wait",
                dry_run=dry_run,
                chapter=state.chapter,
                username=me.username,
                poll_options=[option.label for option in poll.options],
                message=(
                    f"Poll {poll.id} is still open{when}. "
                    "Nothing was posted and the state file was not changed."
                ),
            )
        label, how = choose_poll_winner(poll, self._rng(), self.settings.no_votes)
        if label is None:
            return self._no_replies(
                state,
                dry_run=dry_run,
                ignored={},
                username=me.username,
                read_note="The poll closed with no votes.",
            )
        previous = state.chapters[-1].text if state.chapters else ""
        credit = credit_phrase(label, "", False)
        if self._is_finale(state.chapter + 1):
            return self._publish_finale(
                state,
                dry_run=dry_run,
                me=me,
                ours=ours,
                winning=label,
                note=f"poll option ({how})",
            )
        draft = self.writer.next_chapter(
            summary=state.summary,
            chapter_number=state.chapter + 1,
            suggestion=label,
            credit=credit,
            max_chars=self.settings.max_chars,
            allow_mentions=False,
            previous_chapter=previous,
            voting="poll",
            total_chapters=self.settings.total_chapters,
            offered_options=list(state.offered_options),
        )
        options = draft.poll_options
        if not options or lists_lettered_choices(draft.text) or not poll_fits(draft.text, options, self.settings.max_chars):
            draft = self.template.next_chapter(
                summary=state.summary,
                chapter_number=state.chapter + 1,
                suggestion=label,
                credit=credit,
                max_chars=self.settings.max_chars,
                allow_mentions=False,
                previous_chapter=previous,
                voting="poll",
                total_chapters=self.settings.total_chapters,
                offered_options=list(state.offered_options),
            )
            options = draft.poll_options
        self._require_poll_chapter(draft.text, options)
        segments = [draft.text]
        if state.chapters:
            state.chapters[-1].winning_option = label
        choice = f'poll option "{label}" ({how})'
        if dry_run:
            return RunResult(
                action="advance",
                dry_run=True,
                posts=segments,
                chapter=state.chapter + 1,
                username=me.username,
                poll_options=list(options),
                poll_minutes=self.settings.poll_minutes,
                message=(
                    "Dry run: nothing will be posted and the state file will not change.\n"
                    f"Would continue from {choice}.\n"
                    f"Writer: {draft.source}.\n"
                    f"{self._progress(state.chapter + 1)}."
                ),
            )
        ids, poll_id = self._client().post_thread(
            segments,
            reply_to=state.current_post_id,
            allowed_reply_ids=ours,
            poll=self._poll_payload(options),
        )
        new_chapter = state.chapter + 1
        state.chapter = new_chapter
        state.current_post_id = ids[-1]
        state.current_poll_id = poll_id
        state.current_poll_options = list(options)
        for option in options:
            if option not in state.offered_options:
                state.offered_options.append(option)
        for post_id in ids:
            if post_id not in state.chapter_post_ids:
                state.chapter_post_ids.append(post_id)
        state.summary = roll_summary(state.summary, draft.summary)
        state.nudged_chapter = None
        state.last_nudge_post_id = None
        state.username = me.username
        state.updated_at = self._iso()
        state.chapters.append(
            ChapterRecord(
                number=new_chapter,
                post_ids=ids,
                text=draft.text,
                created_at=state.updated_at,
                idea=label,
                credit=credit,
                poll_id=poll_id,
                poll_options=list(options),
            )
        )
        self.store.save(state)
        return RunResult(
            action="advance",
            dry_run=False,
            posts=segments,
            post_ids=ids,
            chapter=new_chapter,
            username=me.username,
            poll_options=list(options),
            poll_minutes=self.settings.poll_minutes,
            message=(
                f"Posted chapter {new_chapter} as @{me.username} from {choice}. "
                f"State saved to {self.settings.state_path}."
            ),
        )

    def reset(self, *, dry_run: bool, delete_posts: bool) -> RunResult:
        state = self.store.load()
        ids = own_post_ids(state)
        if not story_started(state):
            return RunResult(
                action="reset",
                dry_run=dry_run,
                message="No story is saved. Nothing was changed.",
            )
        if dry_run:
            action = "delete those posts and clear" if delete_posts else "clear"
            listed = ", ".join(ids) if ids else "none"
            return RunResult(
                action="reset",
                dry_run=True,
                post_ids=ids,
                message=(
                    "Dry run: nothing will be deleted and the state file will not change.\n"
                    f"Would {action} state/story.json. Post ids: {listed}."
                ),
            )
        me = require_user(self._client(), self.settings.username)
        if delete_posts:
            for post_id in reversed(ids):
                self._client().delete_tweet(post_id)
        self.store.save(StoryState())
        deleted = f" Deleted {len(ids)} post(s)." if delete_posts else " Posts on X were left in place."
        return RunResult(
            action="reset",
            dry_run=False,
            post_ids=ids,
            username=me.username,
            message=(
                f"Cleared {self.settings.state_path}.{deleted} "
                "`adventure start` can post a new opening."
            ),
        )

    def _poll_payload(self, options: tuple[str, ...] | list[str]) -> dict | None:
        if self.settings.voting != "poll" or not options:
            return None
        return {
            "options": list(options),
            "duration_minutes": self.settings.poll_minutes,
        }

    def _require_poll_chapter(self, text: str, options: tuple[str, ...] | list[str]) -> None:
        if lists_lettered_choices(text):
            raise ConfigError("A poll chapter must not list A/B/C choices. Put them on the poll.")
        if "vote below" not in text.lower():
            raise ConfigError('A poll chapter must end with a "Vote below" line.')
        if not poll_fits(text, options, self.settings.max_chars):
            weight = len(text) + sum(len(option) for option in options)
            raise ConfigError(
                f"The chapter plus poll is {weight} characters. "
                f"The limit is {self.settings.max_chars}, and each option must be 25 or fewer."
            )

    def _client(self) -> XClient:
        if self.client is None:
            raise ConfigError(
                "This command needs X credentials. Set the variables in .env.example "
                "ADVENTURE_ACCESS_TOKEN and ADVENTURE_ACCESS_TOKEN_SECRET are "
                "@QueenOfFurbies's existing user tokens. A new PIN login is optional."
            )
        return self.client

    def _rng(self) -> random.Random:
        if self.rng is not None:
            return self.rng
        if self.settings.random_seed is None:
            return random.Random()
        return random.Random(self.settings.random_seed)

    def _iso(self) -> str:
        moment = self.now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.replace(microsecond=0).isoformat()


def require_user(client: XClient, expected: str) -> User:
    """Confirm GET /2/users/me before any post. Refuse if the handle differs."""
    if not expected:
        raise ConfigError(
            "Set ADVENTURE_USERNAME to the adventure account's handle before posting."
        )
    me = client.get_me()
    if me.username.lower() != expected.lstrip("@").lower():
        raise UsernameMismatch(
            f"Authenticated as @{me.username}, but ADVENTURE_USERNAME is "
            f"@{expected.lstrip('@')}. Refusing to post. The access tokens are for "
            "a different account. Put @QueenOfFurbies's existing OAuth 1.0a "
            "user tokens in ADVENTURE_ACCESS_TOKEN and ADVENTURE_ACCESS_TOKEN_SECRET. "
            "A new PIN login is only needed if those tokens are missing."
        )
    return me


def finalize_chapter(
    text: str,
    *,
    max_chars: int,
    split: bool,
    allow_handle: str | None,
    scrub: bool,
) -> list[str]:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if scrub:
        cleaned = scrub_mentions(cleaned, allow_handle)
        if rejection_reason(cleaned):
            cleaned = GENERIC_CHAPTER
    if len(cleaned) <= max_chars and has_choice_menu(cleaned):
        return [cleaned]
    if len(cleaned) <= max_chars and "?" in cleaned:
        return [cleaned]
    if split or "\n" in cleaned:
        parts = split_own_thread(cleaned, max_chars)
        if all(len(part) <= max_chars for part in parts):
            return parts
    return fit_posts(cleaned, max_chars, split)


def _finale_ok(text: str, winning: str, max_chars: int) -> bool:
    lowered = text.lower()
    if len(text) > max_chars or len(text) > 280:
        return False
    if "golden nugget" not in lowered or "thank" not in lowered:
        return False
    if lists_lettered_choices(text):
        return False
    short = excerpt(winning, 12).lower()
    return winning.lower() in lowered or (len(short) >= 4 and short in lowered)


def _chapter_ok(segments: list[str], idea: str, allow_handle: str | None) -> bool:
    text = "\n".join(segments)
    if not idea_in_text(text, idea):
        return False
    if not has_choice_menu(text):
        return False
    if allow_handle:
        return f"@{allow_handle.lower()}" in text.lower()
    return "@" not in text


def render_status(settings: Settings, state: StoryState) -> str:
    if state.chapter and settings.total_chapters:
        chapter_line = f"chapter {state.chapter} of {settings.total_chapters}"
    elif state.chapter:
        chapter_line = f"Chapter: {state.chapter}"
    else:
        chapter_line = "Chapter: not started"
    if state.status == "finished":
        chapter_line = f"{chapter_line} (story finished)"
    if settings.username:
        expected = f"Expected account: @{settings.username}"
    else:
        expected = "Expected account: not set (ADVENTURE_USERNAME)"
    lines = [
        f"State file: {settings.state_path}",
        expected,
        chapter_line,
        f"Selection: {settings.selection}",
        f"If nobody replies: {settings.no_replies}",
        f"Credit @mentions: {'yes' if settings.credit_mentions else 'no'}",
        (
            "Long chapters: split into a short thread"
            if settings.split_long
            else "Long chapters: shortened to one post"
        ),
        f"Writer: {settings.writer_label()}",
        f"Reply reads per run: {settings.max_reads} (mentions, $0.001 each)",
        (
            "Recent-search fallback: on"
            if settings.search_fallback
            else "Recent-search fallback: off"
        ),
    ]
    if state.conversation_id:
        lines.append(f"Conversation id: {state.conversation_id}")
    if state.chapter_post_ids:
        lines.append("Chapter post ids: " + ", ".join(state.chapter_post_ids))
    if state.current_post_id:
        handle = state.username or settings.username
        if handle:
            lines.append(f"Latest chapter: https://x.com/{handle}/status/{state.current_post_id}")
        else:
            lines.append(f"Latest chapter id: {state.current_post_id}")
    if state.thread_root_id and state.thread_root_id != state.current_post_id:
        lines.append(f"Thread root id: {state.thread_root_id}")
    if state.status == "finished" and state.finished_at:
        lines.append(f"Finished at: {state.finished_at}")
    if state.summary:
        lines.append(f"Summary: {state.summary}")
    if state.chapter and state.nudged_chapter == state.chapter:
        lines.append(
            "A nudge was already posted for this chapter. "
            "The bot is still waiting for a reply to the chapter itself."
        )
    return "\n".join(lines)
