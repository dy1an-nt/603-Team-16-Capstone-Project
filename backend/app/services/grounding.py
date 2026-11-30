"""Grounding check (FR-18, NFR-6): flag rewrites that add facts not in the original resume."""

import re

from app.schemas import Suggestion, SuggestionDraft

NUMBER = re.compile(r"\d+(?:[.,]\d+)?%?")
PROPER_NOUN = re.compile(r"\b[A-Z][a-zA-Z0-9+#.]+\b")
BULLET = "-*\u2022 \t"
WORD = re.compile(r"[a-z0-9+#.]+")
CASED_WORD = re.compile(r"[A-Za-z0-9+#.]+")
SENTENCE_END = ".!?:;\n"
# A capitalized word counts as already in the resume when adding or dropping one
# of these endings gives a resume word with the same case ("APIs" <-> "API",
# "RESTful" -> "REST"). Matching case keeps "Teams" from hiding behind "team".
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


def _new_numbers(revised: str, original_resume: str) -> list[str]:
    # Compare whole numbers, so "3" is not found inside "2023". A resume "40%"
    # also covers a plain "40" in the rewrite.
    known = set(NUMBER.findall(original_resume))
    known |= {n.rstrip("%") for n in known}
    return sorted({n for n in NUMBER.findall(revised) if n not in known})


def _has_skill(skill: str, lower_text: str) -> bool:
    # Whole words only, so "go" is not found in "good" or "sql" in "postgresql".
    pattern = r"(?<![\w+#.])" + re.escape(skill.lower()) + r"(?![\w+#])"
    return re.search(pattern, lower_text) is not None


def _in_resume(
    noun: str,
    resume_words: set[str],
    lower_resume_words: set[str],
    starts_sentence: bool,
) -> bool:
    word = noun.rstrip(".")
    forms = {word} | {
        word[: -len(end)] for end in WORD_ENDINGS if word.endswith(end) and len(word) > len(end) + 1
    }
    if (forms | {word + end for end in WORD_ENDINGS}) & resume_words:
        return True
    # Only a sentence's first word may differ in case from the resume, since
    # grammar capitalized it. Elsewhere "React" must not match "react to".
    return starts_sentence and bool({f.lower() for f in forms} & lower_resume_words)


def _starts_sentence(text: str, position: int) -> bool:
    before = text[:position].rstrip(BULLET)
    return not before or before[-1] in SENTENCE_END


def flag(suggestion: SuggestionDraft, original_resume: str, skills: list[str]) -> Suggestion:
    reasons: list[str] = []

    for n in _new_numbers(suggestion.revised, original_resume):
        reasons.append(f"new number: {n}")

    lower_resume = original_resume.lower()
    lower_revised = suggestion.revised.lower()
    new_skills: set[str] = set()
    for skill in skills:
        if _has_skill(skill, lower_revised) and not _has_skill(skill, lower_resume):
            reasons.append(f"new skill: {skill}")
            new_skills.add(skill.lower())

    # Strip both ends so ".NET" in the resume covers the "NET" that PROPER_NOUN finds.
    resume_words = {w.strip(".") for w in CASED_WORD.findall(original_resume)}
    lower_resume_words = {w.strip(".") for w in WORD.findall(lower_resume)}
    new_names: set[str] = set()
    for match in PROPER_NOUN.finditer(suggestion.revised):
        noun = match.group(0)
        starts = _starts_sentence(suggestion.revised, match.start())
        if _in_resume(noun, resume_words, lower_resume_words, starts):
            continue
        # A sentence's first word is capitalized by grammar, not because it is a name.
        if starts and noun.lower() in COMMON_FIRST_WORDS:
            continue
        if noun.lower() not in new_skills:
            new_names.add(noun)
    reasons.extend(f"new name: {noun}" for noun in sorted(new_names))

    return Suggestion(
        **suggestion.model_dump(include=set(SuggestionDraft.model_fields)),
        flagged=bool(reasons),
        flag_reasons=reasons,
    )
