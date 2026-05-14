#!/usr/bin/env python3
"""Build a non-overlapping attendee schedule from enriched AI Week events."""

from __future__ import annotations

import argparse
import bisect
import datetime as dt
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent if SCRIPT_DIR.name == "scripts" else SCRIPT_DIR
INPUT_DIR = PACKAGE_ROOT / "input"
PROFILE_DIR = INPUT_DIR / "profiles"
OUTPUT_DATA_DIR = PACKAGE_ROOT / "output" / "data"
OUTPUT_DOCS_DIR = PACKAGE_ROOT / "output" / "docs"
DEFAULT_EVENTS_PATH = OUTPUT_DATA_DIR / "events.json"
DEFAULT_CONFIG_PATH = PROFILE_DIR / "attendee_profile.json"
DEFAULT_OUTPUT_PATH = OUTPUT_DATA_DIR / "custom_schedule.json"
SCORING_KEYS = {
    "speakers",
    "topics",
    "tags",
    "companies",
    "keywords",
    "stages",
}


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
EXCLUDE_KEYS = {
    "exclude_keywords",
    "exclude_speakers",
    "exclude_topics",
    "exclude_tags",
    "exclude_companies",
    "exclude_stages",
}
DEFAULT_SETTINGS = {
    "fill_empty_slots": True,
    "min_gap_minutes": 0,
    "daily_start_time": "00:00",
    "daily_end_time": "23:59",
    "fallback_score": 1,
    "max_unscheduled_matches": 50,
}
MONTH_LABELS = {
    1: "gennaio",
    2: "febbraio",
    3: "marzo",
    4: "aprile",
    5: "maggio",
    6: "giugno",
    7: "luglio",
    8: "agosto",
    9: "settembre",
    10: "ottobre",
    11: "novembre",
    12: "dicembre",
}


@dataclass(frozen=True)
class Event:
    source_index: int
    date: str
    start_time: str
    end_time: str
    duration_minutes: int | None
    stage: str
    title: str
    speakers: tuple[str, ...]
    companies: tuple[str, ...]
    tags: tuple[str, ...]
    topics: tuple[str, ...]


@dataclass(frozen=True)
class Candidate:
    event: Event
    start_minutes: int
    end_minutes: int
    score: int
    matched: tuple[str, ...]
    filler: bool


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_key(value: str) -> str:
    return normalize_space(value).casefold()


def list_from_value(value: Any) -> list[str]:
    if isinstance(value, list):
        return [normalize_space(str(item)) for item in value if normalize_space(str(item))]
    if isinstance(value, str) and normalize_space(value):
        return [normalize_space(value)]
    return []


def time_to_minutes(value: str) -> int | None:
    match = re.fullmatch(r"(?P<hour>[01]\d|2[0-3]):(?P<minute>[0-5]\d)", value)
    if not match:
        return None
    return int(match.group("hour")) * 60 + int(match.group("minute"))


def event_from_row(row: Mapping[str, Any], source_index: int) -> Event:
    duration = row.get("duration_minutes")
    return Event(
        source_index=source_index,
        date=normalize_space(str(row.get("date", ""))),
        start_time=normalize_space(str(row.get("start_time", ""))),
        end_time=normalize_space(str(row.get("end_time", ""))),
        duration_minutes=duration if isinstance(duration, int) else None,
        stage=normalize_space(str(row.get("stage", ""))),
        title=normalize_space(str(row.get("title", ""))),
        speakers=tuple(list_from_value(row.get("speakers"))),
        companies=tuple(list_from_value(row.get("companies"))),
        tags=tuple(list_from_value(row.get("tags"))),
        topics=tuple(list_from_value(row.get("topics"))),
    )


def load_events(path: Path) -> list[Event]:
    with path.open(encoding="utf-8") as events_file:
        rows = json.load(events_file)
    if not isinstance(rows, list):
        raise ValueError(f"events file must contain a JSON array: {path}")
    return [
        event_from_row(row, index)
        for index, row in enumerate(rows)
        if isinstance(row, Mapping)
    ]


def load_config(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as config_file:
        config = json.load(config_file)
    if not isinstance(config, dict):
        raise ValueError(f"profile config must contain a JSON object: {path}")
    return config


def settings_from_config(config: Mapping[str, Any]) -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    user_settings = config.get("settings")
    if isinstance(user_settings, Mapping):
        settings.update(user_settings)
    return settings


def ordered_scoring_preferences(config: Mapping[str, Any]) -> list[tuple[str, list[str]]]:
    preferences: list[tuple[str, list[str]]] = []
    for key, value in config.items():
        if key not in SCORING_KEYS:
            continue
        entries = list_from_value(value)
        if entries:
            preferences.append((key, entries))
    return preferences


def text_corpus(event: Event) -> str:
    return normalize_key(
        " ".join(
            [
                event.title,
                event.stage,
                *event.speakers,
                *event.companies,
                *event.tags,
                *event.topics,
            ]
        )
    )


def values_for_key(event: Event, key: str) -> tuple[str, ...]:
    if key == "speakers":
        return event.speakers
    if key == "topics":
        return event.topics
    if key == "tags":
        return event.tags
    if key == "companies":
        return event.companies
    if key == "stages":
        return (event.stage,)
    return ()


def exact_or_phrase_match(needle: str, values: Iterable[str]) -> bool:
    normalized_needle = normalize_key(needle)
    if not normalized_needle:
        return False
    for value in values:
        normalized_value = normalize_key(value)
        if normalized_needle == normalized_value or normalized_needle in normalized_value:
            return True
    return False


def keyword_match(needle: str, corpus: str) -> bool:
    normalized_needle = normalize_key(needle)
    return bool(normalized_needle and normalized_needle in corpus)


def excluded_by_config(event: Event, config: Mapping[str, Any]) -> bool:
    corpus = text_corpus(event)
    checks = {
        "exclude_keywords": lambda item: keyword_match(item, corpus),
        "exclude_speakers": lambda item: exact_or_phrase_match(item, event.speakers),
        "exclude_topics": lambda item: exact_or_phrase_match(item, event.topics),
        "exclude_tags": lambda item: exact_or_phrase_match(item, event.tags),
        "exclude_companies": lambda item: exact_or_phrase_match(item, event.companies),
        "exclude_stages": lambda item: exact_or_phrase_match(item, (event.stage,)),
    }
    for key in EXCLUDE_KEYS:
        entries = list_from_value(config.get(key))
        if not entries:
            continue
        predicate = checks[key]
        if any(predicate(entry) for entry in entries):
            return True
    return False


def score_event(event: Event, preferences: Sequence[tuple[str, list[str]]]) -> tuple[int, tuple[str, ...]]:
    score = 0
    matches: list[str] = []
    corpus = text_corpus(event)
    category_count = len(preferences)

    for category_index, (key, entries) in enumerate(preferences):
        category_weight = (category_count - category_index) * 10_000
        for entry_index, entry in enumerate(entries):
            item_weight = (len(entries) - entry_index) * 100
            if key == "keywords":
                matched = keyword_match(entry, corpus)
            else:
                matched = exact_or_phrase_match(entry, values_for_key(event, key))
            if not matched:
                continue
            score += category_weight + item_weight
            matches.append(f"{key}[{entry_index}]: {entry}")

    return score, tuple(matches)


def event_absolute_interval(event: Event, min_gap_minutes: int) -> tuple[int, int] | None:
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
    return absolute_start, absolute_end + max(0, min_gap_minutes)


def within_daily_window(event: Event, settings: Mapping[str, Any]) -> bool:
    day_start = time_to_minutes(str(settings["daily_start_time"]))
    day_end = time_to_minutes(str(settings["daily_end_time"]))
    event_start = time_to_minutes(event.start_time)
    event_end = time_to_minutes(event.end_time)
    if day_start is None or day_end is None or event_start is None or event_end is None:
        return True
    return day_start <= event_start and event_end <= day_end


def build_candidates(events: Sequence[Event], config: Mapping[str, Any]) -> list[Candidate]:
    settings = settings_from_config(config)
    preferences = ordered_scoring_preferences(config)
    fill_empty_slots = bool(settings["fill_empty_slots"])
    fallback_score = int(settings["fallback_score"])
    min_gap_minutes = int(settings["min_gap_minutes"])

    candidates: list[Candidate] = []
    for event in events:
        if excluded_by_config(event, config) or not within_daily_window(event, settings):
            continue
        interval = event_absolute_interval(event, min_gap_minutes)
        if interval is None:
            continue
        score, matches = score_event(event, preferences)
        filler = False
        if score <= 0 and fill_empty_slots:
            score = fallback_score
            matches = ("compatible_filler",)
            filler = True
        if score <= 0:
            continue
        candidates.append(
            Candidate(
                event=event,
                start_minutes=interval[0],
                end_minutes=interval[1],
                score=score,
                matched=matches,
                filler=filler,
            )
        )

    return sorted(candidates, key=lambda candidate: (candidate.end_minutes, candidate.start_minutes, candidate.event.source_index))


def select_schedule(candidates: Sequence[Candidate]) -> list[Candidate]:
    if not candidates:
        return []

    end_times = [candidate.end_minutes for candidate in candidates]
    previous_indices = [
        bisect.bisect_right(end_times, candidate.start_minutes) - 1
        for candidate in candidates
    ]
    best_scores = [0] * (len(candidates) + 1)

    for index, candidate in enumerate(candidates, start=1):
        include_score = candidate.score + best_scores[previous_indices[index - 1] + 1]
        exclude_score = best_scores[index - 1]
        best_scores[index] = max(include_score, exclude_score)

    selected: list[Candidate] = []
    index = len(candidates)
    while index > 0:
        candidate = candidates[index - 1]
        include_score = candidate.score + best_scores[previous_indices[index - 1] + 1]
        if include_score >= best_scores[index - 1]:
            selected.append(candidate)
            index = previous_indices[index - 1] + 1
        else:
            index -= 1

    return sorted(selected, key=lambda candidate: (candidate.start_minutes, candidate.end_minutes, candidate.event.source_index))


def overlaps(first: Candidate, second: Candidate) -> bool:
    return max(first.start_minutes, second.start_minutes) < min(first.end_minutes, second.end_minutes)


def candidate_output(candidate: Candidate) -> dict[str, Any]:
    event = candidate.event
    return {
        "date": event.date,
        "start_time": event.start_time,
        "end_time": event.end_time,
        "duration_minutes": event.duration_minutes,
        "stage": event.stage,
        "title": event.title,
        "speakers": list(event.speakers),
        "companies": list(event.companies),
        "tags": list(event.tags),
        "topics": list(event.topics),
        "score": candidate.score,
        "matched": list(candidate.matched),
        "filler": candidate.filler,
    }


def output_sort_key(item: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        normalize_space(str(item.get("date", ""))),
        normalize_space(str(item.get("start_time", ""))),
        normalize_space(str(item.get("end_time", ""))),
        normalize_space(str(item.get("stage", ""))),
        normalize_space(str(item.get("title", ""))),
    )


def output_is_chronological(items: Sequence[Mapping[str, Any]]) -> bool:
    return all(output_sort_key(first) <= output_sort_key(second) for first, second in zip(items, items[1:]))


def skipped_conflicts(candidates: Sequence[Candidate], selected: Sequence[Candidate], limit: int) -> list[dict[str, Any]]:
    selected_ids = {candidate.event.source_index for candidate in selected}
    skipped = [
        candidate
        for candidate in candidates
        if candidate.event.source_index not in selected_ids
        and not candidate.filler
        and any(overlaps(candidate, selected_candidate) for selected_candidate in selected)
    ]
    skipped.sort(key=lambda candidate: (-candidate.score, candidate.start_minutes, candidate.event.source_index))
    return [candidate_output(candidate) for candidate in skipped[: max(0, limit)]]


def build_schedule(events: Sequence[Event], config: Mapping[str, Any]) -> dict[str, Any]:
    settings = settings_from_config(config)
    candidates = build_candidates(events, config)
    selected = select_schedule(candidates)
    return {
        "settings": settings,
        "preference_order": [key for key, _entries in ordered_scoring_preferences(config)],
        "schedule": [candidate_output(candidate) for candidate in selected],
        "unscheduled_conflicts": skipped_conflicts(
            candidates,
            selected,
            int(settings["max_unscheduled_matches"]),
        ),
    }


def write_schedule(schedule: Mapping[str, Any], output_path: Path) -> None:
    ensure_parent(output_path)
    output_path.write_text(json.dumps(schedule, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def list_markdown(value: Any) -> str:
    entries = list_from_value(value)
    return ", ".join(entries) if entries else "n.d."


def duration_markdown(value: Any) -> str:
    return f"{value} min" if isinstance(value, int) else "n.d."


def date_heading(value: str) -> str:
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError:
        return value or "n.d."
    month = MONTH_LABELS.get(parsed.month, f"{parsed.month:02d}")
    return f"{parsed.day} {month} {parsed.year}"


def markdown_title_from_output(output_path: Path) -> str:
    return "Schedule " + output_path.stem.replace("_", " ")


def timestamped_markdown_path(output_path: Path, generated_at: dt.datetime) -> Path:
    timestamp = generated_at.strftime("%Y%m%d_%H%M%S")
    return OUTPUT_DOCS_DIR / f"{output_path.stem}_{timestamp}.md"


def schedule_markdown(schedule: Mapping[str, Any], title: str, source_name: str) -> str:
    items = schedule.get("schedule")
    if not isinstance(items, list):
        items = []

    lines = [
        f"# {title}",
        "",
        f"Generato da `{source_name}`.",
        "",
        f"Eventi selezionati: {len(items)}.",
        "",
    ]

    dates = sorted({normalize_space(str(item.get("date", ""))) for item in items if isinstance(item, Mapping)})
    for date in dates:
        day_items = [
            item
            for item in items
            if isinstance(item, Mapping) and normalize_space(str(item.get("date", ""))) == date
        ]
        lines.extend([f"## {date_heading(date)}", ""])
        for item in sorted(day_items, key=output_sort_key):
            start_time = normalize_space(str(item.get("start_time", ""))) or "n.d."
            end_time = normalize_space(str(item.get("end_time", ""))) or "n.d."
            stage = normalize_space(str(item.get("stage", ""))) or "n.d."
            event_title = normalize_space(str(item.get("title", ""))) or "Senza titolo"
            lines.extend(
                [
                    f"### {start_time} - {end_time} - {stage} - {event_title}",
                    "",
                    f"- **Data:** {normalize_space(str(item.get('date', ''))) or 'n.d.'}",
                    f"- **Ora:** {start_time}-{end_time}",
                    f"- **Durata:** {duration_markdown(item.get('duration_minutes'))}",
                    f"- **Stage:** {stage}",
                    f"- **Speaker:** {list_markdown(item.get('speakers'))}",
                    f"- **Aziende:** {list_markdown(item.get('companies'))}",
                    f"- **Tag:** {list_markdown(item.get('tags'))}",
                    f"- **Topic:** {list_markdown(item.get('topics'))}",
                    "- **Note:**",
                    "",
                ]
            )

    return "\n".join(lines).rstrip() + "\n"


def write_schedule_markdown(schedule: Mapping[str, Any], output_path: Path, title: str, source_name: str) -> None:
    ensure_parent(output_path)
    output_path.write_text(schedule_markdown(schedule, title, source_name), encoding="utf-8")


def run_self_test() -> None:
    events = [
        Event(0, "2026-05-19", "09:00", "10:00", 60, "Main Stage", "Speaker A keynote", ("Speaker A",), ("Company X",), ("agents",), ("AI agents",)),
        Event(1, "2026-05-19", "09:00", "10:00", 60, "Tech Stage", "Topic priority", ("Speaker B",), ("Company Y",), ("governance",), ("Governance",)),
        Event(2, "2026-05-19", "10:00", "10:30", 30, "Tech Stage", "Compatible extra", (), (), ("automation",), ("Automation",)),
        Event(3, "2026-05-19", "10:30", "11:00", 30, "Main Stage", "Speaker C", ("Speaker C",), (), ("llm",), ("LLM",)),
    ]
    config = {
        "speakers": ["Speaker A", "Speaker C"],
        "topics": ["Governance"],
        "settings": {"fill_empty_slots": True, "min_gap_minutes": 0, "fallback_score": 1, "max_unscheduled_matches": 10},
    }
    schedule = build_schedule(events, config)
    selected_titles = [item["title"] for item in schedule["schedule"]]
    if not output_is_chronological(schedule["schedule"]):
        raise AssertionError(f"schedule output is not chronological: {selected_titles!r}")
    if "Speaker A keynote" not in selected_titles or "Speaker C" not in selected_titles:
        raise AssertionError(f"speaker priority was not honored: {selected_titles!r}")
    if selected_titles.index("Speaker A keynote") > selected_titles.index("Speaker C"):
        raise AssertionError(f"chronological order was not preserved: {selected_titles!r}")
    if "Topic priority" in selected_titles:
        raise AssertionError(f"lower-priority overlapping topic should lose: {selected_titles!r}")
    if schedule["preference_order"] != ["speakers", "topics"]:
        raise AssertionError(f"config key order was not preserved: {schedule['preference_order']!r}")

    markdown = schedule_markdown(schedule, "Self-test schedule", "self-test.json")
    if "### 09:00 - 10:00 - Main Stage - Speaker A keynote" not in markdown:
        raise AssertionError(f"markdown heading format is wrong: {markdown!r}")
    if markdown.count("- **Note:**") != len(schedule["schedule"]):
        raise AssertionError(f"markdown note count is wrong: {markdown!r}")
    if any(hidden_field in markdown for hidden_field in ("score", "matched", "filler")):
        raise AssertionError(f"markdown should not expose scoring fields: {markdown!r}")

    topic_first_config = {
        "topics": ["Governance"],
        "speakers": ["Speaker A"],
        "settings": {"fill_empty_slots": False, "min_gap_minutes": 0, "fallback_score": 1, "max_unscheduled_matches": 10},
    }
    topic_first_schedule = build_schedule(events, topic_first_config)
    topic_first_titles = [item["title"] for item in topic_first_schedule["schedule"]]
    if topic_first_titles != ["Topic priority"]:
        raise AssertionError(f"top-level config key order should make topics win: {topic_first_titles!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a personal non-overlapping AI Week schedule.")
    parser.add_argument(
        "--events",
        default=DEFAULT_EVENTS_PATH,
        type=Path,
        help="Enriched events JSON path. Defaults to output/data/events.json.",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        type=Path,
        help="Attendee profile JSON path. Defaults to input/profiles/attendee_profile.json.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        type=Path,
        help="Output schedule JSON path. Defaults to output/data/custom_schedule.json.",
    )
    parser.add_argument(
        "--markdown-output",
        default=None,
        type=Path,
        help="Markdown output path. Defaults to output/docs/<output-stem>_YYYYMMDD_HHMMSS.md.",
    )
    parser.add_argument(
        "--no-markdown",
        action="store_true",
        help="Do not generate the attendee Markdown document.",
    )
    parser.add_argument("--self-test", action="store_true", help="Run embedded tests and exit.")
    return parser


def main(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.self_test:
        run_self_test()
        print("self-test passed")
        return 0

    markdown_path = None
    try:
        events = load_events(args.events)
        config = load_config(args.config)
        schedule = build_schedule(events, config)
        write_schedule(schedule, args.output)
        if not args.no_markdown:
            markdown_path = args.markdown_output or timestamped_markdown_path(
                args.output,
                dt.datetime.now().astimezone(),
            )
            write_schedule_markdown(
                schedule,
                markdown_path,
                markdown_title_from_output(args.output),
                args.output.name,
            )
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print(f"selected {len(schedule['schedule'])} events")
    print(f"unscheduled_conflicts: {len(schedule['unscheduled_conflicts'])}")
    print(f"output: {args.output}")
    if markdown_path is not None:
        print(f"markdown: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
