"""Grounding check (FR-18, NFR-6): flag rewrites that add facts not in the original resume."""

import re

from app.schemas import Suggestion, SuggestionDraft
from app.services import match_scorer

# "two-factor" and "3-tier" describe a kind of thing, not a count.
NOT_A_COUNT = r"(?!-(?i:factor|way|tier|fold|dimensional|sided)\b)"
# A number with an optional %, "x" or K/M/B magnitude, so "$1.5B" is not
# covered by "$1.5M".
NUMBER = re.compile(r"\d+(?:[.,]\d+)*(?:%|[xXkKmMbB](?![^\W\d_]))?" + NOT_A_COUNT)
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
    rf"|(?P<word>{'|'.join(w for w in NUMBER_WORDS if w != 'one')}))\b(?!\.\w)" + NOT_A_COUNT,
    re.IGNORECASE,
)
# A word that may be a name: Unicode letters ("Nestl\u00e9"), a leading period
# (".NET") and a trailing + or # ("C++", "C#"). It may not start inside another
# word, so "js" in "Node.js" is not a word of its own.
WORD_TOKEN = re.compile(r"(?<![\w+#])(?<!\w\.)(?:(?<!\.)\.)?[^\W\d_](?:[\w+#.]*[\w+#])?")
# Skills that are also everyday words. Lowercase "react to", "excel at", "go
# live" and "worked in teams" are the plain word, so these count as the skill
# only with a capital.
COMMON_WORD_SKILLS = frozenset("""
    access ant bash beam chef compose dash elastic ember excel express flask
    flutter go grunt gulp helm hive jest linear make meteor mocha nest next
    notion office oracle outlook packer project puppet react rust salt shell
    sketch slack spark spring storm swift teams vault word zoom
""".split())
# Of those, the ones that are code. Lowercase after "in", "with", "using" or
# "via" is the skill ("services in go"). Words used that way in plain English
# ("in teams", "in jest", "with express approval", "with swift action") are
# left out.
CODE_SKILLS = frozenset("bash ember flask flutter go mocha puppet react rust".split())
SKILL_CONTEXT = r"(?:(?<=\bin )|(?<=\bwith )|(?<=\busing )|(?<=\bvia ))"
# Units have a capital letter but are not names. Case matters: "dB" is a unit,
# "DB" is a database.
UNITS = frozenset("""
    kB KB MB GB TB PB Kbps Mbps Gbps Hz kHz MHz GHz dB kWh MWh mAh mL mg kg km cm
    mm pH RPM FPS QPS RPS TPS
""".split())
# One-letter language names. Not next to "&" or "/", so "R&D" and "A/B" pass.
ONE_LETTER_NAMES = frozenset("CR")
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
    began brought chose drew fed found gave grew held kept made met ran rebuilt
    rewrote sold spent stood taught took undertook upheld won
    accelerated administered advised authored captured championed coached coded
    compiled configured consolidated containerized converted customized defined
    documented drafted earned eliminated enhanced ensured exceeded executed
    extracted forecasted gathered hired identified initiated installed
    investigated leveraged logged lowered mapped measured merged modeled
    modernized negotiated operated orchestrated overhauled pioneered ported
    prepared prioritized processed programmed provisioned published raised
    recruited redesigned remediated replaced restored restructured revamped
    saved scripted secured standardized structured tailored tracked translated
    triaged unified updated upgraded validated verified visualized
""".split())
# Words that name the same thing. A rewrite that says one where the resume
# says another adds nothing new ("REST APIs" for "REST endpoints", "unit
# testing" for "unit tests"). Abbreviations come from the match score's synonym
# map, so "Postgres" is not new to a resume that says "PostgreSQL".
SAME_TERMS = (
    frozenset({"api", "endpoint"}),
    frozenset({"test", "testing"}),
    *(frozenset(pair) for pair in match_scorer.SYNONYMS.items()),
)
# Skill claims a rewrite can make in lowercase, which the name check cannot
# see ("building data pipelines"). Each is checked like a job skill. Base forms
# only: WORD_ENDINGS covers "pipelines" and "containerized".
CLAIM_TERMS = (
    "a/b test", "agile", "artificial intelligence", "big data", "ci/cd", "cloud",
    "computer vision", "container", "continuous delivery", "continuous deployment",
    "continuous integration", "data analysis", "data engineering", "data lake",
    "data model", "data modeling", "data pipeline", "data visualization",
    "data warehouse", "deep learning", "devops", "distributed system",
    "end-to-end test", "etl", "event-driven", "infrastructure as code",
    "integration test", "kanban", "load balancing", "machine learning",
    "message queue", "microservice", "natural language processing",
    "penetration test", "real-time", "scrum", "serverless", "test-driven development",
    "unit test", "web scraping",
)


def _numbers(text: str) -> list[tuple[int, str, str]]:
    """Each number in `text` as (position, text as written, value to compare)."""
    # Upper-case the value so a "1.5m" rewrite of "1.5M" is not new.
    found = [(m.start(), m.group(0), m.group(0).upper()) for m in NUMBER.finditer(text)]
    for m in NUMBER_WORD.finditer(text):
        if m["tens"]:
            value = NUMBER_WORDS[m["tens"].lower()] + NUMBER_WORDS[m["ones"].lower()]
        else:
            value = NUMBER_WORDS[m["word"].lower()]
        found.append((m.start(), m.group(0), str(value)))
    return found


def _new_numbers(
    revised: str, original_resume: str, name_spans: list[tuple[int, int]]
) -> list[str]:
    # Compare whole numbers, so "3" is not found inside "2023". A resume "40%"
    # or "1.5M" also covers a plain "40" or "1.5" in the rewrite. A digit inside
    # a name ("S3") is left to the name check, so it is not reported twice.
    known = {value for _, _, value in _numbers(original_resume)}
    known |= {n.rstrip(NUMBER_SUFFIXES) for n in known}
    return sorted({
        shown
        for start, shown, value in _numbers(revised)
        if value not in known and not any(a <= start < b for a, b in name_spans)
    })


def _skill_pattern(skill: str) -> re.Pattern[str]:
    # Whole words only, so "go" is not found in "good" or "sql" in "postgresql".
    # Case is ignored, and a WORD_ENDINGS form also counts ("microservices",
    # "dockerized"). Short skills get no ending, so "C" does not match "CS",
    # and "es" follows only s, x, z, ch or sh, so "Go" does not match "goes".
    # A COMMON_WORD_SKILLS skill must start with a capital ("reacts" is not
    # React), or for CODE_SKILLS follow SKILL_CONTEXT ("services in go").
    endings = ""
    if len(skill) >= 3:
        plural_es = re.search(r"(?:[sxz]|ch|sh)$", skill, re.IGNORECASE)
        endings = "(?:" + "|".join(e for e in WORD_ENDINGS if e != "es" or plural_es) + ")?"
    any_case = f"(?i:{re.escape(skill)}{endings})"
    body = any_case
    if skill.lower() in COMMON_WORD_SKILLS:
        body = f"{re.escape(skill[0].upper())}(?i:{re.escape(skill[1:])}{endings})"
        if skill.lower() in CODE_SKILLS:
            body = f"(?:{body}|{SKILL_CONTEXT}{any_case})"
    return re.compile(rf"(?<![\w+#.]){body}(?![\w+#])")


def _variants(term: str) -> set[str]:
    """`term` with one SAME_TERMS word swapped for each of its equivalents, and
    with hyphens and spaces swapped ("real time" for "real-time")."""
    lower = term.lower()
    found = {lower.replace("-", " "), lower.replace(" ", "-")} - {lower}
    for group in SAME_TERMS:
        for word in group:
            # An "s" may follow, so "apis" gives "endpoints".
            pattern = re.compile(rf"(?<![\w+#.]){re.escape(word)}(?=s?(?![\w+#]))")
            if pattern.search(lower):
                found |= {pattern.sub(other, lower) for other in group - {word}}
    return found


def _variant_in_resume(term: str, original_resume: str) -> bool:
    return any(_skill_pattern(v).search(original_resume) for v in _variants(term))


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


def _may_be_name(text: str, start: int, end: int) -> bool:
    word = text[start:end].lstrip(".")
    if len(word) == 1:
        around = text[start - 1 : start] + text[end : end + 1]
        return word in ONE_LETTER_NAMES and not set(around) & set("&/")
    # A name has a capital letter somewhere ("iOS", "eBay").
    return any(c.isupper() for c in word) and word not in UNITS


def flag(suggestion: SuggestionDraft, original_resume: str, skills: list[str]) -> Suggestion:
    reasons: list[str] = []
    revised = suggestion.revised
    candidates = [
        m for m in WORD_TOKEN.finditer(revised) if _may_be_name(revised, m.start(), m.end())
    ]

    for n in _new_numbers(revised, original_resume, [m.span() for m in candidates]):
        reasons.append(f"Adds a number not in your resume: {n}.")

    # The job's skills come first, then lowercase claims, then the terms the
    # LLM says it added. Lists can overlap, so each term is counted once.
    # A CLAIM_TERMS entry is a base form, so it is reported as the rewrite
    # wrote it ("data pipelines").
    unique_skills: dict[str, tuple[str, bool]] = {}
    for skill, as_written in [
        *((s, False) for s in skills),
        *((s, True) for s in CLAIM_TERMS),
        *((s, False) for s in suggestion.keywords_added),
    ]:
        if skill.strip():
            unique_skills.setdefault(skill.strip().lower(), (skill.strip(), as_written))

    # Where flagged skills sit in the rewrite, so their words ("Google" in
    # "Google Cloud") are not reported again as new names, and a CLAIM_TERMS
    # entry inside one already flagged ("data pipeline" in "Data Pipelines")
    # is not reported twice.
    skill_spans: list[tuple[int, int]] = []
    for skill, as_written in unique_skills.values():
        pattern = _skill_pattern(skill)
        # A variant in the rewrite is the same claim ("unit testing" for "unit test").
        found = sorted(
            m.span()
            for p in [pattern, *map(_skill_pattern, _variants(skill))]
            for m in p.finditer(revised)
        )
        overlaps = as_written and any(
            a <= start < b for start, _ in found for a, b in skill_spans
        )
        if (
            found
            and not overlaps
            and not pattern.search(original_resume)
            and not _variant_in_resume(skill, original_resume)
        ):
            shown = revised[slice(*found[0])] if as_written else skill
            reasons.append(f"Adds a skill not in your resume: {shown}.")
            skill_spans.extend(found)

    resume_words = {w.lstrip(".") for w in WORD_TOKEN.findall(original_resume)}
    lower_resume_words = {w.lower() for w in resume_words}
    new_names: set[str] = set()
    for match in candidates:
        noun = match.group(0)
        starts = _starts_sentence(revised, match.start())
        if _in_resume(noun, resume_words, lower_resume_words, starts):
            continue
        # A sentence's first word is capitalized by grammar, not because it is a name.
        if starts and noun.lower() in COMMON_FIRST_WORDS:
            continue
        if _variant_in_resume(noun, original_resume):
            continue
        if not any(start <= match.start() < end for start, end in skill_spans):
            new_names.add(noun)
    reasons.extend(f"Adds a name not in your resume: {noun}." for noun in sorted(new_names))

    return Suggestion(
        **suggestion.model_dump(include=set(SuggestionDraft.model_fields)),
        flagged=bool(reasons),
        flag_reasons=reasons,
    )
