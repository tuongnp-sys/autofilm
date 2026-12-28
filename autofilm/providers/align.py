"""Re-time a transcript locally. Cloud ASR text is good, but its word timings drift."""

from __future__ import annotations

import os
import re
from difflib import SequenceMatcher
from pathlib import Path

from autofilm.core.models import Transcript, TranscriptSegment, WordTiming
from autofilm.providers.asr import decode_audio

RATE = 16000
WINDOW = 22.0
LONG_GAP = 5.0


def _key(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word.lower())


def _anchors(words: list[str], local: list[WordTiming]) -> list[WordTiming | None]:
    matcher = SequenceMatcher(None, [_key(w) for w in words], [_key(w.word) for w in local], autojunk=False)
    anchors: list[WordTiming | None] = [None] * len(words)
    for block in matcher.get_matching_blocks():
        if block.size < 2:
            continue
        for k in range(block.size):
            anchors[block.a + k] = local[block.b + k]
    return anchors


def _split_gap(words: list[str], anchors: list[WordTiming | None], a: int, b: int, speech: list[tuple[float, float]]) -> int:
    """Choose where unmatched words between anchors a and b divide across a long silence."""
    between = list(range(a + 1, b))
    if not between:
        return b
    left_end, right_start = anchors[a].end, anchors[b].start
    # Prefer to break after a finished sentence.
    cuts = [i for i in range(a + 1, b + 1) if re.search(r"[.!?][\"')]*$", words[i - 1])] or [a + 1, b]
    left_speech = sum(max(0.0, min(e, left_end + 3) - max(s, left_end)) for s, e in speech)
    right_speech = sum(max(0.0, min(e, right_start) - max(s, right_start - 3)) for s, e in speech)

    def cost(cut: int) -> float:
        left, right = cut - a - 1, b - cut
        return max(0.0, left * 0.35 - left_speech) + max(0.0, right * 0.35 - right_speech)

    return min(cuts, key=cost)


def _windows(words: list[str], anchors: list[WordTiming | None], speech: list[tuple[float, float]], total: float):
    known = [i for i, a in enumerate(anchors) if a is not None]
    if not known:
        return []
    # First split into runs of speech separated by long silences.
    runs: list[tuple[int, int]] = []
    first = 0
    for a, b in zip(known, known[1:]):
        if anchors[b].start - anchors[a].end > LONG_GAP:
            cut = _split_gap(words, anchors, a, b, speech)
            runs.append((first, cut))
            first = cut
    runs.append((first, len(words)))

    windows = []
    for lo, hi in runs:
        inside = [i for i in known if lo <= i < hi]
        if not inside:
            continue
        begin = max(anchors[inside[0]].start - 0.6 - 0.45 * (inside[0] - lo), 0.0)
        end = min(anchors[inside[-1]].end + 0.6 + 0.45 * (hi - 1 - inside[-1]), total)
        # Extend to cover neighbouring speech that the local model missed.
        for s, e in speech:
            if inside[0] > lo and e > begin - 2 and s < begin:
                begin = max(s - 0.3, begin - 2)
            if inside[-1] < hi - 1 and s < end + 2 and e > end:
                end = min(e + 0.3, end + 2)
        begin, end = max(begin, 0.0), min(end, total)
        start_i, start_t = lo, begin
        while end - start_t > 28:
            candidates = [i for i in inside if i > start_i and anchors[i].start - start_t <= WINDOW]
            if not candidates:
                candidates = [i for i in inside if i > start_i][:1]
            if not candidates:
                break
            # Cut at the widest pause in the second half of the window.
            later = [i for i in candidates if anchors[i].start - start_t > WINDOW / 2] or candidates
            cut = max(later, key=lambda i: anchors[i].start - (anchors[i - 1].end if anchors[i - 1] else anchors[i].start))
            cut_t = anchors[cut].start
            windows.append((start_i, cut, start_t, min(cut_t + 0.2, start_t + 29.5)))
            start_i, start_t = cut, max(cut_t - 0.2, 0.0)
        windows.append((start_i, hi, start_t, min(end, start_t + 29.5)))
    return windows


def _group(pieces: list[dict], words: list[str], offset: float) -> list[WordTiming]:
    """Fold Whisper sub-word pieces back into the original whitespace-separated words."""
    out: list[WordTiming] = []
    current: list[dict] = []
    for piece in pieces:
        if piece["word"].startswith(" ") and current:
            out.append(_timing(words[len(out)], current, offset))
            current = []
            if len(out) >= len(words):
                return out
        current.append(piece)
    if current and len(out) < len(words):
        out.append(_timing(words[len(out)], current, offset))
    return out


def _timing(word: str, pieces: list[dict], offset: float) -> WordTiming:
    spoken = [p for p in pieces if _key(p["word"])] or pieces
    start = float(spoken[0]["start"]) + offset
    end = float(spoken[-1]["end"]) + offset
    # A word after silence tends to absorb the pause before it.
    limit = 0.35 + 0.12 * len(_key(word))
    if end - start > limit:
        start = end - limit
    confidence = sum(float(p["probability"]) for p in spoken) / len(spoken)
    return WordTiming(word=word, start=round(start, 3), end=round(max(end, start + 0.05), 3), confidence=round(confidence, 3))


def _lone(words: list[WordTiming], i: int) -> bool:
    ends = lambda w: bool(re.search(r"[.!?][\"')]*$", w.word))  # noqa: E731
    return ends(words[i]) and (i == 0 or ends(words[i - 1]))


def realign(transcript: Transcript, audio: Path, model_name: str = "small.en") -> Transcript:
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper import WhisperModel
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    words = [w.word for s in transcript.segments for w in s.words] or transcript.text.split()
    if not words:
        return transcript
    samples = decode_audio(audio)
    total = len(samples) / RATE
    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=min(os.cpu_count() or 4, 6))
    found, _ = model.transcribe(
        samples, language="en", word_timestamps=True, vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
        condition_on_previous_text=False,
    )
    local = [WordTiming(word=w.word.strip(), start=w.start, end=w.end) for s in found for w in (s.words or []) if w.word.strip()]
    speech = [(c["start"] / RATE, c["end"] / RATE) for c in get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=300, speech_pad_ms=100))]
    anchors = _anchors(words, local)
    windows = _windows(words, anchors, speech, total)
    if not windows:
        return transcript

    tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task="transcribe", language="en")
    timed: list[WordTiming] = []
    for first, stop, begin, end in windows:
        chunk_words = words[first:stop]
        features = model.feature_extractor(samples[int(begin * RATE):int(end * RATE)])
        encoded = model.encode(pad_or_trim(features))
        tokens = tokenizer.encode(" " + " ".join(chunk_words))
        result = _group(model.find_alignment(tokenizer, [tokens], encoded, min(features.shape[-1], 3000))[0], chunk_words, begin)
        if len(result) != len(chunk_words):
            step = (end - begin) / len(chunk_words)
            result = [WordTiming(word=w, start=begin + i * step, end=begin + (i + 1) * step) for i, w in enumerate(chunk_words)]
        for k, word in enumerate(result):
            anchor = anchors[first + k]
            if anchor and abs(word.start - anchor.start) > 0.8:
                word.start, word.end = anchor.start, max(anchor.end, anchor.start + 0.1)
        timed.extend(result)

    previous = 0.0
    for i, word in enumerate(timed):
        word.start = max(word.start, previous)
        word.end = max(word.end, word.start + 0.05)
        if word.end - word.start < 0.2:
            room = timed[i + 1].start if i + 1 < len(timed) else total
            word.end = max(word.end, min(word.start + 0.3, room))
        previous = word.start
    # Lone words the aligner could not find are usually misheard background noise.
    kept = [w for i, w in enumerate(timed) if not (anchors[i] is None and w.confidence is not None and w.confidence < 0.05 and _lone(timed, i))]
    timed = kept or timed
    segment = TranscriptSegment(id=1, start=timed[0].start, end=timed[-1].end, text=" ".join(w.word for w in timed), words=timed)
    return Transcript(language=transcript.language, duration=total, source=f"{transcript.source}+align", segments=[segment])
