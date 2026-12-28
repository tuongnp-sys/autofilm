from __future__ import annotations

import json

SYSTEM = (
    "You are an experienced English teacher for Vietnamese learners. "
    "You design short listening and shadowing lessons from real spoken English. "
    "Translate into natural, conversational Vietnamese. Always answer with one JSON object."
)


def curation_prompt(candidates: list[dict], count: int, vocab_min: int, vocab_max: int) -> str:
    schema = {
        "clips": [
            {
                "candidate_id": 0,
                "level": "A1 | A2 | B1 | B2 | C1",
                "title": "short Vietnamese title for the lesson",
                "description": "one or two Vietnamese sentences describing what learners practise",
                "hashtags": ["#hoctienganh"],
                "translations": [{"id": 1, "vi": "Vietnamese translation of that line"}],
                "vocab": [
                    {
                        "term": "exact phrase as spoken in the clip",
                        "ipa": "/.../",
                        "meaning_vi": "Vietnamese meaning in this context",
                        "example": "a new simple English example sentence",
                        "kind": "word | phrasal_verb | idiom | collocation",
                    }
                ],
            }
        ]
    }
    return (
        f"Choose the {count} best candidate clip(s) for listening and shadowing practice. "
        "Prefer everyday real-life situations that a newcomer could follow by watching and listening, "
        "such as ordering food, asking for directions, shopping or small talk. "
        "Choose clips that are self-contained, clearly spoken and rich in practical expressions. "
        "Do not choose overlapping candidates.\n"
        "For each chosen clip:\n"
        "- Translate every line, keeping the same line id.\n"
        f"- Pick {vocab_min}-{vocab_max} useful vocabulary items or expressions that appear in the clip. "
        "Use the exact wording from the transcript for `term`.\n"
        "- Give IPA in slashes.\n"
        "- Provide 3-6 hashtags.\n\n"
        f"Return JSON shaped like:\n{json.dumps(schema, ensure_ascii=False)}\n\n"
        f"Candidates:\n{json.dumps(candidates, ensure_ascii=False)}"
    )
