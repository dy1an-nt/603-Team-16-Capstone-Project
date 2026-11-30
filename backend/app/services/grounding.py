"""Grounding check (FR-18, NFR-6): flag rewrites that add facts not in the original resume."""

import re

from app.schemas import Suggestion, SuggestionDraft

NUMBER = re.compile(r"\d+(?:[.,]\d+)?%?")
PROPER_NOUN = re.compile(r"\b[A-Z][a-zA-Z0-9+#.]+\b")
BULLET = "-*\u2022 \t"
WORD = re.compile(r"[a-z0-9+#.]+")
CASED_WORD = re.compile(r"[A-Za-z0-9+#.]+")
SENTENCE_END = ".!?:;\n"
# A capitalized word counts as already in the resume when dropping one of these
# endings gives a resume word with the same case ("APIs" -> "API", "RESTful" ->
# "REST"). Matching case keeps "Teams" from hiding behind "team".
WORD_ENDINGS = ("s", "es", "ful")

# Words a bullet or summary sentence often starts with. A capitalized word that
# starts a sentence is skipped only if it is one of these or already appears in
# the resume, so a new name that opens a sentence is still flagged.
COMMON_FIRST_WORDS = frozenset("""
    a an the this these our my i we
    aspiring backend dedicated detail entry experienced frontend full junior
    motivated passionate recent results senior skilled software versatile
    achieved added analyzed architected assisted automated boosted built
    collaborated conducted contributed coordinated created cut debugged
    delivered deployed designed developed directed drove enabled engineered
    established evaluated expanded facilitated fixed generated guided handled
    helped implemented improved increased integrated introduced launched led
    maintained managed mentored migrated monitored optimized organized
    oversaw owned partnered performed planned presented produced prototyped
    reduced refactored researched resolved reviewed scaled shipped simplified
    spearheaded streamlined supported tested trained transformed tuned wrote
""".split())


def _new_items(pattern: re.Pattern[str], revised: str, original_resume: str) -> list[str]:
    return sorted({m for m in pattern.findall(revised) if m not in original_resume})


def _in_resume(
    noun: str,
    original_resume: str,
    resume_words: set[str],
    lower_resume_words: set[str],
    starts_sentence: bool,
) -> bool:
    if noun in original_resume:
        return True
    word = noun.rstrip(".")
    forms = {word} | {
        word[: -len(end)] for end in WORD_ENDINGS if word.endswith(end) and len(word) > len(end) + 1
    }
    if forms & resume_words:
        return True
    # Only a sentence's first word may differ in case from the resume, since
    # grammar capitalized it. Elsewhere "React" must not match "react to".
    return starts_sentence and bool({f.lower() for f in forms} & lower_resume_words)


def _starts_sentence(text: str, position: int) -> bool:
    before = text[:position].rstrip(BULLET)
    return not before or before[-1] in SENTENCE_END


def flag(suggestion: SuggestionDraft, original_resume: str, skills: list[str]) -> Suggestion:
    reasons: list[str] = []

    for n in _new_items(NUMBER, suggestion.revised, original_resume):
        reasons.append(f"new number: {n}")

    lower_resume = original_resume.lower()
    for skill in skills:
        s = skill.lower()
        if s in suggestion.revised.lower() and s not in lower_resume:
            reasons.append(f"new skill: {skill}")

    resume_words = {w.rstrip(".") for w in CASED_WORD.findall(original_resume)}
    lower_resume_words = {w.rstrip(".") for w in WORD.findall(lower_resume)}
    new_names: set[str] = set()
    for match in PROPER_NOUN.finditer(suggestion.revised):
        noun = match.group(0)
        starts = _starts_sentence(suggestion.revised, match.start())
        if _in_resume(noun, original_resume, resume_words, lower_resume_words, starts):
            continue
        # A sentence's first word is capitalized by grammar, not because it is a name.
        if starts and noun.lower() in COMMON_FIRST_WORDS:
            continue
        if f"new skill: {noun}" not in reasons:
            new_names.add(noun)
    reasons.extend(f"new name: {noun}" for noun in sorted(new_names))

    return Suggestion(
        **suggestion.model_dump(include=set(SuggestionDraft.model_fields)),
        flagged=bool(reasons),
        flag_reasons=reasons,
    )
