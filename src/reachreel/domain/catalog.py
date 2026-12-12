"""Catalog records and deterministic footage evaluation.

The single-video domain models do not represent collections, cached observations,
or independent user curation.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

CATALOG_SCHEMA_VERSION = 1
PRESETS = ("broll", "vlog", "all")
QUALITY_TIERS = ("pick", "keep", "reject")
DEFECT_FLAGS = (
    "too_short", "blurry", "severe_shake", "underexposed", "overexposed",
    "black_or_covered", "static_only", "live_photo_companion",
)
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]+")


@dataclass
class CatalogSource:
    filename: str
    relative_path: str
    size_bytes: int
    mtime_ns: int
    captured_at: str | None = None
    gps_coarse: str | None = None
    start_sec: float | None = None
    end_sec: float | None = None


@dataclass
class TechnicalMetrics:
    analyzer_version: int
    duration: float
    width: int
    height: int
    coded_width: int
    coded_height: int
    rotation: float
    fps: float
    has_audio: bool
    sharpness: float
    shake: float
    exposure_mean: float
    clipped_highlight_ratio: float
    black_ratio: float
    static_ratio: float
    speech_present: bool | None
    visual_signature: str
    flags: list[str] = field(default_factory=list)
    duplicate_group: str | None = None
    group_rank: int | None = None
    black_intervals: list[tuple[float, float]] = field(default_factory=list)
    static_intervals: list[tuple[float, float]] = field(default_factory=list)
    sample_windows: list[tuple[float, float]] = field(default_factory=list)
    cache_key: str = ""


@dataclass
class SemanticSummary:
    vision_model: str
    prompt_version: str
    content_language: str
    title: str
    description: str
    tags: list[str]
    shot_type: str
    mood: str
    has_people: bool | None
    aesthetic_note: str
    quality_tier: str
    cache_key: str = ""


@dataclass
class UserCuration:
    decision: str | None = None
    title: str | None = None
    tags: list[str] = field(default_factory=list)
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UserCuration:
        curation = cls(**data)
        if curation.tags is None:
            curation.tags = []
        if curation.note is None:
            curation.note = ""
        if (not isinstance(curation.tags, list) or not all(isinstance(tag, str) for tag in curation.tags)
                or not isinstance(curation.note, str)):
            raise ValueError("User curation requires a list of tags and a text note.")
        return curation


@dataclass
class Keyframe:
    time_sec: float
    path: str


@dataclass
class CatalogItem:
    video_key: str
    source: CatalogSource
    tier0_technical: TechnicalMetrics
    keyframes: list[Keyframe]
    tier1_semantic: SemanticSummary | None = None
    user_curation: UserCuration = field(default_factory=UserCuration)
    media_type: str = "video"

    @property
    def span(self) -> tuple[float | None, float | None]:
        return self.source.start_sec, self.source.end_sec

    @property
    def title(self) -> str:
        semantic_title = self.tier1_semantic.title if self.tier1_semantic else ""
        return self.user_curation.title or semantic_title or self.source.filename

    @property
    def tags(self) -> list[str]:
        semantic_tags = self.tier1_semantic.tags if self.tier1_semantic else []
        return list(dict.fromkeys([*self.user_curation.tags, *semantic_tags]))

    def search_fields(self) -> dict[str, str | list[str]]:
        semantic = self.tier1_semantic
        return {
            "title": self.title,
            "relative_path": self.source.relative_path,
            "tags": self.tags,
            "note": self.user_curation.note,
            "semantic_title": semantic.title if semantic else "",
            "description": semantic.description if semantic else "",
            "mood": semantic.mood if semantic else "",
            "shot_type": semantic.shot_type if semantic else "",
        }


@dataclass
class Catalog:
    schema_version: int
    created_at: str
    updated_at: str
    source_root: str
    source_volume: str
    summary: dict[str, Any]
    items: list[CatalogItem]
    tier0_settings: str = ""
    include_live_photos: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Catalog:
        if data.get("schema_version") != CATALOG_SCHEMA_VERSION:
            raise ValueError("Unsupported catalog schema version.")
        items = []
        for item in data["items"]:
            semantic = item.get("tier1_semantic")
            items.append(CatalogItem(
                video_key=item["video_key"],
                source=CatalogSource(**item["source"]),
                tier0_technical=TechnicalMetrics(**item["tier0_technical"]),
                keyframes=[Keyframe(**frame) for frame in item["keyframes"]],
                tier1_semantic=SemanticSummary(**semantic) if semantic else None,
                user_curation=UserCuration.from_dict(item.get("user_curation") or {}),
                media_type=item.get("media_type", "video"),
            ))
        return cls(**{**data, "items": items})


@dataclass
class SelectionEntry:
    video_key: str
    relative_path: str
    title: str
    selection_reason: str
    start_sec: float | None = None
    end_sec: float | None = None


@dataclass
class SelectionResult:
    schema_version: int
    name: str
    created_at: str
    filters: dict[str, Any]
    items: list[SelectionEntry]


@dataclass(frozen=True)
class PickOptions:
    theme: str = ""
    preset: str = "broll"
    quality: str = "all"
    exclude_flags: tuple[str, ...] = ()
    best_per_group: bool = False
    orientation: str | None = None
    no_people: bool = False
    has_speech: bool | None = None
    top: int | None = None
    rerank: bool = False


def defect_flags(metrics: TechnicalMetrics, preset: str = "broll") -> list[str]:
    """Classify technical measurements using a named use-case profile."""
    vlog = preset == "vlog"
    tests = {
        "too_short": metrics.duration < (0.6 if vlog else 0.85),
        "blurry": metrics.sharpness < (16 if vlog else 25),
        "severe_shake": metrics.shake > (0.035 if vlog else 0.022),
        "underexposed": metrics.exposure_mean < (0.10 if vlog else 0.14),
        "overexposed": metrics.exposure_mean > 0.93 or metrics.clipped_highlight_ratio > 0.65,
        "black_or_covered": metrics.black_ratio >= 0.5,
        "static_only": metrics.static_ratio >= 0.9,
        "live_photo_companion": "live_photo_companion" in metrics.flags,
    }
    return [flag for flag, present in tests.items() if present]


def take_rank(item: CatalogItem) -> tuple[float, ...]:
    metrics = item.tier0_technical
    defects = set(metrics.flags) - {"static_only", "live_photo_companion"}
    return (len(defects), metrics.black_ratio, metrics.shake, -metrics.sharpness,
            abs(metrics.exposure_mean - 0.5), -metrics.duration)


def _capture_time(item: CatalogItem) -> datetime | None:
    value = item.source.captured_at
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _share_subject(left: CatalogItem, right: CatalogItem) -> bool:
    a, b = left.tier1_semantic, right.tier1_semantic
    if a is None or b is None:
        return False
    previous, current = left.tier0_technical, right.tier0_technical
    if ((previous.width > previous.height, previous.width < previous.height)
            != (current.width > current.height, current.width < current.height)):
        return False

    def normalized(value: str) -> str:
        return unicodedata.normalize("NFKC", value).strip().casefold()

    common = {normalized(tag) for tag in a.tags} & {normalized(tag) for tag in b.tags}
    common = {tag for tag in common if len(tag) >= 2}
    title_a, title_b = normalized(a.title), normalized(b.title)
    return len(common) >= 2 and any(tag in title_a and tag in title_b for tag in common)


def continuous_takes(items: list[CatalogItem | None]) -> list[tuple[int, ...]]:
    """Find closely timed, distinct clips about the same subject in one folder."""
    folders: dict[PurePosixPath, list[tuple[datetime, int, CatalogItem]]] = {}
    for index, item in enumerate(items):
        if item is not None and (captured := _capture_time(item)) is not None:
            folder = PurePosixPath(item.source.relative_path).parent
            start = captured + timedelta(seconds=item.source.start_sec or 0)
            folders.setdefault(folder, []).append((start, index, item))

    groups: list[tuple[int, ...]] = []
    for takes in folders.values():
        takes.sort(key=lambda row: (row[0], row[1]))
        group: list[tuple[datetime, int, CatalogItem]] = []
        for start, index, item in takes:
            if group:
                previous_start, _, previous = group[-1]
                gap = (start - previous_start).total_seconds() - previous.tier0_technical.duration
                duplicate = item.tier0_technical.duplicate_group
                if (len(group) == 3 or start <= previous_start or not -1.5 <= gap <= 12
                        or any(peer.video_key == item.video_key or (
                            duplicate and peer.tier0_technical.duplicate_group == duplicate
                        ) or not _share_subject(peer, item) for _, _, peer in group)):
                    groups.append(tuple(member for _, member, _ in group))
                    group = []
            group.append((start, index, item))
        if group:
            groups.append(tuple(member for _, member, _ in group))
    return sorted((group for group in groups if len(group) >= 2), key=min)


def _visual_bytes(item: CatalogItem) -> bytes:
    try:
        return bytes.fromhex(item.tier0_technical.visual_signature)
    except ValueError:
        return b""


def rank_duplicate_groups(items: list[CatalogItem]) -> None:
    """Group visually similar nearby takes, then rank each group by measured quality."""
    groups: list[list[int]] = []
    captions = [_capture_time(item) for item in items]
    signatures = [_visual_bytes(item) for item in items]
    for index, item in enumerate(items):
        item.tier0_technical.duplicate_group = None
        item.tier0_technical.group_rank = None
        for group in reversed(groups):
            anchor = group[0]
            peer = items[anchor]
            if peer.source.relative_path == item.source.relative_path:
                continue
            a, b = captions[index], captions[anchor]
            nearby = abs((a - b).total_seconds()) <= 600 if a and b else index - group[-1] <= 5
            same_content = item.video_key == peer.video_key and item.span == peer.span
            first, second = signatures[anchor], signatures[index]
            comparable = first and len(first) == len(second) and all(
                candidate.tier0_technical.sharpness >= 10 for candidate in (peer, item)
            )
            similar = comparable and sum(abs(x - y) for x, y in zip(first, second)) <= 18 * len(first)
            if same_content or (nearby and similar):
                group.append(index)
                break
        else:
            groups.append([index])
    duplicates = (group for group in groups if len(group) > 1)
    for number, group in enumerate(duplicates, 1):
        ranked = sorted(group, key=lambda index: take_rank(items[index]))
        for rank, index in enumerate(ranked, 1):
            items[index].tier0_technical.duplicate_group = f"grp_{number:03d}"
            items[index].tier0_technical.group_rank = rank


def _search_words(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    separated = _HAN.sub(r" \g<0> ", normalized)
    return tuple(re.findall(r"[^\W_]+", separated))


def _theme_score(item: CatalogItem, theme: tuple[str, ...]) -> int:
    fields = [_search_words(text) for value in item.search_fields().values()
              for text in ([value] if isinstance(value, str) else value)]
    words = {word for field in fields for word in field}
    han_words = {word for word in words if _HAN.fullmatch(word)}
    han_terms = {term[index:index + 2] for term in theme if _HAN.fullmatch(term)
                 for index in range(max(1, len(term) - 1))}
    score = sum(term in words for term in set(theme) if not _HAN.fullmatch(term))
    score += sum(any(term in word for word in han_words) for term in han_terms)
    phrase = f" {' '.join(theme)} "
    exact = any(phrase in f" {' '.join(field)} " for field in fields)
    if len(theme) == 1 and han_terms:
        exact = any(theme[0] in word for word in han_words)
    return score + (2 if exact else 0)


def _best_group_candidates(candidates: list[tuple[CatalogItem, int]]) -> list[tuple[CatalogItem, int]]:
    best: dict[str, int] = {}

    def preference(index: int) -> tuple[bool, float]:
        item, score = candidates[index]
        return score == 0, item.tier0_technical.group_rank or float("inf")

    for index, (item, _) in enumerate(candidates):
        group = item.tier0_technical.duplicate_group
        if group and (group not in best or preference(index) < preference(best[group])):
            best[group] = index
    return [candidate for index, candidate in enumerate(candidates)
            if best.get(candidate[0].tier0_technical.duplicate_group or "", index) == index]


def rank_candidates(catalog: Catalog, options: PickOptions) -> list[tuple[CatalogItem, int]]:
    """Apply structured filters and return deterministic candidates with theme scores."""
    explicit = set(options.exclude_flags)
    excluded = set(explicit)
    if options.preset != "all":
        excluded.update({"too_short", "blurry", "severe_shake", "black_or_covered"})
    if options.preset == "broll":
        excluded.update({"underexposed", "overexposed", "static_only"})
    if not catalog.include_live_photos:
        excluded.add("live_photo_companion")
    theme = _search_words(options.theme)
    results = []
    for item in catalog.items:
        if item.media_type != "video" or item.user_curation.decision == "reject":
            continue
        technical, semantic = item.tier0_technical, item.tier1_semantic
        if explicit.intersection(technical.flags) or excluded.intersection(defect_flags(technical, options.preset)):
            continue
        quality = item.user_curation.decision or (semantic.quality_tier if semantic else None)
        if options.quality != "all" and quality != options.quality:
            continue
        orientation = ("horizontal" if technical.width > technical.height else
                       "vertical" if technical.height > technical.width else "square")
        if options.orientation and options.orientation != orientation:
            continue
        if options.no_people and (semantic is None or semantic.has_people is not False):
            continue
        if options.has_speech is not None and technical.speech_present is not options.has_speech:
            continue
        score = _theme_score(item, theme) if theme else 0
        if not theme or score or options.rerank:
            results.append((item, score))
    tiers = {"pick": 0, "keep": 1, None: 2, "reject": 3}

    def sort_key(candidate: tuple[CatalogItem, int]) -> tuple:
        item, score = candidate
        semantic = item.tier1_semantic
        quality = item.user_curation.decision or (semantic.quality_tier if semantic else None)
        return (-score, tiers.get(quality, 2), take_rank(item), item.source.relative_path, item.source.start_sec or 0.0)

    ranked = sorted(results, key=sort_key)
    return _best_group_candidates(ranked) if options.best_per_group else ranked
