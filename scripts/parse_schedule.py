#!/usr/bin/env python3
"""Parse AI Week schedule events from a saved HTML page.

The parser intentionally uses only Python's standard library so it can run on a
large saved page without installing project dependencies. It first looks for
structured JSON embedded in script tags, then parses rendered session cards, then
falls back to a text-order scan when neither source exposes usable data.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import random
import re
import ssl
import time
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence


SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent if SCRIPT_DIR.name == "scripts" else SCRIPT_DIR
INPUT_DIR = PACKAGE_ROOT / "input"
OUTPUT_DATA_DIR = PACKAGE_ROOT / "output" / "data"
DEFAULT_HTML_PATH = INPUT_DIR / "schedule.html"
DEFAULT_JSON_PATH = OUTPUT_DATA_DIR / "events.json"
DEFAULT_CSV_PATH = OUTPUT_DATA_DIR / "events.csv"
DEFAULT_STATE_PATH = OUTPUT_DATA_DIR / "events_state.json"
DEFAULT_FINDINGS_PATH = OUTPUT_DATA_DIR / "schedule_findings.json"
FIELD_NAMES = (
    "date",
    "start_time",
    "end_time",
    "duration_minutes",
    "stage",
    "title",
    "speakers",
    "companies",
    "tags",
    "topics",
)
DATE_RE = re.compile(
    r"\b(?:(?P<iso>\d{4}-\d{2}-\d{2})|(?P<eu>\d{1,2}[/-]\d{1,2}[/-]\d{2,4}))\b"
)
TIME_RE = re.compile(
    r"(?<![+-])(?<!\d)(?P<hour>[01]?\d|2[0-3])[:.](?P<minute>[0-5]\d)"
    r"(?::[0-5]\d)?\s*(?P<period>am|pm)?\b",
    re.IGNORECASE,
)
LONG_DATE_RE = re.compile(
    r"\b(?:lunedi|lunedì|martedi|martedì|mercoledi|mercoledì|giovedi|giovedì|"
    r"venerdi|venerdì|sabato|domenica)?\s*"
    r"(?P<day>\d{1,2})\s+"
    r"(?P<month>gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|"
    r"settembre|ottobre|novembre|dicembre|january|february|march|april|may|"
    r"june|july|august|september|october|november|december)"
    r"(?:\s+(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)
MONTH_DAY_DATE_RE = re.compile(
    r"\b(?P<month>gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|"
    r"settembre|ottobre|novembre|dicembre|january|february|march|april|may|"
    r"june|july|august|september|october|november|december)"
    r"\s+(?P<day>\d{1,2})(?:,?\s+(?P<year>\d{4}))?\b",
    re.IGNORECASE,
)
DATE_WORD_RE = re.compile(r"(date|day|giorno|data)", re.IGNORECASE)
TIME_WORD_RE = re.compile(r"(time|hour|ora|start|end|inizio|fine|slot)", re.IGNORECASE)
START_WORD_RE = re.compile(r"(start|begin|from|inizio|time-start|startdate)", re.IGNORECASE)
END_WORD_RE = re.compile(r"(end|finish|to|fine|time-end|enddate)", re.IGNORECASE)
TITLE_WORD_RE = re.compile(r"(title|name|headline|session|talk|topic|titolo)", re.IGNORECASE)
STAGE_WORD_RE = re.compile(
    r"(stage|room|track|venue|location|place|area|palco|sala|stand)", re.IGNORECASE
)
SPEAKER_WORD_RE = re.compile(
    r"(speaker|presenter|participant|guest|host|moderator|relator|relatore|"
    r"panelist|faculty)",
    re.IGNORECASE,
)
COMPANY_WORD_RE = re.compile(
    r"(company|organization|organisation|org|business|employer|azienda|"
    r"societa|society|brand)",
    re.IGNORECASE,
)
SKIP_TITLE_KEYS = {
    "slug",
    "url",
    "href",
    "image",
    "avatar",
    "photo",
    "logo",
    "description",
    "bio",
    "biography",
}
ITALIAN_MONTHS = {
    "gennaio": "01",
    "febbraio": "02",
    "marzo": "03",
    "aprile": "04",
    "maggio": "05",
    "giugno": "06",
    "luglio": "07",
    "agosto": "08",
    "settembre": "09",
    "ottobre": "10",
    "novembre": "11",
    "dicembre": "12",
    "january": "01",
    "february": "02",
    "march": "03",
    "april": "04",
    "may": "05",
    "june": "06",
    "july": "07",
    "august": "08",
    "september": "09",
    "october": "10",
    "november": "11",
    "december": "12",
}
# qwen3:4b is light enough for local batch classification; the Ollama request
# disables reasoning mode so JSON-only enrichment does not stall.
DEFAULT_OLLAMA_MODEL = "qwen3:4b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
RESEARCH_SCHEMA_VERSION = 1
MAX_RESEARCH_ITEMS = 8
DEFAULT_WEB_DELAY_SECONDS = 12.0
DEFAULT_WEB_JITTER_SECONDS = 6.0
DEFAULT_WEB_BACKOFF_SECONDS = 45.0
DEFAULT_WEB_RETRY_COUNT = 2
DEFAULT_WEB_BATCH_DELAY_SECONDS = 15.0
MAX_WEB_BATCH_SIZE = 2


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class Event:
    date: str
    start_time: str
    end_time: str
    duration_minutes: int | None
    stage: str
    title: str
    speakers: tuple[str, ...]
    companies: tuple[str, ...]
    tags: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()
    event_id: str = ""

    def key(self) -> tuple[str, str, str, str, str]:
        if self.event_id:
            return ("id", normalize_space(self.event_id).casefold(), "", "", "")
        return (
            normalize_space(self.date).casefold(),
            normalize_space(self.start_time).casefold(),
            normalize_space(self.stage).casefold(),
            normalize_space(self.title).casefold(),
            ";".join(self.speakers).casefold(),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_minutes": self.duration_minutes,
            "stage": self.stage,
            "title": self.title,
            "speakers": list(self.speakers),
            "companies": list(self.companies),
            "tags": list(self.tags),
            "topics": list(self.topics),
        }

    def source_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_minutes": self.duration_minutes,
            "stage": self.stage,
            "title": self.title,
            "speakers": list(self.speakers),
            "companies": list(self.companies),
        }


@dataclass(frozen=True)
class ScheduledEvent:
    event: Event
    identity: str
    start_minutes: int
    end_minutes: int


class ScriptCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.scripts: list[str] = []
        self._inside_script = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "script":
            self._inside_script = True
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._inside_script:
            content = "".join(self._buffer).strip()
            if content:
                self.scripts.append(content)
            self._inside_script = False
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._inside_script:
            self._buffer.append(data)


class TextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "svg", "noscript"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "svg", "noscript"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        value = normalize_space(data)
        if value:
            self.tokens.append(value)


@dataclass
class HtmlSpeaker:
    name_parts: list[str] = field(default_factory=list)
    company_parts: list[str] = field(default_factory=list)


@dataclass
class HtmlSession:
    item_id: str = ""
    room_parts: list[str] = field(default_factory=list)
    date_parts: list[str] = field(default_factory=list)
    start_time_parts: list[str] = field(default_factory=list)
    end_time_parts: list[str] = field(default_factory=list)
    title_parts: list[str] = field(default_factory=list)
    speakers: list[HtmlSpeaker] = field(default_factory=list)
    current_speaker: HtmlSpeaker | None = None


class SessionItemCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[Event] = []
        self._session: HtmlSession | None = None
        self._tag_stack: list[tuple[str | None, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = class_tokens(attrs)
        starts_session = "session-item" in classes

        if self._session is None:
            if not starts_session:
                return
            self._session = HtmlSession(item_id=session_identity_from_attrs(attrs))
            self._tag_stack = []
        elif tag.lower() == "a" and not self._session.item_id:
            self._session.item_id = session_identity_from_attrs(attrs)

        starts_speaker = "sessionspeakeritem" in classes
        if starts_speaker:
            self._session.current_speaker = HtmlSpeaker()

        self._tag_stack.append((capture_role(classes), starts_speaker))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        return

    def handle_endtag(self, tag: str) -> None:
        if self._session is None or not self._tag_stack:
            return

        role, starts_speaker = self._tag_stack.pop()
        if starts_speaker:
            self._finish_speaker()

        if not self._tag_stack:
            self._finish_session()

    def handle_data(self, data: str) -> None:
        if self._session is None:
            return

        value = normalize_space(data)
        if not value:
            return

        role = current_capture_role(self._tag_stack)
        if role == "room":
            self._session.room_parts.append(value)
        elif role == "date":
            self._session.date_parts.append(value)
        elif role == "start_time":
            self._session.start_time_parts.append(value)
        elif role == "end_time":
            self._session.end_time_parts.append(value)
        elif role == "title":
            self._session.title_parts.append(value)
        elif role == "speaker_name" and self._session.current_speaker is not None:
            self._session.current_speaker.name_parts.append(value)
        elif role == "speaker_company" and self._session.current_speaker is not None:
            self._session.current_speaker.company_parts.append(value)

    def _finish_speaker(self) -> None:
        if self._session is None or self._session.current_speaker is None:
            return

        speaker = self._session.current_speaker
        if compact_parts(speaker.name_parts) or compact_parts(speaker.company_parts):
            self._session.speakers.append(speaker)
        self._session.current_speaker = None

    def _finish_session(self) -> None:
        if self._session is None:
            return

        event = event_from_html_session(self._session)
        if event is not None:
            self.events.append(event)
        self._session = None


def class_tokens(attrs: list[tuple[str, str | None]]) -> set[str]:
    values: set[str] = set()
    for key, value in attrs:
        if key.lower() != "class" or value is None:
            continue
        values.update(token.casefold() for token in value.split() if token)
    return values


def attr_value(attrs: list[tuple[str, str | None]], name: str) -> str:
    for key, value in attrs:
        if key.lower() == name and value:
            return value
    return ""


def session_identity_from_attrs(attrs: list[tuple[str, str | None]]) -> str:
    item_id = attr_value(attrs, "id")
    if item_id.startswith("item-"):
        return item_id.removeprefix("item-")
    if item_id:
        return item_id

    href = attr_value(attrs, "href")
    match = re.search(r"/session/([^/]+)", href)
    if match:
        return match.group(1)
    return ""


def capture_role(classes: set[str]) -> str | None:
    if "roomname" in classes:
        return "room"
    if "day" in classes:
        return "date"
    if "time-startdate" in classes:
        return "start_time"
    if "time-enddate" in classes:
        return "end_time"
    if "bloc-title" in classes:
        return "title"
    if "username" in classes:
        return "speaker_name"
    if "company" in classes:
        return "speaker_company"
    return None


def current_capture_role(tag_stack: Sequence[tuple[str | None, bool]]) -> str | None:
    for role, _starts_speaker in reversed(tag_stack):
        if role is not None:
            return role
    return None


def compact_parts(parts: Sequence[str]) -> str:
    return normalize_space(" ".join(parts))


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def clean_scalar(value: Any) -> str:
    if isinstance(value, str):
        return normalize_space(value)
    if isinstance(value, (int, float)):
        return normalize_space(str(value))
    return ""


def unique_join(values: Iterable[str]) -> str:
    return "; ".join(unique_values(values))


def unique_values(values: Iterable[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for raw_value in values:
        value = normalize_space(raw_value)
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return tuple(result)


def normalize_date(value: str, default_year: str = "2026") -> str:
    value = normalize_space(value)
    if not value:
        return ""

    iso_match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})", value)
    if iso_match:
        return "-".join(iso_match.groups())

    eu_match = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", value)
    if eu_match:
        day, month, year = eu_match.groups()
        if len(year) == 2:
            year = f"20{year}"
        return f"{year}-{int(month):02d}-{int(day):02d}"

    long_match = LONG_DATE_RE.search(value)
    if long_match:
        day = int(long_match.group("day"))
        month = ITALIAN_MONTHS[long_match.group("month").casefold()]
        year = long_match.group("year") or default_year
        return f"{year}-{month}-{day:02d}"

    month_day_match = MONTH_DAY_DATE_RE.search(value)
    if month_day_match:
        day = int(month_day_match.group("day"))
        month = ITALIAN_MONTHS[month_day_match.group("month").casefold()]
        year = month_day_match.group("year") or default_year
        return f"{year}-{month}-{day:02d}"

    return ""


def normalize_time(value: str) -> str:
    match = TIME_RE.search(normalize_space(value))
    if not match:
        return ""
    hour = int(match.group("hour"))
    period = (match.group("period") or "").casefold()
    if period == "am" and hour == 12:
        hour = 0
    elif period == "pm" and hour < 12:
        hour += 12
    return f"{hour:02d}:{match.group('minute')}"


def time_to_minutes(value: str) -> int | None:
    match = re.fullmatch(r"(?P<hour>[01]\d|2[0-3]):(?P<minute>[0-5]\d)", value)
    if not match:
        return None
    return int(match.group("hour")) * 60 + int(match.group("minute"))


def duration_between(start_time: str, end_time: str) -> int | None:
    start_minutes = time_to_minutes(start_time)
    end_minutes = time_to_minutes(end_time)
    if start_minutes is None or end_minutes is None:
        return None
    if end_minutes < start_minutes:
        end_minutes += 24 * 60
    return end_minutes - start_minutes


def is_date_text(value: str) -> bool:
    return bool(normalize_date(value))


def is_time_text(value: str) -> bool:
    return bool(normalize_time(value))


def is_stage_text(value: str) -> bool:
    value = normalize_space(value)
    if not value or len(value) > 80:
        return False
    return bool(re.search(r"\b(stage|palco|sala|room|track|arena|main stage)\b", value, re.IGNORECASE))


def looks_like_title(value: str) -> bool:
    value = normalize_space(value)
    if len(value) < 4 or len(value) > 220:
        return False
    if is_date_text(value) or is_time_text(value) or is_stage_text(value):
        return False
    return bool(re.search(r"[A-Za-zÀ-ÿ]", value))


def iter_script_json(html_text: str) -> Iterator[Any]:
    collector = ScriptCollector()
    collector.feed(html_text)
    for script in collector.scripts:
        yield from iter_json_values(script)


def iter_json_values(text: str) -> Iterator[Any]:
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        value = parse_json_candidate(stripped)
        if value is not None:
            yield value

    for candidate in iter_balanced_json_candidates(text):
        value = parse_json_candidate(candidate)
        if value is not None:
            yield value


def parse_json_candidate(candidate: str) -> Any | None:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


def iter_balanced_json_candidates(text: str) -> Iterator[str]:
    opening = {"{": "}", "[": "]"}
    closing = {"}", "]"}
    index = 0
    length = len(text)

    while index < length:
        char = text[index]
        if char not in opening:
            index += 1
            continue

        start = index
        stack = [opening[char]]
        index += 1
        in_string = False
        escaped = False

        while index < length and stack:
            current = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
            elif current == '"':
                in_string = True
            elif current in opening:
                stack.append(opening[current])
            elif current in closing:
                if current != stack[-1]:
                    break
                stack.pop()
            index += 1

        if not stack:
            candidate = text[start:index]
            if len(candidate) > 20:
                yield candidate
        else:
            index = start + 1


def walk_json(value: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from walk_json(child)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            yield from walk_json(child)


def pick_string_by_key(
    item: Mapping[str, Any],
    pattern: re.Pattern[str],
    skip_keys: set[str] | None = None,
) -> str:
    skip_keys = skip_keys or set()
    direct: list[str] = []
    nested: list[str] = []

    for key, value in item.items():
        normalized_key = key.casefold()
        if normalized_key in skip_keys or not pattern.search(key):
            continue
        if isinstance(value, str):
            direct.append(value)
        elif isinstance(value, (int, float)):
            direct.append(str(value))
        elif isinstance(value, Mapping):
            nested.extend(clean_scalar(child) for child in value.values())
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            nested.extend(clean_scalar(child) for child in value)

    return first_meaningful(direct) or first_meaningful(nested)


def first_meaningful(values: Iterable[str]) -> str:
    for value in values:
        cleaned = normalize_space(value)
        if cleaned:
            return cleaned
    return ""


def temporal_from_item(item: Mapping[str, Any]) -> tuple[str, str, str]:
    date_values: list[str] = []
    start_time_values: list[str] = []
    end_time_values: list[str] = []
    generic_time_values: list[str] = []

    for key, value in item.items():
        candidates = scalar_candidates(value)
        if DATE_WORD_RE.search(key) or TIME_WORD_RE.search(key):
            for candidate in candidates:
                date = normalize_date(candidate)
                time = normalize_time(candidate)
                if date:
                    date_values.append(date)
                if time:
                    if END_WORD_RE.search(key):
                        end_time_values.append(time)
                    elif START_WORD_RE.search(key):
                        start_time_values.append(time)
                    else:
                        generic_time_values.append(time)

    if not date_values or not start_time_values:
        for candidate in scalar_candidates(item):
            if not date_values:
                date = normalize_date(candidate)
                if date:
                    date_values.append(date)
            if not start_time_values:
                time = normalize_time(candidate)
                if time:
                    start_time_values.append(time)
            if date_values and start_time_values:
                break

    if not start_time_values and generic_time_values:
        start_time_values.append(generic_time_values[0])
    if not end_time_values and len(generic_time_values) > 1:
        end_time_values.append(generic_time_values[1])

    return (
        first_meaningful(date_values),
        first_meaningful(start_time_values),
        first_meaningful(end_time_values),
    )


def scalar_candidates(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        cleaned = normalize_space(value)
        if cleaned:
            yield cleaned
    elif isinstance(value, (int, float)):
        yield str(value)
    elif isinstance(value, Mapping):
        for child in value.values():
            yield from scalar_candidates(child)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for child in value:
            yield from scalar_candidates(child)


def collect_people(item: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    people: list[str] = []
    companies: list[str] = []

    for key, value in item.items():
        if SPEAKER_WORD_RE.search(key):
            names, organizations = parse_people_value(value)
            people.extend(names)
            companies.extend(organizations)

    if not companies:
        company = pick_string_by_key(item, COMPANY_WORD_RE)
        if company:
            companies.append(company)

    return people, companies


def parse_people_value(value: Any) -> tuple[list[str], list[str]]:
    if isinstance(value, str):
        return split_people(value), []

    if isinstance(value, Mapping):
        name = person_name(value)
        company = person_company(value)
        names = [name] if name else []
        companies = [company] if company else []

        for child_key, child_value in value.items():
            if SPEAKER_WORD_RE.search(child_key):
                child_names, child_companies = parse_people_value(child_value)
                names.extend(child_names)
                companies.extend(child_companies)

        return names, companies

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        names: list[str] = []
        companies: list[str] = []
        for child in value:
            child_names, child_companies = parse_people_value(child)
            names.extend(child_names)
            companies.extend(child_companies)
        return names, companies

    return [], []


def split_people(value: str) -> list[str]:
    cleaned = normalize_space(value)
    if not cleaned:
        return []
    parts = re.split(r"\s*(?:;|\||,|\band\b|\be\b|&)\s*", cleaned)
    return [part for part in (normalize_space(part) for part in parts) if len(part) > 2]


def person_name(value: Mapping[str, Any]) -> str:
    direct_keys = (
        "name",
        "fullName",
        "full_name",
        "displayName",
        "display_name",
        "speakerName",
        "speaker_name",
    )
    for key in direct_keys:
        if key in value:
            name = clean_scalar(value[key])
            if name:
                return name

    first = first_meaningful(
        clean_scalar(value[key])
        for key in ("firstName", "first_name", "firstname", "nome")
        if key in value
    )
    last = first_meaningful(
        clean_scalar(value[key])
        for key in ("lastName", "last_name", "lastname", "cognome", "surname")
        if key in value
    )
    return normalize_space(f"{first} {last}")


def person_company(value: Mapping[str, Any]) -> str:
    direct_keys = (
        "company",
        "organization",
        "organisation",
        "org",
        "azienda",
        "companyName",
        "company_name",
    )
    for key in direct_keys:
        if key in value:
            company = clean_scalar(value[key])
            if company:
                return company

    return pick_string_by_key(value, COMPANY_WORD_RE)


def pick_event_id(item: Mapping[str, Any]) -> str:
    direct_keys = (
        "id",
        "uid",
        "uuid",
        "sessionId",
        "session_id",
        "eventId",
        "event_id",
    )
    for key in direct_keys:
        if key in item:
            value = clean_scalar(item[key])
            if value:
                return value.removeprefix("item-")

    for key, value in item.items():
        if key.casefold() in {"url", "href", "link", "path"}:
            match = re.search(r"/session/([^/]+)", clean_scalar(value))
            if match:
                return match.group(1)

    return ""


def event_from_json_item(item: Mapping[str, Any]) -> Event | None:
    title = pick_string_by_key(item, TITLE_WORD_RE, SKIP_TITLE_KEYS)
    date, start_time, end_time = temporal_from_item(item)
    stage = pick_string_by_key(item, STAGE_WORD_RE)
    speakers, companies = collect_people(item)

    if not title or not date or not start_time:
        return None

    score = 0
    if stage:
        score += 1
    if speakers:
        score += 1
    if companies:
        score += 1
    if score == 0:
        return None

    return Event(
        date=date,
        start_time=start_time,
        end_time=end_time,
        duration_minutes=duration_between(start_time, end_time),
        stage=stage,
        title=title,
        speakers=unique_values(speakers),
        companies=unique_values(companies),
        event_id=pick_event_id(item),
    )


def parse_events_from_json(html_text: str) -> list[Event]:
    events: list[Event] = []
    for value in iter_script_json(html_text):
        for item in walk_json(value):
            event = event_from_json_item(item)
            if event is not None:
                events.append(event)
    return dedupe_events(events)


def event_from_html_session(session: HtmlSession) -> Event | None:
    date = normalize_date(compact_parts(session.date_parts))
    start_time = normalize_time(compact_parts(session.start_time_parts))
    end_time = normalize_time(compact_parts(session.end_time_parts))
    title = compact_parts(session.title_parts)
    if not date or not start_time or not title:
        return None

    return Event(
        date=date,
        start_time=start_time,
        end_time=end_time,
        duration_minutes=duration_between(start_time, end_time),
        stage=compact_parts(session.room_parts),
        title=title,
        speakers=unique_values(compact_parts(speaker.name_parts) for speaker in session.speakers),
        companies=unique_values(compact_parts(speaker.company_parts) for speaker in session.speakers),
        event_id=session.item_id,
    )


def parse_events_from_html_items(html_text: str) -> list[Event]:
    collector = SessionItemCollector()
    collector.feed(html_text)
    return dedupe_events(collector.events)


def parse_events_from_text(html_text: str) -> list[Event]:
    collector = TextCollector()
    collector.feed(html_text)
    tokens = [token for token in collector.tokens if token]

    events: list[Event] = []
    current_date = ""
    current_stage = ""
    index = 0

    while index < len(tokens):
        token = tokens[index]
        date = normalize_date(token)
        if date:
            current_date = date
            index += 1
            continue

        if is_stage_text(token):
            current_stage = token
            index += 1
            continue

        time = normalize_time(token)
        if not time or not current_date:
            index += 1
            continue

        title = ""
        speakers: list[str] = []
        companies: list[str] = []
        cursor = index + 1

        while cursor < len(tokens):
            candidate = tokens[cursor]
            if normalize_date(candidate) or normalize_time(candidate) or is_stage_text(candidate):
                break
            if not title and looks_like_title(candidate):
                title = candidate
            elif title:
                if len(speakers) <= len(companies):
                    speakers.append(candidate)
                else:
                    companies.append(candidate)
            cursor += 1

        if title:
            events.append(
                Event(
                    date=current_date,
                    start_time=time,
                    end_time="",
                    duration_minutes=None,
                    stage=current_stage,
                    title=title,
                    speakers=unique_values(speakers),
                    companies=unique_values(companies),
                )
            )

        index = max(cursor, index + 1)

    return dedupe_events(events)


def dedupe_events(events: Iterable[Event]) -> list[Event]:
    result: list[Event] = []
    seen: set[tuple[str, str, str, str, str]] = set()
    for event in events:
        key = event.key()
        if key in seen:
            continue
        seen.add(key)
        result.append(event)
    return result


def parse_events(html_text: str) -> list[Event]:
    if not normalize_space(html_text):
        raise ValueError("input HTML is empty")

    json_events = parse_events_from_json(html_text)
    if json_events:
        return json_events

    html_events = parse_events_from_html_items(html_text)
    if html_events:
        return html_events

    return parse_events_from_text(html_text)


def normalize_key(value: str) -> str:
    return normalize_space(value).casefold()


def scheduled_event(event: Event) -> ScheduledEvent | None:
    try:
        day = dt.date.fromisoformat(event.date).toordinal()
    except ValueError:
        return None

    start = time_to_minutes(event.start_time)
    end = time_to_minutes(event.end_time)
    if start is None or end is None:
        return None

    absolute_start = day * 24 * 60 + start
    absolute_end = day * 24 * 60 + end
    if absolute_end <= absolute_start:
        absolute_end += 24 * 60

    return ScheduledEvent(
        event=event,
        identity=event_identity(event),
        start_minutes=absolute_start,
        end_minutes=absolute_end,
    )


def minutes_to_time(value: int) -> str:
    minutes_in_day = value % (24 * 60)
    return f"{minutes_in_day // 60:02d}:{minutes_in_day % 60:02d}"


def minutes_to_date(value: int) -> str:
    day = value // (24 * 60)
    return dt.date.fromordinal(day).isoformat()


def overlaps(first: ScheduledEvent, second: ScheduledEvent) -> bool:
    return max(first.start_minutes, second.start_minutes) < min(first.end_minutes, second.end_minutes)


def finding_event_summary(scheduled: ScheduledEvent) -> dict[str, Any]:
    return {
        "event_id": scheduled.identity,
        "date": scheduled.event.date,
        "start_time": scheduled.event.start_time,
        "end_time": scheduled.event.end_time,
        "stage": scheduled.event.stage,
        "title": scheduled.event.title,
        "speakers": list(scheduled.event.speakers),
    }


def overlap_fields(first: ScheduledEvent, second: ScheduledEvent) -> dict[str, str]:
    overlap_start = max(first.start_minutes, second.start_minutes)
    overlap_end = min(first.end_minutes, second.end_minutes)
    return {
        "date": minutes_to_date(overlap_start),
        "overlap_start": minutes_to_time(overlap_start),
        "overlap_end": minutes_to_time(overlap_end),
    }


def stage_overlap_findings(scheduled_events: Sequence[ScheduledEvent]) -> list[dict[str, Any]]:
    groups: dict[str, list[ScheduledEvent]] = {}
    stage_labels: dict[str, str] = {}
    for scheduled in scheduled_events:
        stage_key = normalize_key(scheduled.event.stage)
        if not stage_key:
            continue
        groups.setdefault(stage_key, []).append(scheduled)
        stage_labels.setdefault(stage_key, scheduled.event.stage)

    findings: list[dict[str, Any]] = []
    for stage_key, group in groups.items():
        sorted_group = sorted(group, key=lambda item: (item.start_minutes, item.end_minutes, item.identity))
        for index, first in enumerate(sorted_group):
            for second in sorted_group[index + 1 :]:
                if second.start_minutes >= first.end_minutes:
                    break
                if not overlaps(first, second):
                    continue
                finding = {
                    "type": "stage_overlap",
                    "stage": stage_labels[stage_key],
                    **overlap_fields(first, second),
                    "events": [finding_event_summary(first), finding_event_summary(second)],
                }
                findings.append(finding)
    return findings


def speaker_overlap_findings(scheduled_events: Sequence[ScheduledEvent]) -> list[dict[str, Any]]:
    groups: dict[str, list[ScheduledEvent]] = {}
    speaker_labels: dict[str, str] = {}
    for scheduled in scheduled_events:
        for speaker in scheduled.event.speakers:
            speaker_key = normalize_key(speaker)
            if not speaker_key:
                continue
            groups.setdefault(speaker_key, []).append(scheduled)
            speaker_labels.setdefault(speaker_key, speaker)

    findings: list[dict[str, Any]] = []
    for speaker_key, group in groups.items():
        sorted_group = sorted(group, key=lambda item: (item.start_minutes, item.end_minutes, item.identity))
        for index, first in enumerate(sorted_group):
            for second in sorted_group[index + 1 :]:
                if second.start_minutes >= first.end_minutes:
                    break
                if first.identity == second.identity or not overlaps(first, second):
                    continue
                if not normalize_key(first.event.stage) or not normalize_key(second.event.stage):
                    continue
                if normalize_key(first.event.stage) == normalize_key(second.event.stage):
                    continue
                finding = {
                    "type": "speaker_overlap",
                    "speaker": speaker_labels[speaker_key],
                    **overlap_fields(first, second),
                    "events": [finding_event_summary(first), finding_event_summary(second)],
                }
                findings.append(finding)
    return findings


def verify_schedule(events: Sequence[Event]) -> list[dict[str, Any]]:
    scheduled_events = [
        scheduled
        for scheduled in (scheduled_event(event) for event in events)
        if scheduled is not None
    ]
    findings = stage_overlap_findings(scheduled_events)
    findings.extend(speaker_overlap_findings(scheduled_events))
    return sorted(
        findings,
        key=lambda finding: (
            clean_scalar(finding.get("date")),
            clean_scalar(finding.get("overlap_start")),
            clean_scalar(finding.get("type")),
            clean_scalar(finding.get("stage") or finding.get("speaker")),
        ),
    )


def write_findings(findings: Sequence[Mapping[str, Any]], output_path: Path | None) -> None:
    content = json.dumps(list(findings), ensure_ascii=False, indent=2) + "\n"
    if output_path is None:
        print(content, end="")
        return
    ensure_parent(output_path)
    output_path.write_text(content, encoding="utf-8")


def research_context_for(record: Mapping[str, Any]) -> str:
    speakers = ", ".join(list_from_state(record.get("speakers")))
    companies = ", ".join(list_from_state(record.get("companies")))
    return "\n".join(
        [
            f"Title: {clean_scalar(record.get('title'))}",
            f"Speakers: {speakers or 'unknown'}",
            f"Companies: {companies or 'unknown'}",
            f"Stage: {clean_scalar(record.get('stage'))}",
        ]
    )


def research_query_for(record: Mapping[str, Any]) -> str:
    pieces = [
        clean_scalar(record.get("title")),
        " ".join(list_from_state(record.get("speakers"))[:2]),
        " ".join(list_from_state(record.get("companies"))[:2]),
    ]
    return " ".join(piece for piece in pieces if piece)


def sleep_with_jitter(base_seconds: float, jitter_seconds: float) -> None:
    delay_seconds = max(0.0, base_seconds)
    if jitter_seconds > 0:
        delay_seconds += random.uniform(0.0, jitter_seconds)
    if delay_seconds > 0:
        time.sleep(delay_seconds)


def duckduckgo_lite_search(
    query: str,
    timeout_seconds: int,
    retry_count: int,
    backoff_seconds: float,
    jitter_seconds: float,
    skip_tls_verify: bool,
) -> str:
    if not query:
        return ""

    url = "https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query})
    attempts = max(0, retry_count) + 1
    for attempt in range(attempts):
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "aiweek2026-schedule-enricher/1.0",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        try:
            context = ssl._create_unverified_context() if skip_tls_verify else None
            with urllib.request.urlopen(request, timeout=timeout_seconds, context=context) as response:
                body = response.read(200_000).decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as error:
            retryable = error.code in {403, 429} or 500 <= error.code <= 599
            if not retryable or attempt == attempts - 1:
                raise
            sleep_with_jitter(backoff_seconds * (2**attempt), jitter_seconds)
        except (TimeoutError, urllib.error.URLError, OSError):
            if attempt == attempts - 1:
                raise
            sleep_with_jitter(backoff_seconds * (2**attempt), jitter_seconds)

    snippets = [
        normalize_space(re.sub(r"<[^>]+>", " ", match))
        for match in re.findall(r"<td[^>]*class=['\"]result-snippet['\"][^>]*>(.*?)</td>", body, re.S)
    ]
    if not snippets:
        snippets = [
            normalize_space(re.sub(r"<[^>]+>", " ", match))
            for match in re.findall(r"<a[^>]*class=['\"]result-link['\"][^>]*>(.*?)</a>", body, re.S)
        ]
    return "\n".join(snippet for snippet in snippets[:3] if snippet)[:1200]


def research_rules() -> str:
    return """
Rules:
- tags: 2 to 8 concise lowercase labels, each 1 to 3 words.
- topics: 1 to 6 human-readable topic phrases.
- Use title, speakers, companies, and optional snippets only as evidence.
- Do not include speaker names as tags or topics.
- Do not include company names unless the company name is also the product/topic being discussed.
- Prefer specific concepts over generic labels.
- Deduplicate semantically similar entries.
""".strip()


def research_prompt(record: Mapping[str, Any], web_context: str) -> str:
    context = research_context_for(record)
    web_section = f"\nOptional web snippets:\n{web_context}\n" if web_context else ""
    return f"""
You classify AI conference agenda sessions.
Return JSON only, with exactly these keys: tags, topics.

{research_rules()}

Session:
{context}
{web_section}
JSON:
""".strip()


def research_batch_prompt(records: Sequence[Mapping[str, Any]], web_contexts: Mapping[str, str]) -> str:
    sessions: list[dict[str, Any]] = []
    for record in records:
        event_id = clean_scalar(record.get("event_id"))
        sessions.append(
            {
                "event_id": event_id,
                "title": clean_scalar(record.get("title")),
                "speakers": list_from_state(record.get("speakers")),
                "companies": list_from_state(record.get("companies")),
                "stage": clean_scalar(record.get("stage")),
                "web_snippets": clean_scalar(web_contexts.get(event_id)),
            }
        )

    return f"""
You classify AI conference agenda sessions.
Return JSON only, with exactly this shape:
{{"events":[{{"event_id":"...","tags":["..."],"topics":["..."]}}]}}

{research_rules()}
- Return one result for every input event_id.

Sessions:
{json.dumps(sessions, ensure_ascii=False, indent=2)}
JSON:
""".strip()


def extract_json_object(value: str) -> Mapping[str, Any]:
    cleaned = value.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("Ollama response did not contain a JSON object")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, Mapping):
        raise ValueError("Ollama response JSON is not an object")
    return parsed


def normalize_research_items(value: Any, maximum: int = MAX_RESEARCH_ITEMS) -> list[str]:
    if not isinstance(value, list):
        return []

    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        cleaned = normalize_space(str(item))
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,:;")
        if not cleaned:
            continue
        key = cleaned.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= maximum:
            break
    return result


def ollama_generate_json(
    prompt: str,
    model: str,
    base_url: str,
    timeout_seconds: int,
    num_predict: int,
) -> Mapping[str, Any]:
    endpoint = base_url.rstrip("/") + "/api/generate"
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0.1, "num_predict": num_predict},
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
        raw_response = json.loads(response.read().decode("utf-8"))
    generated = clean_scalar(raw_response.get("response"))
    return extract_json_object(generated)


def research_context_name(use_web_search: bool) -> str:
    return "title-speakers-companies-web" if use_web_search else "title-speakers-companies"


def needs_research(
    record: Mapping[str, Any],
    force_research: bool,
    required_context: str | None = None,
) -> bool:
    if record.get("active") is not True:
        return False
    if force_research:
        return True
    tags = list_from_state(record.get("tags"))
    topics = list_from_state(record.get("topics"))
    if not tags or not topics:
        return True
    if required_context and clean_scalar(record.get("research_context")) != required_context:
        return True
    return clean_scalar(record.get("research_content_hash")) != clean_scalar(record.get("content_hash"))


def enrich_record_with_research(
    record: dict[str, Any],
    model: str,
    base_url: str,
    timeout_seconds: int,
    use_web_search: bool,
    web_timeout_seconds: int,
    web_retry_count: int,
    web_backoff_seconds: float,
    web_jitter_seconds: float,
    skip_tls_verify: bool,
) -> dict[str, Any]:
    web_context = ""
    if use_web_search:
        web_context = duckduckgo_lite_search(
            research_query_for(record),
            timeout_seconds=web_timeout_seconds,
            retry_count=web_retry_count,
            backoff_seconds=web_backoff_seconds,
            jitter_seconds=web_jitter_seconds,
            skip_tls_verify=skip_tls_verify,
        )

    response = ollama_generate_json(
        research_prompt(record, web_context),
        model=model,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        num_predict=180,
    )
    tags = normalize_research_items(response.get("tags"))
    topics = normalize_research_items(response.get("topics"))
    if not tags or not topics:
        raise ValueError("Ollama response must include non-empty tags and topics arrays")

    updated = dict(record)
    updated["tags"] = tags
    updated["topics"] = topics
    updated["research_model"] = model
    updated["research_content_hash"] = clean_scalar(record.get("content_hash"))
    updated["research_schema_version"] = RESEARCH_SCHEMA_VERSION
    updated["research_context"] = research_context_name(use_web_search)
    updated.pop("research_error", None)
    return updated


def collect_web_contexts(
    records: Sequence[Mapping[str, Any]],
    use_web_search: bool,
    web_timeout_seconds: int,
    web_delay_seconds: float,
    web_jitter_seconds: float,
    web_retry_count: int,
    web_backoff_seconds: float,
    skip_tls_verify: bool,
) -> dict[str, str]:
    if not use_web_search:
        return {}

    contexts: dict[str, str] = {}
    for index, record in enumerate(records):
        event_id = clean_scalar(record.get("event_id"))
        contexts[event_id] = duckduckgo_lite_search(
            research_query_for(record),
            timeout_seconds=web_timeout_seconds,
            retry_count=web_retry_count,
            backoff_seconds=web_backoff_seconds,
            jitter_seconds=web_jitter_seconds,
            skip_tls_verify=skip_tls_verify,
        )
        if index < len(records) - 1 and web_delay_seconds > 0:
            sleep_with_jitter(web_delay_seconds, web_jitter_seconds)
    return contexts


def enrich_records_with_research_batch(
    records: Sequence[dict[str, Any]],
    model: str,
    base_url: str,
    timeout_seconds: int,
    use_web_search: bool,
    web_timeout_seconds: int,
    web_delay_seconds: float,
    web_jitter_seconds: float,
    web_retry_count: int,
    web_backoff_seconds: float,
    skip_tls_verify: bool,
) -> tuple[list[dict[str, Any]], int]:
    if len(records) == 1:
        return [
            enrich_record_with_research(
                records[0],
                model=model,
                base_url=base_url,
                timeout_seconds=timeout_seconds,
                use_web_search=use_web_search,
                web_timeout_seconds=web_timeout_seconds,
                web_retry_count=web_retry_count,
                web_backoff_seconds=web_backoff_seconds,
                web_jitter_seconds=web_jitter_seconds,
                skip_tls_verify=skip_tls_verify,
            )
        ], 1

    web_contexts = collect_web_contexts(
        records,
        use_web_search=use_web_search,
        web_timeout_seconds=web_timeout_seconds,
        web_delay_seconds=web_delay_seconds,
        web_jitter_seconds=web_jitter_seconds,
        web_retry_count=web_retry_count,
        web_backoff_seconds=web_backoff_seconds,
        skip_tls_verify=skip_tls_verify,
    )
    response = ollama_generate_json(
        research_batch_prompt(records, web_contexts),
        model=model,
        base_url=base_url,
        timeout_seconds=timeout_seconds,
        num_predict=min(2400, 220 * len(records)),
    )
    raw_items = response.get("events")
    if not isinstance(raw_items, list):
        raise ValueError("Ollama batch response must include an events array")

    by_id: dict[str, Mapping[str, Any]] = {}
    for item in raw_items:
        if isinstance(item, Mapping):
            item_id = clean_scalar(item.get("event_id"))
            if item_id:
                by_id[item_id] = item

    updated_records: list[dict[str, Any]] = []
    enriched_count = 0
    for record in records:
        event_id = clean_scalar(record.get("event_id"))
        item = by_id.get(event_id)
        if item is None:
            mutable_record = dict(record)
            mutable_record["research_error"] = "ValueError: Ollama response missed this event_id"
            updated_records.append(mutable_record)
            continue

        tags = normalize_research_items(item.get("tags"))
        topics = normalize_research_items(item.get("topics"))
        if not tags or not topics:
            mutable_record = dict(record)
            mutable_record["research_error"] = "ValueError: Ollama response must include non-empty tags and topics arrays"
            updated_records.append(mutable_record)
            continue

        mutable_record = dict(record)
        mutable_record["tags"] = tags
        mutable_record["topics"] = topics
        mutable_record["research_model"] = model
        mutable_record["research_content_hash"] = clean_scalar(record.get("content_hash"))
        mutable_record["research_schema_version"] = RESEARCH_SCHEMA_VERSION
        mutable_record["research_context"] = research_context_name(use_web_search)
        mutable_record.pop("research_error", None)
        updated_records.append(mutable_record)
        enriched_count += 1

    return updated_records, enriched_count


def enrich_state_with_research(
    state: Mapping[str, Any],
    model: str,
    base_url: str,
    timeout_seconds: int,
    use_web_search: bool,
    web_timeout_seconds: int,
    web_delay_seconds: float,
    web_jitter_seconds: float,
    web_retry_count: int,
    web_backoff_seconds: float,
    skip_tls_verify: bool,
    force_research: bool,
    required_context: str | None,
    limit: int | None,
    batch_size: int,
    batch_delay_seconds: float,
    checkpoint_callback: Callable[[Mapping[str, Any], int, int, int], None] | None = None,
) -> tuple[dict[str, Any], int]:
    records = state.get("events", [])
    if not isinstance(records, list):
        raise ValueError("state file has an invalid events list")

    eligible_indices: list[int] = []
    updated_records: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue

        mutable_record = dict(record)
        should_research = needs_research(
            mutable_record,
            force_research,
            required_context=required_context,
        )
        if should_research and (limit is None or len(eligible_indices) < limit):
            eligible_indices.append(len(updated_records))
        updated_records.append(mutable_record)

    enriched_count = 0
    safe_batch_size = max(1, batch_size)
    processed_count = 0
    for start in range(0, len(eligible_indices), safe_batch_size):
        batch_indices = eligible_indices[start : start + safe_batch_size]
        batch_records = [updated_records[index] for index in batch_indices]
        try:
            enriched_records, batch_count = enrich_records_with_research_batch(
                batch_records,
                model=model,
                base_url=base_url,
                timeout_seconds=timeout_seconds,
                use_web_search=use_web_search,
                web_timeout_seconds=web_timeout_seconds,
                web_delay_seconds=web_delay_seconds,
                web_jitter_seconds=web_jitter_seconds,
                web_retry_count=web_retry_count,
                web_backoff_seconds=web_backoff_seconds,
                skip_tls_verify=skip_tls_verify,
            )
            for index, enriched_record in zip(batch_indices, enriched_records):
                updated_records[index] = enriched_record
            enriched_count += batch_count
        except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError, ValueError) as error:
            for index in batch_indices:
                updated_records[index]["research_error"] = f"{type(error).__name__}: {error}"

        processed_count += len(batch_indices)
        checkpoint_state = dict(state)
        checkpoint_state["events"] = updated_records
        if checkpoint_callback is not None:
            checkpoint_callback(
                checkpoint_state,
                enriched_count,
                processed_count,
                len(eligible_indices),
            )
        if processed_count < len(eligible_indices) and batch_delay_seconds > 0:
            sleep_with_jitter(
                batch_delay_seconds,
                web_jitter_seconds if use_web_search else 0.0,
            )

    updated_state = dict(state)
    updated_state["events"] = updated_records
    return updated_state, enriched_count


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def event_identity(event: Event) -> str:
    if event.event_id:
        return event.event_id
    return sha256_text(json.dumps(event.source_dict(), ensure_ascii=False, sort_keys=True))


def event_content_hash(event: Event) -> str:
    return sha256_text(json.dumps(event.source_dict(), ensure_ascii=False, sort_keys=True))


def previous_enrichment_for(event: Event, previous_record: Mapping[str, Any] | None) -> dict[str, Any]:
    if previous_record is None:
        return {}

    current_hash = event_content_hash(event)
    previous_hash = clean_scalar(previous_record.get("content_hash"))
    if previous_hash != current_hash:
        return {}

    return {
        "tags": list_from_state(previous_record.get("tags")),
        "topics": list_from_state(previous_record.get("topics")),
        "research_model": clean_scalar(previous_record.get("research_model")),
        "research_content_hash": clean_scalar(previous_record.get("research_content_hash")),
        "research_schema_version": previous_record.get("research_schema_version"),
        "research_context": clean_scalar(previous_record.get("research_context")),
    }


def event_state_record(event: Event, previous_record: Mapping[str, Any] | None = None) -> dict[str, Any]:
    enrichment = previous_enrichment_for(event, previous_record)
    record = {"event_id": event_identity(event)}
    record.update(event.as_dict())
    if enrichment:
        record["tags"] = enrichment["tags"] or list(event.tags)
        record["topics"] = enrichment["topics"] or list(event.topics)
        record["research_model"] = enrichment["research_model"]
        record["research_content_hash"] = enrichment["research_content_hash"]
        record["research_schema_version"] = enrichment["research_schema_version"]
        record["research_context"] = enrichment["research_context"]
    record["content_hash"] = event_content_hash(event)
    record["active"] = True
    return record


def list_from_state(value: Any) -> list[str]:
    if isinstance(value, list):
        return [clean_scalar(item) for item in value if clean_scalar(item)]
    return list(unique_values(split_people(clean_scalar(value))))


def int_or_none(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return None


def event_from_state_record(record: Mapping[str, Any]) -> Event:
    return Event(
        date=clean_scalar(record.get("date")),
        start_time=clean_scalar(record.get("start_time")),
        end_time=clean_scalar(record.get("end_time")),
        duration_minutes=int_or_none(record.get("duration_minutes")),
        stage=clean_scalar(record.get("stage")),
        title=clean_scalar(record.get("title")),
        speakers=tuple(list_from_state(record.get("speakers"))),
        companies=tuple(list_from_state(record.get("companies"))),
        tags=tuple(list_from_state(record.get("tags"))),
        topics=tuple(list_from_state(record.get("topics"))),
        event_id=clean_scalar(record.get("event_id")),
    )


def active_events_from_state(state: Mapping[str, Any]) -> list[Event]:
    records = state.get("events", [])
    if not isinstance(records, list):
        return []
    return [
        event_from_state_record(record)
        for record in records
        if isinstance(record, Mapping) and record.get("active") is True
    ]


def load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.exists():
        return {"version": 1, "source_sha256": "", "events": []}

    with state_path.open(encoding="utf-8") as state_file:
        state = json.load(state_file)
    if not isinstance(state, dict) or not isinstance(state.get("events"), list):
        raise ValueError(f"state file has an invalid shape: {state_path}")
    return state


def merge_state(events: Sequence[Event], previous_state: Mapping[str, Any], source_text: str) -> dict[str, Any]:
    previous_records = previous_state.get("events", [])
    if not isinstance(previous_records, list):
        previous_records = []
    previous_by_id = {
        clean_scalar(record.get("event_id")): record
        for record in previous_records
        if isinstance(record, Mapping) and clean_scalar(record.get("event_id"))
    }

    records: list[dict[str, Any]] = []
    active_ids: set[str] = set()
    for event in events:
        event_id = event_identity(event)
        record = event_state_record(event, previous_by_id.get(event_id))
        active_ids.add(record["event_id"])
        records.append(record)

    for previous_record in previous_records:
        if not isinstance(previous_record, Mapping):
            continue
        previous_id = clean_scalar(previous_record.get("event_id"))
        if not previous_id or previous_id in active_ids:
            continue

        inactive_record = {
            "event_id": previous_id,
            "date": clean_scalar(previous_record.get("date") or previous_record.get("data")),
            "start_time": clean_scalar(previous_record.get("start_time") or previous_record.get("ora")),
            "end_time": clean_scalar(previous_record.get("end_time")),
            "duration_minutes": previous_record.get("duration_minutes"),
            "stage": clean_scalar(previous_record.get("stage") or previous_record.get("palco")),
            "title": clean_scalar(previous_record.get("title") or previous_record.get("titolo")),
            "speakers": list_from_state(previous_record.get("speakers") or previous_record.get("speaker")),
            "companies": list_from_state(previous_record.get("companies") or previous_record.get("azienda")),
            "tags": list_from_state(previous_record.get("tags")),
            "topics": list_from_state(previous_record.get("topics")),
            "research_model": clean_scalar(previous_record.get("research_model")),
            "research_content_hash": clean_scalar(previous_record.get("research_content_hash")),
            "research_schema_version": previous_record.get("research_schema_version"),
            "research_context": clean_scalar(previous_record.get("research_context")),
            "content_hash": clean_scalar(previous_record.get("content_hash")),
            "active": False,
        }
        records.append(inactive_record)

    return {
        "version": 1,
        "source_sha256": sha256_text(source_text),
        "events": records,
    }


def write_state(events: Sequence[Event], source_text: str, state_path: Path) -> dict[str, Any]:
    state = merge_state(events, load_state(state_path), source_text)
    ensure_parent(state_path)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return state


def write_json(events: Sequence[Event], output_path: Path) -> None:
    ensure_parent(output_path)
    output_path.write_text(
        json.dumps([event.as_dict() for event in events], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_csv(events: Sequence[Event], output_path: Path) -> None:
    ensure_parent(output_path)
    with output_path.open("w", encoding="utf-8", newline="") as output_file:
        writer = csv.DictWriter(output_file, fieldnames=FIELD_NAMES)
        writer.writeheader()
        for event in events:
            row = event.as_dict()
            row["speakers"] = "; ".join(event.speakers)
            row["companies"] = "; ".join(event.companies)
            row["tags"] = "; ".join(event.tags)
            row["topics"] = "; ".join(event.topics)
            row["duration_minutes"] = "" if event.duration_minutes is None else event.duration_minutes
            writer.writerow(row)


def run_self_test() -> None:
    json_fixture = """
    <html><body>
      <script id="__NEXT_DATA__" type="application/json">
        {"props":{"pageProps":{"sessions":[
          {
            "title":"AI agents in production",
            "startDate":"2026-05-12T09:30:00+02:00",
            "endDate":"2026-05-12T10:00:00+02:00",
            "stage":{"name":"Main Stage"},
            "speakers":[{"name":"Ada Lovelace","company":"Analytical Engines"}]
          },
          {
            "name":"Responsible automation",
            "date":"13/05/2026",
            "time":"14.05",
            "endTime":"14.35",
            "room":"Sala 2",
            "speaker":{"firstName":"Grace","lastName":"Hopper","organization":"Compiler Labs"}
          }
        ]}}}
      </script>
    </body></html>
    """
    json_events = parse_events(json_fixture)
    expected_json_events = [
        Event(
            date="2026-05-12",
            start_time="09:30",
            end_time="10:00",
            duration_minutes=30,
            stage="Main Stage",
            title="AI agents in production",
            speakers=("Ada Lovelace",),
            companies=("Analytical Engines",),
        ),
        Event(
            date="2026-05-13",
            start_time="14:05",
            end_time="14:35",
            duration_minutes=30,
            stage="Sala 2",
            title="Responsible automation",
            speakers=("Grace Hopper",),
            companies=("Compiler Labs",),
        ),
    ]
    if json_events != expected_json_events:
        raise AssertionError(
            f"JSON self-test failed: expected {expected_json_events!r}, got {json_events!r}"
        )

    html_fixture = """
    <div class="inwink-item session-item">
      <span class="roomName roomName"><span class="fieldtext">Main Stage</span></span>
      <span class="day">May 19, 2026</span>
      <span class="time-startDate">9:15 AM</span>
      <span class="time-endDate">9:45 AM</span>
      <h4 class="bloc-title"><span class="fieldtext">Opening Ceremony</span></h4>
      <span class="sessionspeakeritem speakeritem">
        <span class="username username">
          <span class="fieldtext">Giacinto</span><span> </span><span class="fieldtext">Fiore</span>
        </span>
        <span class="company company"><span class="fieldtext">AI WEEK</span></span>
      </span>
      <span class="sessionspeakeritem speakeritem">
        <span class="username username">
          <span class="fieldtext">Pasquale</span><span> </span><span class="fieldtext">Viscanti</span>
        </span>
        <span class="company company"><span class="fieldtext">AI WEEK</span></span>
      </span>
    </div>
    """
    html_events = parse_events(html_fixture)
    expected_html_events = [
        Event(
            date="2026-05-19",
            start_time="09:15",
            end_time="09:45",
            duration_minutes=30,
            stage="Main Stage",
            title="Opening Ceremony",
            speakers=("Giacinto Fiore", "Pasquale Viscanti"),
            companies=("AI WEEK",),
        )
    ]
    if html_events != expected_html_events:
        raise AssertionError(
            f"HTML self-test failed: expected {expected_html_events!r}, got {html_events!r}"
        )

    verification_events = [
        Event(
            date="2026-05-19",
            start_time="09:00",
            end_time="10:00",
            duration_minutes=60,
            stage="Main Stage",
            title="Opening",
            speakers=("Ada Lovelace",),
            companies=(),
            event_id="opening",
        ),
        Event(
            date="2026-05-19",
            start_time="09:30",
            end_time="10:30",
            duration_minutes=60,
            stage="Main Stage",
            title="Keynote",
            speakers=("Grace Hopper",),
            companies=(),
            event_id="keynote",
        ),
        Event(
            date="2026-05-19",
            start_time="09:45",
            end_time="10:15",
            duration_minutes=30,
            stage="Tech Stage",
            title="Agents",
            speakers=("Ada Lovelace",),
            companies=(),
            event_id="agents",
        ),
        Event(
            date="2026-05-19",
            start_time="10:30",
            end_time="11:00",
            duration_minutes=30,
            stage="Main Stage",
            title="Adjacent slot",
            speakers=("Katherine Johnson",),
            companies=(),
            event_id="adjacent",
        ),
    ]
    findings = verify_schedule(verification_events)
    if [finding["type"] for finding in findings] != ["stage_overlap", "speaker_overlap"]:
        raise AssertionError(f"verification self-test failed: unexpected findings {findings!r}")
    if findings[0]["overlap_start"] != "09:30" or findings[0]["overlap_end"] != "10:00":
        raise AssertionError(f"stage overlap window is wrong: {findings[0]!r}")
    if findings[1]["speaker"] != "Ada Lovelace":
        raise AssertionError(f"speaker overlap identity is wrong: {findings[1]!r}")

    researched_event = Event(
        date="2026-05-19",
        start_time="12:00",
        end_time="12:30",
        duration_minutes=30,
        stage="Tech Stage",
        title="Agentic retrieval for enterprise knowledge",
        speakers=("Ada Lovelace",),
        companies=("Analytical Engines",),
        event_id="research-stability",
    )
    previous_record = event_state_record(researched_event)
    previous_record["tags"] = ["agentic ai", "retrieval"]
    previous_record["topics"] = ["Agentic retrieval", "Enterprise knowledge management"]
    previous_record["research_content_hash"] = previous_record["content_hash"]
    merged_state = merge_state(
        [researched_event],
        {"version": 1, "source_sha256": "", "events": [previous_record]},
        "same source",
    )
    merged_record = merged_state["events"][0]
    if needs_research(merged_record, force_research=False):
        raise AssertionError(f"research cache should be valid: {merged_record!r}")
    if not needs_research(
        merged_record,
        force_research=False,
        required_context=research_context_name(use_web_search=True),
    ):
        raise AssertionError(f"web research resume should require web context: {merged_record!r}")

    changed_event = Event(
        date=researched_event.date,
        start_time=researched_event.start_time,
        end_time=researched_event.end_time,
        duration_minutes=researched_event.duration_minutes,
        stage=researched_event.stage,
        title="Updated agentic retrieval for enterprise knowledge",
        speakers=researched_event.speakers,
        companies=researched_event.companies,
        event_id=researched_event.event_id,
    )
    changed_state = merge_state(
        [changed_event],
        {"version": 1, "source_sha256": "", "events": [previous_record]},
        "changed source",
    )
    changed_record = changed_state["events"][0]
    if not needs_research(changed_record, force_research=False):
        raise AssertionError(f"updated item should require research: {changed_record!r}")
    if changed_record["tags"] or changed_record["topics"]:
        raise AssertionError(f"updated item should clear stale enrichment: {changed_record!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Parse schedule.html into event records with date, start_time, end_time, "
            "duration_minutes, stage, title, speakers, companies."
        ),
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=DEFAULT_HTML_PATH,
        type=Path,
        help="Saved schedule HTML path. Defaults to input/schedule.html.",
    )
    parser.add_argument(
        "--json",
        default=DEFAULT_JSON_PATH,
        type=Path,
        help="JSON output path. Defaults to output/data/events.json.",
    )
    parser.add_argument(
        "--csv",
        default=DEFAULT_CSV_PATH,
        type=Path,
        help="CSV output path. Defaults to output/data/events.csv.",
    )
    parser.add_argument(
        "--state",
        default=DEFAULT_STATE_PATH,
        type=Path,
        help="Incremental state path. Defaults to output/data/events_state.json.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run an embedded parser test and exit without reading the input file.",
    )
    return parser


def build_verify_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{Path(__file__).name} verify",
        description="Generate a JSON findings-only schedule integrity report.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=DEFAULT_HTML_PATH,
        type=Path,
        help="Saved schedule HTML path. Defaults to input/schedule.html.",
    )
    parser.add_argument(
        "--report",
        default=str(DEFAULT_FINDINGS_PATH),
        help="Findings report path. Use '-' to write findings JSON to stdout.",
    )
    return parser


def build_research_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{Path(__file__).name} research",
        description="Enrich events with tags and topics through local Ollama.",
    )
    parser.add_argument(
        "input",
        nargs="?",
        default=DEFAULT_HTML_PATH,
        type=Path,
        help="Saved schedule HTML path. Defaults to input/schedule.html.",
    )
    parser.add_argument(
        "--json",
        default=DEFAULT_JSON_PATH,
        type=Path,
        help="JSON output path. Defaults to output/data/events.json.",
    )
    parser.add_argument(
        "--csv",
        default=DEFAULT_CSV_PATH,
        type=Path,
        help="CSV output path. Defaults to output/data/events.csv.",
    )
    parser.add_argument(
        "--state",
        default=DEFAULT_STATE_PATH,
        type=Path,
        help="Incremental state path. Defaults to output/data/events_state.json.",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_OLLAMA_MODEL,
        help=f"Ollama model to use. Defaults to {DEFAULT_OLLAMA_MODEL}.",
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_URL,
        help=f"Ollama base URL. Defaults to {DEFAULT_OLLAMA_URL}.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=90,
        help="Ollama request timeout in seconds. Defaults to 90.",
    )
    parser.add_argument(
        "--web-search",
        action="store_true",
        help="Add one lightweight DuckDuckGo Lite lookup per researched event.",
    )
    parser.add_argument(
        "--web-timeout",
        type=int,
        default=8,
        help="Web search timeout in seconds. Defaults to 8.",
    )
    parser.add_argument(
        "--web-delay",
        type=float,
        default=DEFAULT_WEB_DELAY_SECONDS,
        help=f"Delay between web searches in seconds. Defaults to {DEFAULT_WEB_DELAY_SECONDS}.",
    )
    parser.add_argument(
        "--web-jitter",
        type=float,
        default=DEFAULT_WEB_JITTER_SECONDS,
        help=f"Random extra delay for web safety. Defaults to {DEFAULT_WEB_JITTER_SECONDS}.",
    )
    parser.add_argument(
        "--web-retries",
        type=int,
        default=DEFAULT_WEB_RETRY_COUNT,
        help=f"Retries for transient web errors. Defaults to {DEFAULT_WEB_RETRY_COUNT}.",
    )
    parser.add_argument(
        "--web-backoff",
        type=float,
        default=DEFAULT_WEB_BACKOFF_SECONDS,
        help=f"Initial retry backoff for web errors. Defaults to {DEFAULT_WEB_BACKOFF_SECONDS}.",
    )
    parser.add_argument(
        "--web-insecure-skip-tls-verify",
        action="store_true",
        help="Disable TLS verification for web search when local CA trust is broken.",
    )
    parser.add_argument(
        "--batch-delay",
        type=float,
        default=0.0,
        help="Cooldown between Ollama batches in seconds. Web search enforces a safe minimum.",
    )
    parser.add_argument(
        "--force-research",
        action="store_true",
        help="Research every active item again, even when tags/topics are already present.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Research at most N eligible items in this run.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=4,
        help="Number of eligible events per Ollama request. Defaults to 4.",
    )
    return parser


def parse_main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(argv)

    if args.self_test:
        run_self_test()
        print("self-test passed")
        return 0

    input_path: Path = args.input
    if not input_path.exists():
        print(f"error: input file does not exist: {input_path}", file=sys.stderr)
        return 2

    try:
        html_text = input_path.read_text(encoding="utf-8", errors="replace")
        events = parse_events(html_text)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if not events:
        print("error: no events found in input HTML", file=sys.stderr)
        return 3

    state = write_state(events, html_text, args.state)
    output_events = active_events_from_state(state)
    write_json(output_events, args.json)
    write_csv(output_events, args.csv)
    print(f"parsed {len(events)} events")
    print(f"json: {args.json}")
    print(f"csv: {args.csv}")
    print(f"state: {args.state}")
    return 0


def verify_main(argv: Sequence[str]) -> int:
    args = build_verify_parser().parse_args(argv)

    input_path: Path = args.input
    if not input_path.exists():
        print(f"error: input file does not exist: {input_path}", file=sys.stderr)
        return 2

    try:
        html_text = input_path.read_text(encoding="utf-8", errors="replace")
        events = parse_events(html_text)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if not events:
        print("error: no events found in input HTML", file=sys.stderr)
        return 3

    report_path = None if args.report == "-" else Path(args.report)
    write_findings(verify_schedule(events), report_path)
    return 0


def pending_research_count(state: Mapping[str, Any], required_context: str | None = None) -> int:
    records = state.get("events", [])
    if not isinstance(records, list):
        return 0
    return sum(
        1
        for record in records
        if isinstance(record, Mapping)
        and needs_research(record, force_research=False, required_context=required_context)
    )


def write_research_outputs(state: Mapping[str, Any], json_path: Path, csv_path: Path, state_path: Path) -> None:
    ensure_parent(state_path)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output_events = active_events_from_state(state)
    write_json(output_events, json_path)
    write_csv(output_events, csv_path)


def research_main(argv: Sequence[str]) -> int:
    args = build_research_parser().parse_args(argv)

    input_path: Path = args.input
    if not input_path.exists():
        print(f"error: input file does not exist: {input_path}", file=sys.stderr)
        return 2

    try:
        html_text = input_path.read_text(encoding="utf-8", errors="replace")
        events = parse_events(html_text)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    if not events:
        print("error: no events found in input HTML", file=sys.stderr)
        return 3

    state = merge_state(events, load_state(args.state), html_text)
    required_context = research_context_name(use_web_search=True) if args.web_search else None
    effective_batch_size = max(1, args.batch_size)
    effective_web_delay = max(0.0, args.web_delay)
    effective_web_jitter = max(0.0, args.web_jitter)
    effective_web_retries = max(0, args.web_retries)
    effective_web_backoff = max(0.0, args.web_backoff)
    effective_batch_delay = max(0.0, args.batch_delay)
    if args.web_search:
        effective_batch_size = min(effective_batch_size, MAX_WEB_BATCH_SIZE)
        effective_web_delay = max(effective_web_delay, DEFAULT_WEB_DELAY_SECONDS)
        effective_web_jitter = max(effective_web_jitter, DEFAULT_WEB_JITTER_SECONDS)
        effective_web_retries = max(effective_web_retries, DEFAULT_WEB_RETRY_COUNT)
        effective_web_backoff = max(effective_web_backoff, DEFAULT_WEB_BACKOFF_SECONDS)
        effective_batch_delay = max(effective_batch_delay, DEFAULT_WEB_BATCH_DELAY_SECONDS)
        print(
            "web safety: "
            f"batch_size={effective_batch_size}, "
            f"web_delay={effective_web_delay:.1f}s, "
            f"web_jitter={effective_web_jitter:.1f}s, "
            f"batch_delay={effective_batch_delay:.1f}s, "
            f"web_backoff={effective_web_backoff:.1f}s",
            flush=True,
        )
        if args.web_insecure_skip_tls_verify:
            print(
                "web tls: verification disabled for this run because the local CA trust is not usable",
                flush=True,
            )

    def checkpoint(
        checkpoint_state: Mapping[str, Any],
        enriched_count: int,
        processed_count: int,
        eligible_count: int,
    ) -> None:
        write_research_outputs(checkpoint_state, args.json, args.csv, args.state)
        print(
            "research checkpoint: "
            f"processed {processed_count}/{eligible_count}, "
            f"enriched {enriched_count}, "
            f"pending {pending_research_count(checkpoint_state, required_context=required_context)}",
            flush=True,
        )

    try:
        state, enriched_count = enrich_state_with_research(
            state,
            model=args.model,
            base_url=args.ollama_url,
            timeout_seconds=args.timeout,
            use_web_search=args.web_search,
            web_timeout_seconds=args.web_timeout,
            web_delay_seconds=effective_web_delay,
            web_jitter_seconds=effective_web_jitter,
            web_retry_count=effective_web_retries,
            web_backoff_seconds=effective_web_backoff,
            skip_tls_verify=args.web_insecure_skip_tls_verify,
            force_research=args.force_research,
            required_context=required_context,
            limit=args.limit,
            batch_size=effective_batch_size,
            batch_delay_seconds=effective_batch_delay,
            checkpoint_callback=checkpoint,
        )
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    write_research_outputs(state, args.json, args.csv, args.state)
    print(f"researched {enriched_count} events")
    print(f"pending: {pending_research_count(state, required_context=required_context)}")
    print(f"json: {args.json}")
    print(f"csv: {args.csv}")
    print(f"state: {args.state}")
    return 0


def main(argv: Sequence[str]) -> int:
    if argv and argv[0] == "verify":
        return verify_main(argv[1:])
    if argv and argv[0] == "research":
        return research_main(argv[1:])
    return parse_main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
