"""Group transcript lines by voice with a local speaker-embedding model."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import numpy as np

from autofilm.media.ffmpeg_ops import find_binary

REPO = "Wespeaker/wespeaker-voxceleb-resnet34-LM"
MODEL = "voxceleb_resnet34_LM.onnx"
RATE = 16000


def _mel_banks(bins: int = 80, nfft: int = 512) -> np.ndarray:
    def mel(f):
        return 1127.0 * np.log(1.0 + f / 700.0)

    edges = np.linspace(mel(20.0), mel(RATE / 2), bins + 2)
    freqs = mel(np.arange(nfft // 2 + 1) * RATE / nfft)
    banks = np.zeros((bins, nfft // 2 + 1), np.float32)
    for i in range(bins):
        left, mid, right = edges[i : i + 3]
        banks[i] = np.maximum(0, np.minimum((freqs - left) / (mid - left), (right - freqs) / (right - mid)))
    return banks


_BANKS = _mel_banks()
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85


def _fbank(wave: np.ndarray) -> np.ndarray:
    """Kaldi-style 80-bin log mel features, mean-normalised over time."""
    count = 1 + (len(wave) - 400) // 160
    frames = wave[np.arange(400)[None, :] + 160 * np.arange(count)[:, None]].astype(np.float64)
    frames -= frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    power = np.abs(np.fft.rfft(frames * _WINDOW, 512)) ** 2
    feats = np.log(np.maximum(power @ _BANKS.T, 1.2e-7))
    return (feats - feats.mean(axis=0)).astype(np.float32)


def _load_audio(source: Path) -> np.ndarray:
    raw = subprocess.run(
        [find_binary("ffmpeg"), "-v", "error", "-i", str(source), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32)


def _session():
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    logging.getLogger("huggingface_hub").setLevel(logging.ERROR)
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download

    try:
        path = hf_hub_download(REPO, MODEL, local_files_only=True)
    except Exception:  # noqa: BLE001 - first run downloads the model
        path = hf_hub_download(REPO, MODEL)
    return ort.InferenceSession(path, providers=["CPUExecutionProvider"])


def embeddings(source: Path, spans: list[tuple[float, float]]) -> np.ndarray:
    audio = _load_audio(source)
    session = _session()
    out = []
    for start, end in spans:
        if end - start < 0.8:
            middle = (start + end) / 2
            start, end = middle - 0.4, middle + 0.4
        clip = audio[max(int(start * RATE), 0) : int(end * RATE)]
        if len(clip) < 4000:
            clip = np.pad(clip, (0, 4000 - len(clip)))
        vector = session.run(None, {"feats": _fbank(clip)[None]})[0][0]
        out.append(vector / (np.linalg.norm(vector) + 1e-9))
    return np.array(out)


def cluster(vectors: np.ndarray, threshold: float = 0.35) -> list[int]:
    """Average-linkage clustering on cosine similarity; returns a group number per vector."""
    groups = [[i] for i in range(len(vectors))]
    sim = vectors @ vectors.T
    while len(groups) > 1:
        best, pair = -1.0, None
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                score = float(sim[np.ix_(groups[a], groups[b])].mean())
                if score > best:
                    best, pair = score, (a, b)
        if pair is None or best < threshold:
            break
        a, b = pair
        groups[a] += groups.pop(b)
    groups.sort(key=min)
    labels = [0] * len(vectors)
    for number, group in enumerate(groups, start=1):
        for i in group:
            labels[i] = number
    return labels


def voice_groups(source: Path, spans: list[tuple[float, float]]) -> tuple[list[int], list[float], list[int]]:
    """Return (group, confidence, hint) per span.

    Group 0 means unclear. For those, hint is the likeliest group, -1 when the
    voice resembles none of the groups, or 0 when there is no useful guess.
    """
    empty = ([0] * len(spans), [0.0] * len(spans), [0] * len(spans))
    if len(spans) < 4:
        return empty
    vectors = embeddings(source, spans)
    lengths = np.array([end - start for start, end in spans])
    core = [i for i in np.argsort(-lengths)[:120] if lengths[i] >= 1.0]
    if len(core) < 4:
        return empty
    labels = np.array(cluster(vectors[core], 0.3))
    core_arr = np.array(core)
    centroids = []
    for label in sorted(set(labels.tolist()), key=lambda k: -lengths[core_arr[labels == k]].sum()):
        members = core_arr[labels == label]
        if len(members) >= 2 and lengths[members].sum() >= 4.0:
            centre = vectors[members].mean(axis=0)
            centroids.append(centre / np.linalg.norm(centre))
    if not centroids:
        return empty

    scores = vectors @ np.array(centroids).T
    groups, confidence, hints = [], [], []
    for row, length in zip(scores, lengths):
        order = np.argsort(-row)
        best = float(row[order[0]])
        margin = best - (float(row[order[1]]) if len(row) > 1 else 0.0)
        group = int(order[0]) + 1
        floor = 0.45 if length < 0.8 else 0.25
        clear = best >= floor and margin >= 0.1
        groups.append(group if clear else 0)
        confidence.append(best if clear else 0.0)
        if clear:
            hints.append(0)
        elif best >= 0.25 and margin >= 0.1:
            hints.append(group)
        elif best < 0.15 and length >= 0.45:
            hints.append(-1)
        else:
            hints.append(0)
    return groups, confidence, hints
