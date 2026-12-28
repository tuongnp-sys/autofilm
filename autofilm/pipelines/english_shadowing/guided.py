"""Build guided scenes: one speaker per line, contextual translation and speaking tips."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from autofilm.core.models import EnglishClipPlan, LessonLine, Transcript, TranscriptSegment, WordTiming
from autofilm.media.ffmpeg_ops import ffmpeg, find_binary
from autofilm.pipelines.english_shadowing.curation import LEVELS, _make_clip, _parse_vocab, estimate_level
from autofilm.pipelines.english_shadowing.prompts import SYSTEM
from autofilm.providers.base import ProviderError
from autofilm.providers.llm import LLMClient

ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "st.", "jr.", "sr.", "vs.", "prof."}
END = re.compile(r"[.!?…][\"')\]]*$")


def _ends(word: str) -> bool:
    lower = word.lower()
    if lower in ABBREVIATIONS or re.fullmatch(r"([a-z]\.){2,}", lower):
        return False
    return bool(END.search(word))


def _split_long(group: list[WordTiming], max_words: int) -> list[list[WordTiming]]:
    if len(group) <= max_words:
        return [group]
    middle = len(group) / 2

    def score(i: int) -> float:
        before, after = group[i - 1], group[i]
        bonus = 3.0 if before.word.endswith((",", ";", ":")) else 2.0 if after.word.lower() in {"and", "but", "so", "because", "or"} else 0.0
        return bonus + (after.start - before.end) * 2 - abs(i - middle) / len(group) * 4

    cut = max(range(4, len(group) - 3), key=score)
    return _split_long(group[:cut], max_words) + _split_long(group[cut:], max_words)


def sentences(transcript: Transcript, max_words: int = 18) -> list[TranscriptSegment]:
    """One short sentence per segment, so each line has a single speaker."""
    words: list[WordTiming] = []
    for segment in transcript.segments:
        if segment.words:
            words.extend(segment.words)
        else:
            tokens = segment.text.split()
            step = max(segment.end - segment.start, 0.1) / max(len(tokens), 1)
            words += [WordTiming(word=t, start=segment.start + i * step, end=segment.start + (i + 1) * step) for i, t in enumerate(tokens)]

    groups: list[list[WordTiming]] = []
    current: list[WordTiming] = []
    for word in words:
        if current and word.start - current[-1].end > 2.5:
            groups.append(current)
            current = []
        current.append(word)
        if _ends(word.word):
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    groups = [part for group in groups for part in _split_long(group, max_words)]
    return [
        TranscriptSegment(id=i, start=g[0].start, end=g[-1].end, text=" ".join(w.word for w in g), words=g)
        for i, g in enumerate(groups, start=1)
    ]


def _count(lines: list[TranscriptSegment]) -> int:
    return sum(len(s.text.split()) for s in lines)


def _halve(lines: list[TranscriptSegment], limit: float) -> list[list[TranscriptSegment]]:
    span = lines[-1].end - lines[0].start
    if span <= limit or len(lines) < 4:
        return [lines]
    middle = lines[0].start + span / 2
    cuts = range(2, len(lines) - 1)
    cut = max(cuts, key=lambda i: (lines[i].start - lines[i - 1].end) * 4 - abs(lines[i].start - middle) / span * 10)
    return _halve(lines[:cut], limit) + _halve(lines[cut:], limit)


def scenes(lines: list[TranscriptSegment], *, limit: float = 50.0) -> list[list[TranscriptSegment]]:
    """Group sentences into scenes, cutting at long pauses."""
    runs: list[list[TranscriptSegment]] = []
    for line in lines:
        if runs and line.start - runs[-1][-1].end <= 6.0:
            runs[-1].append(line)
        else:
            runs.append([line])

    merged: list[list[TranscriptSegment]] = []
    for run in runs:
        if merged and min(_count(run), _count(merged[-1])) < 15 and run[-1].end - merged[-1][0].start <= limit + 15:
            merged[-1].extend(run)
        else:
            merged.append(list(run))
    return [scene for run in merged for scene in _halve(run, limit)]


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9$]+", text.lower()))


def _grayness(source: Path, at: float) -> float:
    """Share of colourless pixels in the frame at `at` seconds."""
    raw = subprocess.run(
        [find_binary("ffmpeg"), "-v", "error", "-ss", f"{at:.2f}", "-i", str(source), "-frames:v", "1",
         "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    ).stdout
    pixels = [raw[i : i + 3] for i in range(0, len(raw) - 2, 3)]
    if not pixels:
        return 0.0
    return sum(1 for p in pixels if max(p) - min(p) < 12) / len(pixels)


def drop_replays(lines: list[TranscriptSegment], source: Path) -> list[TranscriptSegment]:
    """Remove greyed-out repeat drills that some teaching videos insert after a scene."""
    kept: list[TranscriptSegment] = []
    for line in lines:
        words = _tokens(line.text)
        recent = kept[-10:]
        if words and recent and any(len(words & _tokens(r.text)) / len(words) >= 0.5 for r in recent):
            if _grayness(source, (line.start + line.end) / 2) > 0.75:
                before = recent[-1]
                if _grayness(source, (before.start + before.end) / 2) < 0.6:
                    continue
        kept.append(line)
    return [s.model_copy(update={"id": i}) for i, s in enumerate(kept, start=1)]


def _object(data: Any, key: str = "lines") -> dict:
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = {key: data} if "id" in data[0] else data[0]
    if not isinstance(data, dict):
        raise ProviderError("Unexpected LLM response")
    return data


def _by_id(items: Any) -> dict[int, dict]:
    found: dict[int, dict] = {}
    for item in items or []:
        if isinstance(item, dict):
            try:
                found[int(item.get("id"))] = item
            except (TypeError, ValueError):
                continue
    return found


def _montage(source: Path, spans: list[tuple[float, float]], video: bool) -> tuple[bytes, str, list[float]]:
    """Stitch short spans into one clip and return where each span starts in it."""
    suffix, mime = (".mp4", "video/mp4") if video else (".mp3", "audio/mp3")
    offsets: list[float] = []
    with tempfile.TemporaryDirectory() as tmp:
        listing, at = [], 0.0
        for n, (start, end) in enumerate(spans):
            part = Path(tmp) / f"{n}{suffix}"
            part.write_bytes(_clip_media(source, start, end, video)[0])
            listing.append(f"file '{part.as_posix()}'\n")
            offsets.append(at)
            at += end - start
        index = Path(tmp) / "list.txt"
        index.write_text("".join(listing), encoding="utf-8")
        out = Path(tmp) / f"montage{suffix}"
        ffmpeg(["-f", "concat", "-safe", "0", "-i", str(index), "-c", "copy", str(out)])
        return out.read_bytes(), mime, offsets


def _voice_montage(
    source: Path, lines: list[TranscriptSegment], groups: list[int], confidence: list[float], video: bool,
) -> tuple[bytes, str, list[dict]]:
    """A clip with a couple of clear samples of each voice group."""
    picks: list[tuple[int, TranscriptSegment]] = []
    for group in sorted(set(groups) - {0})[:6]:
        members = [i for i, g in enumerate(groups) if g == group]
        members.sort(key=lambda i: (lines[i].end - lines[i].start < 1.2, -confidence[i]))
        picks += [(group, lines[i]) for i in members[:2]]
    spans = [(max(s.start - 0.2, 0.0), min(s.end + 0.2, s.start + 3.8)) for _, s in picks]
    media, mime, offsets = _montage(source, spans, video)
    legend = [{"voice": g, "at": round(at, 1), "en": s.text} for (g, s), at in zip(picks, offsets)]
    return media, mime, legend


def fill_speakers(llm: LLMClient, info: dict, lines: list[TranscriptSegment], source: Path, video: bool) -> None:
    """Name the speaker of lines whose voice was unclear, looking at just those moments."""
    known, hints = info["speakers"], info.get("hints") or {}
    unclear = [i for i, s in enumerate(lines) if str(s.id) not in known]

    def near(i: int) -> str:
        if not 0 <= i < len(lines):
            return ""
        return f"{known.get(str(lines[i].id), '?')}: {lines[i].text}"

    for first in range(0, len(unclear), 15):
        batch = unclear[first : first + 15]
        spans = [(max(lines[i].start - 0.5, 0.0), min(lines[i].end + 0.5, lines[i].start + 5.0)) for i in batch]
        media, mime, offsets = _montage(source, spans, video)
        rows = []
        for i, (start, _), at in zip(batch, spans, offsets):
            s = lines[i]
            row = {"id": s.id, "at": round(at + s.start - start, 1), "en": s.text, "before": near(i - 1), "after": near(i + 1)}
            if str(s.id) in hints:
                row["hint"] = hints[str(s.id)]
            rows.append(row)
        prompt = (
            f"Story: {info['summary']}\nCast: {json.dumps(info['cast'], ensure_ascii=False)}\n"
            "The attached clip stitches together short lines whose speaker is unclear. `at` is seconds into the clip. "
            "For each line say who speaks it, using the voice, who is on screen, `hint` and the surrounding lines. "
            "Reuse cast names exactly. A person never addresses themselves by name. "
            "If it is someone outside the cast, give a short role such as Vendor.\n"
            f"{json.dumps(rows, ensure_ascii=False)}\n"
            'Return JSON {"lines":[{"id":1,"speaker":"name"}]}.'
        )
        found = _by_id(_object(llm.complete_json(prompt, audio=media, mime=mime)).get("lines"))
        cast = {str(c["name"]).casefold(): str(c["name"]) for c in info["cast"]}
        for i in batch:
            name = str(found.get(lines[i].id, {}).get("speaker") or "").strip()[:30]
            if not name or name == "?":
                continue
            if name.casefold() not in cast:
                name = name[:1].upper() + name[1:]
                cast[name.casefold()] = name
                info["cast"].append({"name": name, "who": ""})
            known[str(lines[i].id)] = cast[name.casefold()]


def overview(
    llm: LLMClient, title: str, lines: list[TranscriptSegment],
    *, source: Path | None = None, video: bool = True,
) -> dict:
    groups, confidence, guesses = [0] * len(lines), [0.0] * len(lines), [0] * len(lines)
    if source is not None:
        try:
            from autofilm.providers.voices import voice_groups

            groups, confidence, guesses = voice_groups(source, [(s.start, s.end) for s in lines])
        except Exception:  # noqa: BLE001 - voice grouping is an optional aid
            groups = [0] * len(lines)
    media, mime, extra = None, "audio/mp3", ""
    if any(groups) and source is not None:
        media, mime, legend = _voice_montage(source, lines, groups, confidence, video)
        transcript = "\n".join(f"[voice {g or '?'}] {s.text}" for s, g in zip(lines, groups))
        extra = (
            "Lines were grouped by voice; the same number is the same person and ? is unclear. "
            f"The attached clip samples each voice group: {json.dumps(legend, ensure_ascii=False)}\n"
            'Also return "voices": a list of {"voice": group number, "name": cast name} for every group. '
            "Two groups may share a name only if they are clearly the same person.\n"
        )
    else:
        transcript = "\n".join(s.text for s in lines)
    prompt = (
        f"Video title: {title}\nTranscript:\n{transcript}\n\n{extra}"
        "Return JSON with: "
        '"level": one CEFR level (A1, A2, B1, B2, C1) for the whole video; '
        '"summary": three English sentences about what happens; '
        '"cast": a list of {"name": short name, "who": short English description including gender and appearance if clear}. '
        "Use character names from the dialogue; give unnamed people a role such as Vendor. "
        '"pronouns": Vietnamese instructions on how each speaker addresses the others, e.g. "Anna gọi sếp là cô, xưng em".'
    )
    data = _object(llm.complete_json(prompt, system=SYSTEM, audio=media, mime=mime))
    cast = [c for c in data.get("cast") or [] if isinstance(c, dict) and c.get("name")]
    level = str(data.get("level") or "").upper()

    names: dict[int, str] = {}
    for item in data.get("voices") or []:
        if isinstance(item, dict) and item.get("name"):
            try:
                names[int(item.get("voice"))] = str(item["name"]).strip()[:30]
            except (TypeError, ValueError):
                continue
    known = {str(c["name"]).casefold() for c in cast}
    for name in dict.fromkeys(names.values()):
        if name.casefold() not in known:
            cast.append({"name": name, "who": ""})
    canonical = {str(c["name"]).casefold(): str(c["name"]) for c in cast}
    names = {g: canonical.get(n.casefold(), n) for g, n in names.items()}
    speakers = {str(s.id): names[g] for s, g in zip(lines, groups) if g in names}
    hints: dict[str, str] = {}
    for s, g in zip(lines, guesses):
        if g in names:
            hints[str(s.id)] = f"voice sounds most like {names[g]}"
        elif g == -1 and names:
            hints[str(s.id)] = "voice sounds unlike the main cast"
    info = {
        "level": level if level in LEVELS else estimate_level(lines),
        "summary": str(data.get("summary") or ""),
        "cast": cast,
        "pronouns": json.dumps(data.get("pronouns") or "", ensure_ascii=False),
        "speakers": speakers,
        "hints": hints,
    }
    if speakers and source is not None:
        fill_speakers(llm, info, lines, source, video)
    return info


def _clip_media(source: Path, start: float, end: float, video: bool) -> tuple[bytes, str]:
    with tempfile.TemporaryDirectory() as tmp:
        span = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(source)]
        if video:
            out = Path(tmp) / "clip.mp4"
            ffmpeg([*span, "-vf", "scale=480:-2,fps=6", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                    "-c:a", "aac", "-b:a", "48k", "-ac", "1", str(out)])
            return out.read_bytes(), "video/mp4"
        out = Path(tmp) / "clip.mp3"
        ffmpeg([*span, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", str(out)])
        return out.read_bytes(), "audio/mp3"


def _scene_prompt(
    info: dict, scene: list[TranscriptSegment], start: float, context: str, vocab_max: int, used: list[str],
) -> str:
    known, hints = info.get("speakers") or {}, info.get("hints") or {}
    rows = []
    for s in scene:
        row = {"id": s.id, "at": round(s.start - start, 1), "speaker": known.get(str(s.id), "?"), "en": s.text}
        if str(s.id) in hints:
            row["hint"] = hints[str(s.id)]
        rows.append(row)
    schema = {
        "title": "short Vietnamese title naming this scene, sentence case",
        "description": "one Vietnamese sentence setting the situation",
        "lines": [{
            "id": 1,
            "speaker": "name",
            "en": "the English line",
            "vi": "natural spoken Vietnamese",
            "tip": "short Vietnamese speaking tip, or empty",
            "key": False,
        }],
        "vocab": [{"term": "exact words from a line", "ipa": "/.../", "meaning_vi": "meaning here", "example": "new simple sentence", "kind": "word | phrasal_verb | idiom | collocation"}],
    }
    return (
        f"Story: {info['summary']}\nCast: {json.dumps(info['cast'], ensure_ascii=False)}\n"
        f"Vietnamese pronouns to keep consistent: {info['pronouns']}\n{context}"
        f"Scene lines (`at` is seconds from the start of the scene):\n{json.dumps(rows, ensure_ascii=False)}\n\n"
        "For every line id:\n"
        "- speaker: keep a given speaker. For ? decide from `hint`, the voices, who is on screen and the flow of the conversation. "
        "Reuse cast names exactly; a person never addresses themselves by name.\n"
        "- en: keep the wording; only fix clear speech-recognition mistakes or punctuation. Write clock times like 11:50.\n"
        "- vi: natural, idiomatic Vietnamese dialogue that fits who is speaking to whom, without adding content. "
        "Follow the pronoun rules; someone talking to the camera uses 'mình' and 'các bạn'.\n"
        "- tip: one short tip in Vietnamese about linking, stress or intonation, on at most 4 lines where it really helps; otherwise empty.\n"
        "- key: true for the 3-5 most reusable everyday sentences in this scene.\n"
        f"Pick up to {vocab_max} useful words or set expressions that appear word for word in the lines. "
        "Prefer collocations, phrasal verbs and idioms over plain adjective-noun pairs or whole sentences. "
        "Each term must be a complete expression, never ending in an article.\n"
        + (f"Skip expressions already taught: {', '.join(used)}.\n" if used else "") +
        f"Return JSON shaped like: {json.dumps(schema, ensure_ascii=False)}"
    )


def _similar(original: str, edited: str) -> bool:
    a, b = original.split(), edited.split()
    return bool(b) and abs(len(a) - len(b)) <= max(2, len(a) // 3)


def curate_scene(
    llm: LLMClient, info: dict, scene: list[TranscriptSegment], source: Path, index: int,
    *, padding: float, total: float | None, vocab_max: int, video: bool = True, context: str = "",
    used: list[str] | None = None,
) -> EnglishClipPlan:
    used = used or []
    known = info.get("speakers") or {}
    start = max(scene[0].start - 0.3, 0.0)
    media, mime = None, "audio/mp3"
    if any(str(s.id) not in known for s in scene):
        media, mime = _clip_media(source, start, scene[-1].end + 0.3, video)
    prompt = _scene_prompt(info, scene, start, context, vocab_max, used)
    for _ in range(2):
        data = _object(llm.complete_json(prompt, system=SYSTEM, audio=media, mime=mime))
        by_id = _by_id(data.get("lines"))
        if sum(1 for s in scene if by_id.get(s.id, {}).get("vi")) >= len(scene) * 0.8:
            break
    else:
        raise ProviderError("Scene curation missed too many lines")

    cast = {str(c["name"]).casefold(): str(c["name"]) for c in info["cast"]}
    lines: list[LessonLine] = []
    for s in scene:
        item = by_id.get(s.id, {})
        en = str(item.get("en") or "").strip()
        name = known.get(str(s.id)) or str(item.get("speaker") or "").strip()[:30]
        if name == "?":
            name = ""
        lines.append(LessonLine(
            id=s.id, start=s.start, end=s.end,
            en=en if _similar(s.text, en) else s.text,
            vi=str(item.get("vi") or "").strip(),
            speaker=cast.get(name.casefold(), name),
            tip=str(item.get("tip") or "").strip(),
            key=item.get("key") is True,
        ))
    for extra in [line for line in lines if line.tip][4:]:
        extra.tip = ""
    for line in lines:
        if len(line.en.split()) < 2:
            line.key = False
    keys = [line for line in lines if line.key]
    for extra in keys[5:]:
        extra.key = False
    if len(keys) < 2:
        for line in sorted(lines, key=lambda l: abs(len(l.en.split()) - 6))[:3]:
            line.key = True

    spoken = " ".join(line.en for line in lines).lower()
    seen = {u.lower() for u in used}
    vocab = [
        v for v in _parse_vocab(data.get("vocab") or [], vocab_max)
        if v.term.lower() in spoken and v.term.lower() not in seen
        and v.term.lower().split()[-1] not in {"a", "an", "the"} and not v.term.endswith(("?", "!", "."))
    ]
    title = str(data.get("title") or f"Cảnh {index}").strip()
    words = title.split()
    if len(words) > 2 and all(w[:1].isupper() for w in words):
        title = title.lower()
    clip = _make_clip(
        index, scene, lines, padding=padding, total=total, level=info["level"],
        title=title[:1].upper() + title[1:], vocab=vocab, description=str(data.get("description") or ""),
    )
    clip.guided = True
    return clip


def curate_guided(
    llm: LLMClient, transcript: Transcript, source: Path, title: str,
    *, padding: float, total: float | None, vocab_max: int, video: bool = True, cache: Path | None = None,
) -> list[EnglishClipPlan]:
    """`cache` keeps finished scenes so an interrupted run can pick up where it stopped."""
    lines = sentences(transcript)
    if not lines:
        raise ProviderError("Transcript has no usable sentences")
    if video:
        lines = drop_replays(lines, source)

    digest = hashlib.sha1(json.dumps([[s.start, s.text] for s in lines]).encode()).hexdigest()
    saved: dict = {}
    if cache and cache.exists():
        saved = json.loads(cache.read_text(encoding="utf-8"))
        if saved.get("digest") != digest:
            saved = {}
    saved.setdefault("digest", digest)
    saved.setdefault("clips", {})

    def remember() -> None:
        if cache:
            cache.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    if "info" not in saved:
        saved["info"] = overview(llm, title, lines, source=source, video=video)
        remember()
    info = saved["info"]

    clips: list[EnglishClipPlan] = []
    context = ""
    used: list[str] = []
    for index, scene in enumerate(scenes(lines), start=1):
        key = str(index)
        if key in saved["clips"]:
            clip = EnglishClipPlan.model_validate(saved["clips"][key])
        else:
            clip = curate_scene(llm, info, scene, source, index, padding=padding, total=total,
                                vocab_max=vocab_max, video=video, context=context, used=used)
            saved["clips"][key] = clip.model_dump(mode="json")
            remember()
        clips.append(clip)
        used += [v.term for v in clip.vocab]
        context = "Previous scene ended with: " + " | ".join(
            f"{l.speaker or '?'}: {l.en} ({l.vi})" for l in clip.lines[-4:]
        ) + "\n"
    for before, after in zip(clips, clips[1:]):
        if before.end > after.start:
            middle = round((before.lines[-1].end + after.lines[0].start) / 2, 3)
            before.end = after.start = middle
    return clips


