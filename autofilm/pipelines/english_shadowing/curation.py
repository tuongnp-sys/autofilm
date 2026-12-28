from __future__ import annotations

import re
from collections.abc import Callable

from autofilm.core.models import EnglishClipPlan, LessonLine, Transcript, TranscriptSegment, VocabItem, WordTiming
from autofilm.pipelines.english_shadowing.prompts import SYSTEM, curation_prompt
from autofilm.providers.base import ProviderError
from autofilm.providers.language import lookup_ipa, prefetch_ipa, translate_en_vi, translate_many
from autofilm.providers.llm import LLMClient

SENTENCE_END = re.compile(r"[.!?][\"')\]]*$")
LEVELS = {"A1", "A2", "B1", "B2", "C1"}
KINDS = {"word", "phrasal_verb", "idiom", "collocation"}
DEFAULT_TAGS = ["#hoctienganh", "#shadowing", "#englishlistening", "#luyennghe"]

STOPWORDS = set(
    """a about above after again against all also am an and any are aren't as at be because been before being
    below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during
    each few for from further get gets getting going gonna got had hadn't has hasn't have haven't having he he'd
    he'll he's her here here's hers herself him himself his how how's i i'd i'll i'm i've if in into is isn't it
    it's its itself just know let's like make many me more most much mustn't my myself no nor not now of off on
    once one only or other ought our ours ourselves out over own people really right said same say says see
    shan't she she'd she'll she's should shouldn't so some something such take than that that's the their theirs
    them themselves then there there's these they they'd they'll they're they've thing things think this those
    through to too under until up us very want was wasn't way we we'd we'll we're we've well were weren't what
    what's when when's where where's which while who who's whom why why's will with won't would wouldn't yeah
    yes you you'd you'll you're you've your yours yourself yourselves okay actually because maybe little""".split()
)


def split_sentences(transcript: Transcript, max_words: int = 18, max_seconds: float = 8.0) -> list[TranscriptSegment]:
    """Regroup word timings into short, speakable sentences."""
    words: list[WordTiming] = []
    for segment in transcript.segments:
        if segment.words:
            words.extend(segment.words)
            continue
        tokens = segment.text.split()
        if not tokens:
            continue
        step = max(segment.end - segment.start, 0.1) / len(tokens)
        words.extend(
            WordTiming(word=token, start=segment.start + i * step, end=segment.start + (i + 1) * step)
            for i, token in enumerate(tokens)
        )

    groups: list[list[WordTiming]] = []
    current: list[WordTiming] = []
    for word in words:
        if current:
            gap = word.start - current[-1].end
            too_long = len(current) >= max_words or word.end - current[0].start > max_seconds
            if gap > 0.9 or too_long:
                groups.append(current)
                current = []
        current.append(word)
        if SENTENCE_END.search(word.word) or (word.word.endswith((",", ";", ":")) and len(current) >= 10):
            groups.append(current)
            current = []
    if current:
        groups.append(current)

    merged: list[list[WordTiming]] = []
    for group in groups:
        if merged:
            prev = merged[-1]
            short = len(prev) < 4 or len(group) < 4
            fits = len(prev) + len(group) <= 12 and group[-1].end - prev[0].start <= max_seconds
            close = group[0].start - prev[-1].end <= 1.5
            unfinished = not SENTENCE_END.search(prev[-1].word) and group[0].start - prev[-1].end <= 2.5
            if fits and ((short and close) or unfinished):
                prev.extend(group)
                continue
        merged.append(list(group))

    return [
        TranscriptSegment(
            id=i,
            start=group[0].start,
            end=group[-1].end,
            text=" ".join(w.word for w in group),
            words=group,
        )
        for i, group in enumerate(merged, start=1)
    ]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z']+", text.lower())


def estimate_level(sentences: list[TranscriptSegment]) -> str:
    tokens = [t for s in sentences for t in _tokens(s.text)]
    if not tokens:
        return "A2"
    span = max(sentences[-1].end - sentences[0].start, 1.0)
    wpm = len(tokens) / span * 60
    long_ratio = sum(1 for t in tokens if len(t) >= 8) / len(tokens)
    words_per_line = len(tokens) / len(sentences)
    score = (wpm - 120) / 50 + (long_ratio - 0.08) * 8 + (words_per_line - 8) / 8
    if score < 0.5:
        return "A2"
    if score < 1.5:
        return "B1"
    if score < 2.8:
        return "B2"
    return "C1"


def find_candidates(
    sentences: list[TranscriptSegment],
    *,
    min_seconds: float,
    max_seconds: float,
    limit: int = 6,
) -> list[list[TranscriptSegment]]:
    if not sentences:
        return []
    scored: list[tuple[float, int, int]] = []
    for i, first in enumerate(sentences):
        best: tuple[float, int, int] | None = None
        for j in range(i, len(sentences)):
            last = sentences[j]
            length = last.end - first.start
            if length > max_seconds:
                break
            if j > i and sentences[j].start - sentences[j - 1].end > 3.0:
                break
            if length < min_seconds:
                continue
            window = sentences[i : j + 1]
            tokens = [t for s in window for t in _tokens(s.text)]
            if not tokens:
                continue
            spoken = sum(s.end - s.start for s in window)
            content = {t for t in tokens if t not in STOPWORDS and len(t) > 3}
            confidences = [w.confidence for s in window for w in s.words if w.confidence is not None]
            clarity = sum(confidences) / len(confidences) if confidences else 0.8
            wpm = len(tokens) / max(length, 0.1) * 60
            pace = 1.0 - min(abs(wpm - 140) / 140, 1.0)
            ending = 0.5 if SENTENCE_END.search(last.text) else 0.0
            score = spoken / length + pace + clarity + ending + min(len(content), 30) / 15
            if best is None or score > best[0]:
                best = (score, i, j)
        if best:
            scored.append(best)

    scored.sort(reverse=True)
    chosen: list[tuple[int, int]] = []
    for _, i, j in scored:
        if all(j < a or i > b for a, b in chosen):
            chosen.append((i, j))
        if len(chosen) >= limit:
            break

    if not chosen:
        # Source shorter than the minimum: use as much of the beginning as fits.
        window = [sentences[0]]
        for sentence in sentences[1:]:
            if sentence.end - window[0].start > max_seconds:
                break
            window.append(sentence)
        return [window]
    return [sentences[i : j + 1] for i, j in chosen]


def split_parts(
    sentences: list[TranscriptSegment],
    *,
    min_seconds: float,
    max_seconds: float,
) -> list[list[TranscriptSegment]]:
    """Cut a whole transcript into consecutive, non-overlapping study parts."""
    parts: list[list[TranscriptSegment]] = []
    current: list[TranscriptSegment] = []
    for sentence in sentences:
        if current:
            length = sentence.end - current[0].start
            gap = sentence.start - current[-1].end
            filled = current[-1].end - current[0].start
            if length > max_seconds or gap > 8.0 or (gap > 3.0 and filled >= min_seconds):
                parts.append(current)
                current = []
        current.append(sentence)
    if current:
        parts.append(current)

    def size(part: list[TranscriptSegment]) -> int:
        return sum(len(_tokens(s.text)) for s in part)

    merged: list[list[TranscriptSegment]] = []
    for part in parts:
        if merged:
            prev = merged[-1]
            small = min(size(prev), size(part)) < 12 or part[-1].end - part[0].start < min_seconds / 2
            if small and part[-1].end - prev[0].start <= max_seconds * 1.4:
                prev.extend(part)
                continue
        merged.append(list(part))
    # Drop isolated one- or two-word noises.
    kept = [p for p in merged if size(p) >= 4]
    return kept or merged[:1]


def _bounds(window: list[TranscriptSegment], padding: float, total: float | None) -> tuple[float, float]:
    start = max(window[0].start - padding, 0.0)
    end = window[-1].end + padding
    if total:
        end = min(end, total)
    return round(start, 3), round(end, 3)


def _lines(window: list[TranscriptSegment], translations: dict[int, str]) -> list[LessonLine]:
    return [LessonLine(id=s.id, start=s.start, end=s.end, en=s.text, vi=translations.get(s.id, "")) for s in window]


def _make_clip(
    index: int,
    window: list[TranscriptSegment],
    lines: list[LessonLine],
    *,
    padding: float,
    total: float | None,
    level: str,
    title: str,
    vocab: list[VocabItem],
    description: str = "",
    hashtags: list[str] | None = None,
) -> EnglishClipPlan:
    start, end = _bounds(window, padding, total)
    return EnglishClipPlan(
        clip_id=f"clip{index:02d}",
        start=start,
        end=end,
        level=level if level in LEVELS else "B1",
        title=title.strip() or "Luyện nghe nói tiếng Anh",
        transcript_en=" ".join(line.en for line in lines),
        translation_vi=" ".join(line.vi for line in lines if line.vi),
        lines=lines,
        vocab=vocab,
        description=description.strip(),
        hashtags=hashtags or list(DEFAULT_TAGS),
    )


def _vocab_candidates(window: list[TranscriptSegment], max_items: int) -> dict[str, str]:
    seen: dict[str, str] = {}
    for sentence in window:
        for match in re.finditer(r"[A-Za-z']+", sentence.text):
            raw = match.group(0)
            token = raw.lower()
            if token in STOPWORDS or len(token) < 5 or "'" in token or token in seen:
                continue
            # Skip names that appear capitalised mid-sentence.
            if raw[0].isupper() and sentence.text[: match.start()].rstrip()[-1:] not in ("", ".", "!", "?"):
                continue
            seen[token] = sentence.text
    ranked = sorted(seen, key=lambda t: (-len(t), t))
    return {token: seen[token] for token in ranked[: max_items * 3]}


def heuristic_vocab(
    window: list[TranscriptSegment],
    max_items: int,
    translate: Callable[[str], str],
    ipa: Callable[[str], str | None],
) -> list[VocabItem]:
    seen = _vocab_candidates(window, max_items)
    items: list[VocabItem] = []
    for token in seen:
        meaning = translate(token).strip().rstrip(".")
        if not meaning or meaning.lower() == token:
            continue
        items.append(VocabItem(term=token, ipa=ipa(token), meaning_vi=meaning, example=seen[token]))
        if len(items) >= max_items:
            break
    return items


def curate_heuristic(
    candidates: list[list[TranscriptSegment]],
    count: int,
    *,
    padding: float,
    total: float | None,
    vocab_max: int,
    translate: Callable[[str], str] = translate_en_vi,
    ipa: Callable[[str], str | None] = lookup_ipa,
) -> list[EnglishClipPlan]:
    if translate is translate_en_vi:
        windows = candidates[:count]
        words = [w for window in windows for w in list(_vocab_candidates(window, vocab_max))[: vocab_max + 2]]
        translate_many([s.text for window in windows for s in window] + words)
        if ipa is lookup_ipa:
            prefetch_ipa(words)
    clips = []
    for index, window in enumerate(candidates[:count], start=1):
        translations = {s.id: translate(s.text) for s in window}
        level = estimate_level(window)
        vocab = heuristic_vocab(window, vocab_max, translate, ipa)
        clips.append(
            _make_clip(
                index,
                window,
                _lines(window, translations),
                padding=padding,
                total=total,
                level=level,
                title="Luyện nghe nói tiếng Anh",
                vocab=vocab,
                description="Nghe đoạn hội thoại thực tế, hiểu nghĩa và luyện nói nhại theo từng câu.",
            )
        )
    return clips


def _parse_vocab(raw: list, max_items: int) -> list[VocabItem]:
    items = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        term = str(entry.get("term") or "").strip()
        meaning = str(entry.get("meaning_vi") or "").strip()
        if not term or not meaning:
            continue
        kind = str(entry.get("kind") or "word").strip().lower()
        items.append(
            VocabItem(
                term=term,
                ipa=str(entry.get("ipa") or "").strip() or None,
                meaning_vi=meaning,
                example=str(entry.get("example") or "").strip() or None,
                kind=kind if kind in KINDS else "word",
            )
        )
    return items[:max_items]


def curate_llm(
    llm: LLMClient,
    candidates: list[list[TranscriptSegment]],
    count: int,
    *,
    padding: float,
    total: float | None,
    vocab_min: int,
    vocab_max: int,
) -> list[EnglishClipPlan]:
    payload = [
        {"candidate_id": i, "lines": [{"id": s.id, "en": s.text} for s in window]}
        for i, window in enumerate(candidates)
    ]
    data = llm.complete_json(curation_prompt(payload, count, vocab_min, vocab_max), system=SYSTEM)
    raw_clips = data.get("clips") if isinstance(data, dict) else data
    if not isinstance(raw_clips, list):
        raise ProviderError("LLM curation response has no clips list")

    clips: list[EnglishClipPlan] = []
    used: set[int] = set()
    for raw in raw_clips:
        if not isinstance(raw, dict):
            continue
        try:
            cid = int(raw.get("candidate_id"))
        except (TypeError, ValueError):
            continue
        if cid in used or not 0 <= cid < len(candidates):
            continue
        used.add(cid)
        window = candidates[cid]
        translations: dict[int, str] = {}
        for item in raw.get("translations") or []:
            if isinstance(item, dict) and item.get("vi"):
                try:
                    translations[int(item.get("id"))] = str(item["vi"]).strip()
                except (TypeError, ValueError):
                    continue
        if not translations:
            continue
        for sentence in window:
            if sentence.id not in translations:
                translations[sentence.id] = translate_en_vi(sentence.text)
        tags = [str(t).strip() for t in raw.get("hashtags") or [] if str(t).strip()]
        tags = [t if t.startswith("#") else f"#{t}" for t in tags]
        clips.append(
            _make_clip(
                len(clips) + 1,
                window,
                _lines(window, translations),
                padding=padding,
                total=total,
                level=str(raw.get("level") or "").strip().upper() or estimate_level(window),
                title=str(raw.get("title") or ""),
                vocab=_parse_vocab(raw.get("vocab") or [], vocab_max),
                description=str(raw.get("description") or ""),
                hashtags=tags,
            )
        )
        if len(clips) >= count:
            break
    if not clips:
        raise ProviderError("LLM curation returned no usable clips")
    return clips
