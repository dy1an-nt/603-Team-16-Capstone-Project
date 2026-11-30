"""Grounding check (FR-18, NFR-6): flag rewrites that add facts not in the original resume."""

import re

from app.schemas import Suggestion, SuggestionDraft

# A number with an optional %, "x" or K/M/B magnitude, so "$1.5B" is not
# covered by "$1.5M".
NUMBER = re.compile(r"\d+(?:[.,]\d+)*(?:%|[xXkKmMbB](?![^\W\d_]))?")
NUMBER_SUFFIXES = "%XKMB"
# Spelled-out counts, compared by value so "three" matches "3" and
# "twenty-five" matches "25". A lone "one" is left out because "one of" rarely
# states a count.
ONES = "one two three four five six seven eight nine".split()
TEENS = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
NUMBER_WORDS = (
    {word: value for value, word in enumerate(ONES, 1)}
    | {word: value for value, word in enumerate(TEENS, 10)}
    | {word: value * 10 for value, word in enumerate(TENS, 2)}
    | {"dozen": 12}
)
NUMBER_WORD = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(TENS)})[- ](?P<ones>{'|'.join(ONES)})"
    # Not "Three" in the library name "Three.js".
    rf"|(?P<word>{'|'.join(w for w in NUMBER_WORDS if w != 'one')}))\b(?!\.\w)",
    re.IGNORECASE,
)
# A word that may be a name: Unicode letters ("Nestl\u00e9"), a leading period
# (".NET") and a trailing + or # ("C++", "C#"). It may not start inside another
# word, so "js" in "Node.js" is not a word of its own.
WORD_TOKEN = re.compile(r"(?<![\w+#])(?<!\w\.)(?:(?<!\.)\.)?[^\W\d_](?:[\w+#.]*[\w+#])?")
# Skills that are also everyday verbs. Lowercase "react to", "excel at" and
# "go live" are the verb, so these count as the skill only with a capital.
VERB_SKILLS = frozenset("""
    access bash chef excel express go jest make nest react rust sketch slack
    spark spring storm swift vault zoom
""".split())
BULLET = "-*\u2022 \t"
SENTENCE_END = ".!?:;\n"
# A capitalized word counts as already in the resume when adding or dropping one
# of these endings gives a resume word with the same case ("APIs" <-> "API",
# "RESTful" -> "REST", "Dockerized" -> "Docker"). Matching case keeps "Teams"
# from hiding behind "team". Bare "ise" is left out because many names end in
# it, and "ed", "er" and "ing" because "reacted" is not React.
WORD_ENDINGS = tuple("s es ful ize izes ized izing ization ised ising isation".split())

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


def _numbers(text: str) -> list[tuple[str, str]]:
    """Each number in `text` as (text as written, value to compare)."""
    # Upper-case the value so a "1.5m" rewrite of "1.5M" is not new.
    found = [(n, n.upper()) for n in NUMBER.findall(text)]
    for m in NUMBER_WORD.finditer(text):
        if m["tens"]:
            value = NUMBER_WORDS[m["tens"].lower()] + NUMBER_WORDS[m["ones"].lower()]
        else:
            value = NUMBER_WORDS[m["word"].lower()]
        found.append((m.group(0), str(value)))
    return found


def _new_numbers(revised: str, original_resume: str) -> list[str]:
    # Compare whole numbers, so "3" is not found inside "2023". A resume "40%"
    # or "1.5M" also covers a plain "40" or "1.5" in the rewrite.
    known = {value for _, value in _numbers(original_resume)}
    known |= {n.rstrip(NUMBER_SUFFIXES) for n in known}
    return sorted({shown for shown, value in _numbers(revised) if value not in known})


def _skill_pattern(skill: str) -> re.Pattern[str]:
    # Whole words only, so "go" is not found in "good" or "sql" in "postgresql".
    # Case is ignored, and a WORD_ENDINGS form also counts ("microservices",
    # "dockerized"). Short skills get no ending, so "C" does not match "CS",
    # and "es" follows only s, x, z, ch or sh, so "Go" does not match "goes".
    # A VERB_SKILLS skill must start with a capital ("reacts" is not React).
    endings = ""
    if len(skill) >= 3:
        plural_es = re.search(r"(?:[sxz]|ch|sh)$", skill, re.IGNORECASE)
        endings = "(?:" + "|".join(e for e in WORD_ENDINGS if e != "es" or plural_es) + ")?"
    body = f"(?i:{re.escape(skill)}{endings})"
    if skill.lower() in VERB_SKILLS:
        body = f"{re.escape(skill[0].upper())}(?i:{re.escape(skill[1:])}{endings})"
    return re.compile(rf"(?<![\w+#.]){body}(?![\w+#])")


def _in_resume(
    noun: str,
    resume_words: set[str],
    lower_resume_words: set[str],
    starts_sentence: bool,
) -> bool:
    word = noun.lstrip(".")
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

    # The job's required and preferred skills can overlap, so count each once.
    unique_skills: dict[str, str] = {}
    for skill in skills:
        if skill.strip():
            unique_skills.setdefault(skill.strip().lower(), skill.strip())

    # Where flagged skills sit in the rewrite, so their words ("Google" in
    # "Google Cloud") are not reported again as new names.
    skill_spans: list[tuple[int, int]] = []
    for skill in unique_skills.values():
        pattern = _skill_pattern(skill)
        found = [m.span() for m in pattern.finditer(suggestion.revised)]
        if found and not pattern.search(original_resume):
            reasons.append(f"new skill: {skill}")
            skill_spans.extend(found)

    resume_words = {w.lstrip(".") for w in WORD_TOKEN.findall(original_resume)}
    lower_resume_words = {w.lower() for w in resume_words}
    new_names: set[str] = set()
    for match in WORD_TOKEN.finditer(suggestion.revised):
        noun = match.group(0)
        # A name has a capital letter somewhere ("iOS", "eBay") and at least two
        # letters, so "I" and "A" are not names.
        if len(noun.lstrip(".")) < 2 or not any(c.isupper() for c in noun):
            continue
        starts = _starts_sentence(suggestion.revised, match.start())
        if _in_resume(noun, resume_words, lower_resume_words, starts):
            continue
        # A sentence's first word is capitalized by grammar, not because it is a name.
        if starts and noun.lower() in COMMON_FIRST_WORDS:
            continue
        if not any(start <= match.start() < end for start, end in skill_spans):
            new_names.add(noun)
    reasons.extend(f"new name: {noun}" for noun in sorted(new_names))

    return Suggestion(
        **suggestion.model_dump(include=set(SuggestionDraft.model_fields)),
        flagged=bool(reasons),
        flag_reasons=reasons,
    )
