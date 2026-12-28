"""Top stories from api.thenewsapi.com.

The basic plan returns at most 25 stories per request. A fresh cache file is
served as-is, and a failed request falls back to the last saved stories.
cache_hours 0 skips that freshness cache: nothing is read, written, or reused.
A missed connection still uses the last response saved in cache/api.yaml.
Asking for fewer stories shortens a longer saved response instead of spending
a call. The token is never written to the cache or included in an error message.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from piherald.api_cache import remember, saved_payload
from piherald.config import MAX_STORIES, NewsRow
from piherald.http_client import HEADERS
from piherald.quota import QuotaError, take

_ENDPOINT = "https://api.thenewsapi.com/v1/news"
_STORY_GAP = "    •    "

_COUNTRIES = {
    "us": "us",
    "usa": "us",
    "united states": "us",
    "united states of america": "us",
    "america": "us",
    "italy": "it",
    "italia": "it",
    "it": "it",
    "united kingdom": "gb",
    "uk": "gb",
    "great britain": "gb",
    "britain": "gb",
    "england": "gb",
    "gb": "gb",
    "france": "fr",
    "fr": "fr",
    "germany": "de",
    "deutschland": "de",
    "de": "de",
    "spain": "es",
    "espana": "es",
    "españa": "es",
    "es": "es",
    "canada": "ca",
    "ca": "ca",
    "australia": "au",
    "au": "au",
    "japan": "jp",
    "jp": "jp",
    "mexico": "mx",
    "méxico": "mx",
    "mx": "mx",
    "brazil": "br",
    "brasil": "br",
    "br": "br",
    "india": "in",
    "in": "in",
    "china": "cn",
    "cn": "cn",
    "netherlands": "nl",
    "nl": "nl",
    "sweden": "se",
    "se": "se",
    "norway": "no",
    "no": "no",
    "denmark": "dk",
    "dk": "dk",
    "portugal": "pt",
    "pt": "pt",
    "ireland": "ie",
    "ie": "ie",
    "new zealand": "nz",
    "nz": "nz",
    "switzerland": "ch",
    "ch": "ch",
    "austria": "at",
    "at": "at",
    "belgium": "be",
    "be": "be",
    "poland": "pl",
    "pl": "pl",
    "greece": "gr",
    "gr": "gr",
    "south korea": "kr",
    "korea": "kr",
    "kr": "kr",
    "russia": "ru",
    "ru": "ru",
    "ukraine": "ua",
    "ua": "ua",
    "turkey": "tr",
    "türkiye": "tr",
    "tr": "tr",
    "argentina": "ar",
    "ar": "ar",
    "south africa": "za",
    "za": "za",
}

_LANGUAGES = {
    "en": "en",
    "english": "en",
    "it": "it",
    "italian": "it",
    "italiano": "it",
    "es": "es",
    "spanish": "es",
    "español": "es",
    "espanol": "es",
    "fr": "fr",
    "french": "fr",
    "français": "fr",
    "francais": "fr",
    "de": "de",
    "german": "de",
    "deutsch": "de",
    "pt": "pt",
    "portuguese": "pt",
    "nl": "nl",
    "dutch": "nl",
    "sv": "sv",
    "swedish": "sv",
    "no": "no",
    "norwegian": "no",
    "da": "da",
    "danish": "da",
    "pl": "pl",
    "polish": "pl",
    "ja": "ja",
    "japanese": "ja",
    "zh": "zh",
    "chinese": "zh",
    "ko": "ko",
    "korean": "ko",
    "ru": "ru",
    "russian": "ru",
    "ar": "ar",
    "arabic": "ar",
    "uk": "uk",
    "ukrainian": "uk",
    "tr": "tr",
    "turkish": "tr",
    "el": "el",
    "greek": "el",
    "hi": "hi",
    "hindi": "hi",
}


class NewsError(Exception):
    """A news request failed in a way the ticker can show."""


@dataclass(frozen=True)
class Headline:
    title: str
    source: str


def locale_code(country: str) -> str:
    key = _key(country)
    if key in _COUNTRIES:
        return _COUNTRIES[key]
    if len(key) == 2 and key.isalpha():
        return key
    raise ValueError(country)


def language_code(language: str) -> str:
    key = _key(language)
    if key in _LANGUAGES:
        return _LANGUAGES[key]
    if len(key) == 2 and key.isalpha():
        return key
    raise ValueError(language)


def headlines_from_payload(payload: object) -> list[Headline]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if not isinstance(data, list):
        return []
    headlines: list[Headline] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if not isinstance(title, str):
            continue
        title = _clean(title)
        if not title:
            continue
        source = item.get("source")
        source = _clean(source) if isinstance(source, str) else ""
        headlines.append(Headline(title, source))
    return headlines


def story_line(headlines: list[Headline]) -> str:
    parts: list[str] = []
    for item in headlines:
        title = _clean(item.title)
        if not title:
            continue
        source = _clean(item.source)
        parts.append(f"{title}  —  {source}" if source else title)
    return _STORY_GAP.join(parts)


def news_refresh_seconds(cache_hours: int, refresh_minutes: int) -> int:
    """How often to fetch news.

    A cache of zero hours follows the weather refresh, and every one of those
    fetches calls the API. A positive cache waits out that many hours.
    """
    if cache_hours <= 0:
        return max(1, int(refresh_minutes)) * 60
    return int(cache_hours) * 3600


def load_stories(
    token: str,
    row: NewsRow,
    cache_dir: Path,
    cache_hours: float,
    *,
    now: float | None = None,
    getter=None,
    cache_only: bool = False,
) -> list[Headline]:
    """Return stories for one ticker, using the disk cache when it is fresh.

    ``cache_hours`` of 0 does not read, write, or reuse the cache.
    ``cache_only`` never calls the network. A saved response is used even
    after ``cache_hours``. A response saved for more stories is shortened
    to ``row.stories``. A shorter saved response is not treated as complete.
    ``cache_only`` still shows that shorter list, because nothing new can
    be fetched.
    """
    moment = time.time() if now is None else now
    caching = float(cache_hours) > 0
    saved = _saved_responses(cache_dir, row) if caching or cache_only else []
    # A longer saved response can be shortened. A shorter one cannot grow.
    cached = _choose_saved(saved, row.stories, allow_short=False)
    fallback = cached if cached is not None else _choose_saved(saved, row.stories, allow_short=True)
    if cache_only:
        if fallback is None:
            raise NewsError("No cached news for this ticker.")
        return fallback[1]
    max_age = float(cache_hours) * 3600
    if caching and cached is not None and moment - cached[0] < max_age:
        return cached[1]

    fetch = getter or fetch_payload
    try:
        _check_story_count(row)
        payload = fetch(token, row)
        if not isinstance(payload, dict):
            raise NewsError("The news service returned an unexpected document.")
        message = payload_error(payload)
        if message:
            raise NewsError(message)
        headlines = headlines_from_payload(payload)[: row.stories]
    except NewsError:
        if caching and fallback is not None:
            return fallback[1]
        raise
    except Exception:
        if caching and fallback is not None:
            return fallback[1]
        raise NewsError("The news service returned an error.") from None

    if caching:
        _write_cache(cache_file(cache_dir, row), row, headlines, moment)
    return headlines


def fetch_payload(token: str, row: NewsRow) -> dict:
    if row.kind not in ("top", "all"):
        raise NewsError("The news service returned an error.")
    _check_story_count(row)
    try:
        take("news")
    except QuotaError as exc:
        raise NewsError(str(exc)) from None
    return _request_json(f"{_ENDPOINT}/{row.kind}", request_params(token, row))


def request_params(token: str, row: NewsRow) -> dict:
    """Query string for one ticker. ``limit`` is the row's story count."""
    _check_story_count(row)
    return {
        "api_token": token,
        "locale": row.locale,
        "language": row.language,
        "limit": row.stories,
    }


def payload_error(payload: dict) -> str | None:
    error = payload.get("error")
    if not error:
        return None
    code = ""
    if isinstance(error, dict):
        code = str(error.get("code") or "").lower()
    if code in {"invalid_api_token", "unauthorized", "401", "403"}:
        return "The thenewsapi token was rejected."
    if "limit" in code or code in {"402", "429", "usage_limit_reached"}:
        return "The news service rate limit was reached."
    return "The news service returned an error."


def cache_file(cache_dir: Path, row: NewsRow) -> Path:
    digest = hashlib.sha256(news_query(row).encode("utf-8")).hexdigest()[:24]
    return cache_dir / f"{digest}.json"


def news_query(row: NewsRow) -> str:
    """Identity of one saved response, including how many stories it asked for.

    A one-story response must not be reused when the row asks for more.
    """
    return f"{row.kind}|{row.locale}|{row.language}|{row.stories}"


def _request_json(url: str, params: dict) -> dict:
    try:
        response = requests.get(url, params=params, headers=HEADERS, timeout=12)
    except requests.Timeout:
        return _saved_news(url, params, NewsError("The news request timed out."))
    except requests.RequestException:
        return _saved_news(url, params, NewsError("The news service is unreachable."))
    if response.status_code in (401, 403):
        raise NewsError("The thenewsapi token was rejected.")
    if response.status_code in (402, 429):
        raise NewsError("The news service rate limit was reached.")
    if response.status_code >= 400:
        raise NewsError("The news service returned an error.")
    try:
        payload = response.json()
    except ValueError:
        raise NewsError("The news service returned something that was not JSON.") from None
    if not isinstance(payload, dict):
        raise NewsError("The news service returned an unexpected document.")
    remember(url, params, payload)
    return payload


def _saved_news(url: str, params: dict, exc: NewsError) -> dict:
    """A missed news call uses the last saved response. A rejected token does not."""
    saved = saved_payload(url, params, str(exc))
    if not isinstance(saved, dict):
        raise exc
    return saved


def _check_story_count(row: NewsRow) -> None:
    count = row.stories
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_STORIES:
        raise NewsError(
            f"A ticker shows between 1 and {MAX_STORIES} stories. "
            f"{MAX_STORIES} is the basic-plan maximum."
        )


def _saved_responses(cache_dir: Path, row: NewsRow) -> list[tuple[float, list[Headline], int]]:
    """Every saved response for this ticker: time, stories, and the limit asked."""
    if not cache_dir.is_dir():
        return []
    prefix = f"{row.kind}|{row.locale}|{row.language}|"
    found: list[tuple[float, list[Headline], int]] = []
    for path in cache_dir.glob("*.json"):
        saved = _load_saved(path)
        if saved is None:
            continue
        fetched_at, headlines, query = saved
        if not query.startswith(prefix):
            continue
        limit_text = query[len(prefix) :]
        if not limit_text.isdigit():
            continue
        found.append((fetched_at, headlines, int(limit_text)))
    return found


def _choose_saved(
    saved: list[tuple[float, list[Headline], int]],
    stories: int,
    *,
    allow_short: bool,
) -> tuple[float, list[Headline]] | None:
    enough = [item for item in saved if item[2] >= stories]
    if enough:
        fetched_at, headlines, _limit = max(enough, key=lambda item: (item[0], item[2]))
        return fetched_at, headlines[:stories]
    if not allow_short or not saved:
        return None
    fetched_at, headlines, _limit = max(saved, key=lambda item: (len(item[1]), item[0]))
    return fetched_at, headlines[:stories]


def _load_saved(path: Path) -> tuple[float, list[Headline], str] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    query = payload.get("query")
    if not isinstance(query, str) or not query:
        return None
    try:
        fetched_at = float(payload["fetched_at"])
    except (KeyError, TypeError, ValueError):
        return None
    stories = payload.get("stories")
    if not isinstance(stories, list):
        return None
    headlines: list[Headline] = []
    for item in stories:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        source = item.get("source")
        source = source.strip() if isinstance(source, str) else ""
        headlines.append(Headline(title.strip(), source))
    return fetched_at, headlines, query


def _write_cache(path: Path, row: NewsRow, headlines: list[Headline], fetched_at: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "fetched_at": fetched_at,
        "query": news_query(row),
        "stories": [{"title": item.title, "source": item.source} for item in headlines],
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(body), encoding="utf-8")
    temporary.replace(path)


def _key(value: str) -> str:
    return " ".join(value.strip().lower().replace(".", "").split())


def _clean(value: str) -> str:
    return " ".join(value.replace("\u00a0", " ").split())
