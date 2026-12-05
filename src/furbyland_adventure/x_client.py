"""Small X API v2 client using an OAuth 1.0a session.

HTTP errors become XApiError messages. Callers never see a raw traceback
for a 401, 403, or 429.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import requests
from requests_oauthlib import OAuth1Session

from furbyland_adventure.config import Settings
from furbyland_adventure.errors import XApiError
from furbyland_adventure.polls import PollChoice, PollSnapshot
from furbyland_adventure.replies import Reply

_MAX_PAGES = 10
_TWEET_FIELDS = (
    "id,text,author_id,created_at,public_metrics,conversation_id,referenced_tweets"
)


@dataclass(frozen=True)
class User:
    id: str
    username: str
    name: str


@dataclass(frozen=True)
class ReadResult:
    replies: list[Reply]
    posts_read: int
    source: str
    fallback_used: bool


def redact(text: str, secrets: list[str]) -> str:
    redacted = text
    for secret in secrets:
        if secret and len(secret) >= 6:
            redacted = redacted.replace(secret, "[redacted]")
    return redacted


def build_x_client(settings: Settings) -> XClient:
    session = OAuth1Session(
        settings.api_key,
        client_secret=settings.api_secret,
        resource_owner_key=settings.access_token,
        resource_owner_secret=settings.access_token_secret,
    )
    return XClient(session, api_base=settings.api_base, secrets=settings.secret_values())


class XClient:
    def __init__(
        self,
        session: object,
        api_base: str = "https://api.x.com",
        secrets: list[str] | None = None,
    ) -> None:
        self.session = session
        self.api_base = api_base.rstrip("/")
        self.secrets = list(secrets or [])

    def get_me(self) -> User:
        payload = self._request(
            "GET",
            "/2/users/me",
            params={"user.fields": "id,name,username"},
            purpose="confirm the signed-in account",
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data.get("id") or not data.get("username"):
            raise XApiError("X did not return an account id and username from GET /2/users/me.")
        return User(
            id=str(data["id"]),
            username=str(data["username"]),
            name=str(data.get("name") or data["username"]),
        )

    def post_tweet(
        self,
        text: str,
        reply_to: str | None,
        poll: dict | None = None,
    ) -> tuple[str, str | None]:
        if len(text) > 280:
            raise XApiError("Refusing to post a chapter longer than 280 characters.")
        body: dict = {"text": text}
        if reply_to:
            body["reply"] = {"in_reply_to_tweet_id": reply_to}
        if poll:
            body["poll"] = {
                "options": list(poll["options"]),
                "duration_minutes": int(poll["duration_minutes"]),
            }
        payload = self._request("POST", "/2/tweets", json=body, purpose="post a chapter")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data.get("id"):
            raise XApiError("X accepted the post but did not return an id. Nothing was saved.")
        tweet_id = str(data["id"])
        poll_id = _poll_id_from_tweet(data)
        if poll and not poll_id:
            poll_id = self.get_poll(tweet_id).id
        return tweet_id, poll_id

    def post_thread(
        self,
        segments: list[str],
        reply_to: str | None,
        allowed_reply_ids: set[str] | None = None,
        poll: dict | None = None,
    ) -> tuple[list[str], str | None]:
        """Post a top-level update or a reply only to this account's own posts.

        Pay-per-use X allows a reply when the account is the author or is
        mentioned. This bot never replies to a player. `reply_to` is either
        omitted (a new post) or one of `allowed_reply_ids` (a post we wrote).
        Later parts of a self-thread reply to the part just posted.
        """
        if not segments:
            raise XApiError("There is no text to post.")
        allowed = set(allowed_reply_ids or [])
        if reply_to is not None and reply_to not in allowed:
            raise XApiError(
                "Refusing to reply. This account only replies to its own posts, "
                f"and {reply_to} is not one of them. Player replies are ideas, not targets."
            )
        ids: list[str] = []
        parent = reply_to
        poll_id: str | None = None
        last = len(segments) - 1
        for index, segment in enumerate(segments):
            try:
                post_id, created_poll = self.post_tweet(
                    segment,
                    parent,
                    poll if index == last else None,
                )
            except XApiError as exc:
                if not ids:
                    raise
                raise XApiError(
                    f"{exc} Posted {len(ids)} of {len(segments)} parts "
                    f"(ids: {', '.join(ids)}). The state file was not updated."
                ) from exc
            ids.append(post_id)
            if created_poll:
                poll_id = created_poll
            allowed.add(post_id)
            parent = post_id
        return ids, poll_id

    def get_poll(self, tweet_id: str) -> PollSnapshot:
        payload = self._request(
            "GET",
            f"/2/tweets/{tweet_id}",
            params={
                "expansions": "attachments.poll_ids",
                "poll.fields": "options,voting_status,end_datetime",
            },
            purpose="read the chapter poll",
        )
        return _parse_poll(payload, tweet_id)

    def delete_tweet(self, tweet_id: str) -> None:
        try:
            self._request("DELETE", f"/2/tweets/{tweet_id}", purpose="delete a story post")
        except XApiError as exc:
            if exc.status_code == 404:
                return
            raise

    def read_story_replies(
        self,
        *,
        user_id: str,
        conversation_id: str,
        after: str,
        own_user_id: str,
        own_post_ids: set[str],
        max_reads: int,
        search_fallback: bool,
    ) -> ReadResult:
        """Read replies from the mentions timeline, optionally falling back to search.

        Mentions are owned reads. Replies to the Queen's posts mention her, so
        they show up here. They are then kept only when they belong to this
        story's conversation and were created after the latest chapter.
        Recent search is more expensive and stays off unless `search_fallback`
        is set and mentions produced nothing usable.
        """
        mention_posts, read_count = self._collect(
            f"/2/users/{user_id}/mentions",
            {
                "tweet.fields": _TWEET_FIELDS,
                "expansions": "author_id",
                "user.fields": "id,username,name",
            },
            purpose="read mentions",
            token_param="pagination_token",
            max_reads=max_reads,
        )
        replies = _filter_story_replies(
            mention_posts,
            conversation_id=conversation_id,
            after=after,
            own_user_id=own_user_id,
            own_post_ids=own_post_ids,
        )
        if replies or not search_fallback:
            return ReadResult(replies, read_count, "mentions", False)
        remaining = max_reads - read_count
        if remaining < 5:
            return ReadResult([], read_count, "mentions", False)
        search_posts, search_read = self._collect(
            "/2/tweets/search/recent",
            {
                "query": f"conversation_id:{conversation_id} is:reply -is:retweet",
                "tweet.fields": _TWEET_FIELDS,
                "expansions": "author_id",
                "user.fields": "id,username,name",
            },
            purpose="read replies",
            token_param="next_token",
            max_reads=remaining,
        )
        replies = _filter_story_replies(
            search_posts,
            conversation_id=conversation_id,
            after=after,
            own_user_id=own_user_id,
            own_post_ids=own_post_ids,
        )
        return ReadResult(replies, read_count + search_read, "search", True)

    def _collect(
        self,
        path: str,
        params: dict,
        *,
        purpose: str,
        token_param: str,
        max_reads: int,
    ) -> tuple[list[Reply], int]:
        found: list[Reply] = []
        read_count = 0
        token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(_MAX_PAGES):
            remaining = max_reads - read_count
            if remaining < 5:
                break
            page_params = dict(params)
            page_params["max_results"] = min(100, remaining)
            if token:
                page_params[token_param] = token
            payload = self._request("GET", path, params=page_params, purpose=purpose)
            page = _replies_from_page(payload)
            found.extend(page)
            read_count += len(payload.get("data") or [])
            if read_count >= max_reads:
                break
            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            next_token = meta.get("next_token") if isinstance(meta, dict) else None
            if not next_token or str(next_token) in seen_tokens:
                break
            seen_tokens.add(str(next_token))
            token = str(next_token)
        return found, read_count

    def _request(self, method: str, path: str, purpose: str, **kwargs: object) -> dict:
        url = f"{self.api_base}{path}"
        kwargs.setdefault("timeout", 30)
        try:
            if method == "GET":
                response = self.session.get(url, **kwargs)  # type: ignore[attr-defined]
            elif method == "POST":
                response = self.session.post(url, **kwargs)  # type: ignore[attr-defined]
            elif method == "DELETE":
                response = self.session.delete(url, **kwargs)  # type: ignore[attr-defined]
            else:
                raise XApiError(f"Unsupported HTTP method {method}.")
        except requests.RequestException as exc:
            raise XApiError(
                f"Could not reach X while trying to {purpose}. "
                f"Check the network and try again. ({exc.__class__.__name__})"
            ) from exc
        return self._interpret(response, purpose)

    def _interpret(self, response: object, purpose: str) -> dict:
        status = int(getattr(response, "status_code", 0) or 0)
        payload = _read_payload(response)
        headers = getattr(response, "headers", {}) or {}
        if status == 401:
            raise XApiError(self._message_401(payload), status_code=401)
        if status == 403:
            raise XApiError(self._message_403(payload, purpose), status_code=403)
        if status == 429:
            raise XApiError(self._message_429(headers), status_code=429)
        if status >= 400 or payload is None:
            detail = self._safe(_api_detail(payload)) or _body_snippet(response)
            raise XApiError(
                f"X returned HTTP {status} while trying to {purpose}. {detail}".strip(),
                status_code=status or None,
            )
        if payload.get("errors") and "data" not in payload and not payload.get("meta"):
            detail = self._safe(_api_detail(payload)) or "X returned an error."
            raise XApiError(f"X returned an error while trying to {purpose}. {detail}")
        return payload

    def _message_401(self, payload: dict | None) -> str:
        detail = self._safe(_api_detail(payload)) or "none"
        return (
            "X rejected these credentials (HTTP 401). "
            "Check X_API_KEY, X_API_SECRET, ADVENTURE_ACCESS_TOKEN, and "
            "ADVENTURE_ACCESS_TOKEN_SECRET. The key and the tokens have to come "
            "from the same app. If you reset the app secret or its permissions, "
            "run `adventure auth` again. This tool never prints the consumer secret. "
            f"Detail: {detail}."
        )

    def _message_403(self, payload: dict | None, purpose: str) -> str:
        detail = self._safe(_api_detail(payload))
        lowered = detail.lower()
        if "duplicate" in lowered:
            extra = (
                "This text was already posted. Run `adventure status` and "
                "do not post the same chapter again."
            )
        elif purpose == "read mentions":
            extra = (
                "Reading replies uses GET /2/users/:id/mentions, an owned read on "
                "the pay-per-use plan. Confirm ADVENTURE_ACCESS_TOKEN and "
                "ADVENTURE_ACCESS_TOKEN_SECRET are @QueenOfFurbies's existing "
                "OAuth 1.0a user tokens from this app, with Read and Write."
            )
        elif purpose == "read replies":
            extra = (
                "Recent search is only the fallback (ADVENTURE_SEARCH_FALLBACK) "
                "and costs more per post than mentions. Leave it off unless mentions "
                "are empty and you accept that cost. The app still needs the Queen's "
                "user tokens on the pay-per-use plan."
            )
        else:
            extra = (
                "Confirm the app permission is Read and Write, and that these "
                "access tokens were created after that permission was saved. "
                "If you changed permissions, run `adventure auth` again."
            )
        return (
            f"X refused the request (HTTP 403) while trying to {purpose}. {extra} "
            f"Detail: {detail or 'none'}."
        )

    def _message_429(self, headers: object) -> str:
        reset = _header(headers, "x-rate-limit-reset")
        if reset and reset.isdigit():
            stamp = datetime.fromtimestamp(int(reset), tz=timezone.utc)
            when = f" Wait until {stamp.strftime('%Y-%m-%d %H:%M:%S')} UTC (reset {reset})."
        else:
            when = " Wait a few minutes before trying again."
        return (
            "X rate limit reached (HTTP 429). Nothing further was posted."
            f"{when} Posting and searching have separate limits."
        )

    def _safe(self, text: str) -> str:
        return redact(text, self.secrets)[:300]


def _replies_from_page(payload: dict) -> list[Reply]:
    users = {}
    includes = payload.get("includes") if isinstance(payload, dict) else None
    if isinstance(includes, dict):
        for user in includes.get("users") or []:
            if isinstance(user, dict) and user.get("id"):
                users[str(user["id"])] = user
    found: list[Reply] = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        author_id = str(item.get("author_id") or "")
        metrics = item.get("public_metrics") if isinstance(item.get("public_metrics"), dict) else {}
        user = users.get(author_id, {})
        try:
            likes = int(metrics.get("like_count") or 0)
        except (TypeError, ValueError):
            likes = 0
        found.append(
            Reply(
                id=str(item.get("id") or ""),
                text=str(item.get("text") or ""),
                author_id=author_id,
                username=str(user.get("username") or "reader"),
                display_name=str(user.get("name") or "reader"),
                created_at=str(item.get("created_at") or ""),
                like_count=likes,
                replied_to_id=_replied_to_id(item),
                conversation_id=str(item.get("conversation_id") or ""),
            )
        )
    return found


def _filter_story_replies(
    replies: list[Reply],
    *,
    conversation_id: str,
    after: str,
    own_user_id: str,
    own_post_ids: set[str],
) -> list[Reply]:
    cutoff = _parse_time(after)
    kept: list[Reply] = []
    for reply in replies:
        if reply.author_id and reply.author_id == str(own_user_id):
            continue
        if reply.id in own_post_ids:
            continue
        if reply.conversation_id != conversation_id:
            continue
        if cutoff is not None:
            created = _parse_time(reply.created_at)
            if created is None or created <= cutoff:
                continue
        kept.append(reply)
    return kept


def _parse_time(value: str) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _replied_to_id(item: dict) -> str | None:
    for reference in item.get("referenced_tweets") or []:
        if isinstance(reference, dict) and reference.get("type") == "replied_to":
            reply_id = reference.get("id")
            return str(reply_id) if reply_id else None
    return None


def _read_payload(response: object) -> dict | None:
    try:
        data = response.json()  # type: ignore[attr-defined]
    except (ValueError, AttributeError):
        return None
    if isinstance(data, dict):
        return data
    return None


def _api_detail(payload: dict | None) -> str:
    if not isinstance(payload, dict):
        return ""
    parts: list[str] = []
    for key in ("title", "detail", "message", "reason"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    errors = payload.get("errors")
    if isinstance(errors, list):
        for item in errors[:3]:
            if isinstance(item, dict):
                message = item.get("message") or item.get("detail")
                if isinstance(message, str) and message.strip():
                    parts.append(message.strip())
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
    return " ".join(parts)


def _body_snippet(response: object) -> str:
    text = getattr(response, "text", "") or ""
    if not isinstance(text, str):
        return ""
    return text[:200]


def _poll_id_from_tweet(data: dict) -> str | None:
    attachments = data.get("attachments") if isinstance(data.get("attachments"), dict) else {}
    poll_ids = attachments.get("poll_ids") if isinstance(attachments, dict) else None
    if isinstance(poll_ids, list) and poll_ids:
        return str(poll_ids[0])
    if data.get("poll_id"):
        return str(data["poll_id"])
    return None


def _parse_poll(payload: dict, tweet_id: str) -> PollSnapshot:
    polls = []
    includes = payload.get("includes") if isinstance(payload.get("includes"), dict) else {}
    if isinstance(includes, dict):
        polls = [item for item in includes.get("polls") or [] if isinstance(item, dict)]
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    wanted = _poll_id_from_tweet(data) if isinstance(data, dict) else None
    chosen = None
    for poll in polls:
        if wanted is None or str(poll.get("id")) == wanted:
            chosen = poll
            break
    if chosen is None and polls:
        chosen = polls[0]
    if not isinstance(chosen, dict) or not chosen.get("id"):
        raise XApiError(
            f"Post {tweet_id} has no poll. The chapter needs a poll before advance can continue."
        )
    options: list[PollChoice] = []
    for item in chosen.get("options") or []:
        if not isinstance(item, dict):
            continue
        try:
            votes = int(item.get("votes") or 0)
        except (TypeError, ValueError):
            votes = 0
        try:
            position = int(item.get("position") or len(options) + 1)
        except (TypeError, ValueError):
            position = len(options) + 1
        label = str(item.get("label") or "").strip()
        if label:
            options.append(PollChoice(position=position, label=label, votes=votes))
    status = str(chosen.get("voting_status") or "open")
    end = chosen.get("end_datetime")
    return PollSnapshot(
        id=str(chosen["id"]),
        options=tuple(options),
        voting_status=status,
        end_datetime=str(end) if end else None,
    )


def _header(headers: object, name: str) -> str:
    if not hasattr(headers, "get"):
        return ""
    value = headers.get(name) or headers.get(name.title()) or headers.get(name.upper())
    return str(value) if value else ""
