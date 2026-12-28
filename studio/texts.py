from __future__ import annotations

from typing import Any


def _vtt_time(seconds: float) -> str:
    total_ms = max(int(round(seconds * 1000)), 0)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def vtt(lines: list[dict[str, Any]], *, bilingual: bool) -> str:
    cues = ["WEBVTT", ""]
    for line in lines:
        text = line["en"] + (f"\n{line['vi']}" if bilingual and line.get("vi") else "")
        cues += [f"{_vtt_time(line['start'])} --> {_vtt_time(line['end'])}", text.replace("-->", "->"), ""]
    return "\n".join(cues)


def script(lesson: dict[str, Any]) -> str:
    parts = [lesson.get("title", ""), f"Trình độ: {lesson.get('level', '')}", ""]
    for line in lesson.get("lines", []):
        parts.append(f"[{_vtt_time(line['start'])[3:8]}] {line['en']}")
        if line.get("vi"):
            parts.append(f"        {line['vi']}")
        parts.append("")
    if lesson.get("vocab"):
        parts.append("Từ vựng:")
        for item in lesson["vocab"]:
            ipa = f" {item['ipa']}" if item.get("ipa") else ""
            parts.append(f"- {item['term']}{ipa}: {item['meaning_vi']}")
        parts.append("")
    source = lesson.get("source_url") or lesson.get("source_title")
    if source:
        parts.append(f"Nguồn: {source}")
    return "\n".join(parts) + "\n"


def render(lesson: dict[str, Any], name: str) -> str | None:
    if name == "script.txt":
        return script(lesson)
    if name in {"en.vtt", "bilingual.vtt"}:
        return vtt(lesson.get("lines", []), bilingual=name == "bilingual.vtt")
    return None
