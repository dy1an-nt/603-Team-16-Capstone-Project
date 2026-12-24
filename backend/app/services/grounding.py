"""Grounding check (FR-18, NFR-6): flag rewrites that add facts not in the original resume."""

import re
from decimal import Decimal

from app.schemas import Suggestion, SuggestionDraft
from app.services import match_scorer

# LLMs often write these look-alikes. Each maps to one plain character, so
# positions in the cleaned text still match the text as written.
LOOKALIKES = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " ",
})
# "two-factor" and "3-tier" describe a kind of thing, not a count.
NOT_A_COUNT = r"(?!-(?i:factor|way|tier|fold|dimensional|sided)\b)"
SCALES = {
    "k": 10**3, "m": 10**6, "b": 10**9,
    "hundred": 100, "thousand": 10**3, "million": 10**6, "billion": 10**9,
}
SCALE_WORD = r"[\s-](?P<scale_word>hundred|thousand|million|billion)\b"
PERCENT_WORD = r"[\s-](?:percent|per cent)\b"
# A number with an optional ordinal ending, percent, "x" or magnitude, so
# "$1.5B" is not covered by "$1.5M".
NUMBER = re.compile(
    r"(?P<digits>\d+(?:[.,]\d+)*)(?![.,]?\d)"
    r"(?:(?P<ordinal>st|nd|rd|th)(?![^\W\d_])"
    rf"|(?P<percent>\s?%|{PERCENT_WORD})"
    r"|(?P<times>x)(?![^\W\d_])"
    rf"|(?P<scale>[kmb])(?![^\W\d_])|{SCALE_WORD})?" + NOT_A_COUNT,
    re.IGNORECASE,
)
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
    rf"\b(?:(?:(?P<tens>{'|'.join(TENS)})[- ](?P<ones>{'|'.join(ONES)})"
    rf"|(?P<word>{'|'.join(w for w in NUMBER_WORDS if w != 'one')}))"
    rf"(?:(?P<percent>{PERCENT_WORD})|{SCALE_WORD})?"
    # "a thousand" and "one thousand" are both read from the scale word alone.
    r"|(?P<scale>hundred|thousand|million|billion)"
    # A vague count has no value, so it matches only the same word.
    r"|(?P<vague>(?:dozen|hundred|thousand|million|billion)s))\b"
    # Not "Three" in the library name "Three.js".
    r"(?!\.\w)" + NOT_A_COUNT,
    re.IGNORECASE,
)
# Words that state a metric, by the value they claim. "Doubled as team lead"
# does not.
MULTIPLIERS = {"doubl": "2X", "tripl": "3X", "quadrupl": "4X", "halv": "50%", "half": "50%"}
MULTIPLIER = re.compile(
    r"\b(?:(?P<verb>doubl|tripl|quadrupl|halv)(?:ed|ing)\b(?! as\b)|(?:by|in) (?P<half>half)\b)",
    re.IGNORECASE,
)
# A resume "first" covers "1st" in a rewrite. Not "third-party" or "per second".
ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth".split()
ORDINAL_WORD = re.compile(
    rf"\b(?!(?<=\bper )second|(?<=\ba )second|(?<=\bevery )second)(?:{'|'.join(ORDINALS)})\b(?!-)",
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
# At the start of a sentence every word has a capital, so these phrases are what
# tells "React to alerts" from the skill in "React to Vue migration". Only the
# COMMON_WORD_SKILLS that are also verbs, so "Flask to serve" is still Flask.
VERB_PHRASE = re.compile(
    r"(?i:go live)\b|(?i:excel at|(?:go|react) to"
    r"|(?:access|compose|express|make|project|sketch) (?:the|a|an)) [a-z]"
)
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
    adapted adopted aligned allocated applied arranged assembled assessed
    audited balanced benchmarked bridged calculated clarified cleaned
    collected combined communicated completed composed connected consulted
    corrected crafted curated decreased demonstrated diagnosed distributed
    edited educated embedded encouraged expedited explained explored
    fostered hosted illustrated influenced informed inspected interviewed
    learned listed marketed moderated
    participated patched piloted profiled promoted proposed provided queried
    ranked reached received recommended reconciled recorded
    reorganized reported represented responded routed scheduled served
    shaped solved sourced strengthened studied submitted succeeded
    summarized surveyed transitioned troubleshot used utilized worked
    analyze assist automate build collaborate conduct contribute coordinate
    create debug deliver deploy design develop diagnose direct document drive
    enable engineer enhance ensure evaluate fix guide handle help implement
    improve increase integrate introduce launch lead maintain manage mentor
    migrate monitor optimize organize oversee own partner perform plan
    prepare present produce provide reduce refactor research resolve review
    run scale serve ship streamline support teach test track train translate
    update use validate verify work write
""".split())
# A job title may gain capitals in a rewrite ("Software Engineer"). Only words
# that are never a product name, and only two that sit together in the resume, so
# "reported to the director" does not cover "Served as Director".
TITLE_WORDS = frozenset("""
    administrator analyst architect assistant associate backend consultant
    coordinator data designer developer director engineer engineering frontend
    full fullstack intern junior lead leader manager product research
    researcher scientist senior software specialist stack staff student
    technician tutor web
""".split())
# The lookahead lets pairs overlap, as in "Senior Software Engineer".
TITLE_PAIR = re.compile(
    rf"\b(?=({'|'.join(TITLE_WORDS)}) ({'|'.join(TITLE_WORDS)})\b)", re.IGNORECASE
)
# Words that name the same thing. A rewrite that says one where the resume
# says another adds nothing new ("REST APIs" for "REST endpoints", "unit
# testing" for "unit tests"). Abbreviations come from the match score's synonym
# map, so "Postgres" is not new to a resume that says "PostgreSQL".
SAME_TERMS = (
    frozenset({"api", "endpoint"}),
    frozenset({"test", "testing"}),
    frozenset({"aws", "amazon web services"}),
    frozenset({"gcp", "google cloud platform"}),
    frozenset({"gcp", "google cloud"}),
    frozenset({"k8s", "kubernetes"}),
    frozenset({"go", "golang"}),
    frozenset({"node.js", "nodejs"}),
    frozenset({"ai", "artificial intelligence"}),
    frozenset({"nlp", "natural language processing"}),
    frozenset({"ci", "continuous integration"}),
    # Two pairs, so that "delivery" and "deployment" do not cover each other.
    frozenset({"cd", "continuous delivery"}),
    frozenset({"cd", "continuous deployment"}),
    frozenset({"ci/cd", "continuous integration and continuous delivery"}),
    frozenset({"ci/cd", "continuous integration and continuous deployment"}),
    # "MS" and "MA" are left out: "200 ms" and "Boston, MA" are not degrees.
    frozenset({"b.s.", "bs", "bsc", "bachelor of science"}),
    frozenset({"b.a.", "bachelor of arts"}),
    frozenset({"m.s.", "msc", "master of science"}),
    frozenset({"m.a.", "master of arts"}),
    frozenset({"mba", "master of business administration"}),
    frozenset({"phd", "ph.d.", "doctor of philosophy"}),
    *(frozenset({month[:3], month}) for month in (
        "january february march april june july august october november december"
    ).split()),
    frozenset({"sep", "sept", "september"}),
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
# Tools a rewrite may write in lowercase, which the name check cannot see. Only
# names that are not everyday words. A tool missing from this list, from the
# job's skills and from the LLM's own list is not caught in lowercase.
LOWERCASE_TOOLS = tuple("""
    airflow ansible aws cassandra css databricks datadog django docker dynamodb
    elasticsearch fastapi figma firebase gcp git github gitlab golang grafana
    graphql grpc hadoop heroku html java javascript jenkins jira jquery junit
    k8s kafka keras kotlin kubernetes langchain linux matlab mongodb mysql
    netlify next.js nginx node.js nodejs nosql numpy openai pandas php postgres
    postgresql pytest python pytorch rabbitmq redis scikit-learn splunk sql
    sqlite supabase svelte tensorflow terraform typescript vercel vue webpack
""".split())
LOWERCASE_TOOL = re.compile(
    rf"(?<![\w+#.])(?:{'|'.join(map(re.escape, LOWERCASE_TOOLS))})(?![\w+#])"
)
# A space in a term also matches a single line break, since PDF text wraps.
GAP = r"(?:[^\S\n]+|[^\S\n]*\n[^\S\n]*)"
# "GitHub" and "JavaScript", but not "React" or "REST".
CAMEL_CASE = re.compile(r"[a-z][A-Z]")


def _digits_value(m: re.Match[str]) -> str:
    """The value of a NUMBER match, so "10,000", "10000" and "10K" are equal."""
    digits = m["digits"]
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", digits):
        digits = digits.replace(",", "")
    scale = m["scale"] or m["scale_word"]
    if scale:
        if not re.fullmatch(r"\d+(?:\.\d+)?", digits):
            return digits + scale.upper()
        return f"{(Decimal(digits) * SCALES[scale.lower()]).normalize():f}"
    if m["ordinal"]:
        return digits + "TH"
    return digits + ("%" if m["percent"] else "X" if m["times"] else "")


def _word_value(m: re.Match[str]) -> str:
    """The value of a NUMBER_WORD match, in the same form as _digits_value."""
    if m["vague"]:
        return m["vague"].lower()
    if m["scale"]:
        return str(SCALES[m["scale"].lower()])
    if m["tens"]:
        value = NUMBER_WORDS[m["tens"].lower()] + NUMBER_WORDS[m["ones"].lower()]
    else:
        value = NUMBER_WORDS[m["word"].lower()]
    if m["scale_word"]:
        value *= SCALES[m["scale_word"].lower()]
    return f"{value}%" if m["percent"] else str(value)


def _numbers(text: str) -> list[tuple[int, int, str]]:
    """Each number in `text` as (start, end, value to compare)."""
    found = [(*m.span(), _digits_value(m)) for m in NUMBER.finditer(text)]
    digit_spans = [(start, end) for start, end, _ in found]
    found += [
        (*m.span(), _word_value(m))
        for m in NUMBER_WORD.finditer(text)
        # The "million" in "2 million" is already read.
        if not any(a <= m.start() < b for a, b in digit_spans)
    ]
    found += [
        (*m.span(), MULTIPLIERS[(m["verb"] or m["half"]).lower()])
        for m in MULTIPLIER.finditer(text)
    ]
    return found


def _known_numbers(original_resume: str) -> set[str]:
    # A resume "40%", "1.5M" or "1st" also covers a plain "40", "1.5" or "1".
    known = {value for _, _, value in _numbers(original_resume)}
    known |= {m["digits"] for m in NUMBER.finditer(original_resume)}
    known |= {
        f"{ORDINALS.index(m.group(0).lower()) + 1}TH"
        for m in ORDINAL_WORD.finditer(original_resume)
    }
    return known


def _new_numbers(
    revised: str, original_resume: str, name_spans: list[tuple[int, int]]
) -> list[str]:
    # Compare whole numbers, so "3" is not found inside "2023". A digit inside
    # a name ("S3") is left to the name check, so it is not reported twice.
    known = _known_numbers(original_resume)
    return sorted({
        revised[start:end]
        for start, end, value in _numbers(revised)
        # "June 1st" is the resume's "June 1".
        if not {value, value.removesuffix("TH")} & known
        and not any(a <= start < b for a, b in name_spans)
    })


def _skill_pattern(skill: str) -> re.Pattern[str]:
    # Whole words only, so "go" is not found in "good" or "sql" in "postgresql".
    # Case is ignored, and a WORD_ENDINGS form also counts ("microservices",
    # "dockerized"). Short skills get no ending, so "C" does not match "CS",
    # and "es" follows only s, x, z, ch or sh, so "Go" does not match "goes".
    # A COMMON_WORD_SKILLS skill gets no ending and must start with a capital
    # ("Reacts" and "react" are not React), or for CODE_SKILLS follow
    # SKILL_CONTEXT ("services in go").
    endings = ""
    if len(skill) >= 3:
        plural_es = re.search(r"(?:[sxz]|ch|sh)$", skill, re.IGNORECASE)
        endings = "(?:" + "|".join(e for e in WORD_ENDINGS if e != "es" or plural_es) + ")?"
    escaped = re.escape(skill).replace(r"\ ", GAP)
    body = f"(?i:{escaped}{endings})"
    if skill.lower() in COMMON_WORD_SKILLS:
        body = f"{skill[0].upper()}(?i:{skill[1:]})"
        if skill.lower() in CODE_SKILLS:
            body = f"(?:{body}|{SKILL_CONTEXT}(?i:{skill}))"
    return re.compile(rf"(?<![\w+#.]){body}(?![\w+#])")


def _capitalize_listed_skills(resume: str) -> str:
    """Gives a COMMON_WORD_SKILLS word its capital where the resume lists it as a
    skill ("python, react, docker"), so it is not taken for the plain word. A
    list is a line of items of at most three words, after an optional label."""
    lines = []
    for line in resume.split("\n"):
        label, colon, rest = line.rpartition(":")
        parts = re.split(r"([,;|\u2022])", rest)
        if all(len(part.split()) <= 3 for part in parts):
            parts = [
                part.title() if part.strip(BULLET + "\r.") in COMMON_WORD_SKILLS else part
                for part in parts
            ]
        lines.append(label + colon + "".join(parts))
    return "\n".join(lines)


def _is_plain_opener(text: str, start: int, original_resume: str = "") -> bool:
    """True when a COMMON_WORD_SKILLS word opening a sentence is the plain word:
    it starts a VERB_PHRASE, or the resume has it in lowercase before the same
    next word ("make dashboards")."""
    if not _starts_sentence(text, start):
        return False
    if VERB_PHRASE.match(text, start):
        return True
    phrase = re.compile(r"(\w+) (\w+)").match(text, start)
    return phrase is not None and re.search(
        rf"\b{phrase[1].lower()} (?i:{phrase[2]})\b", original_resume
    ) is not None


def _find_skill(skill: str, text: str, original_resume: str = "") -> list[tuple[int, int]]:
    spans = [m.span() for m in _skill_pattern(skill).finditer(text)]
    if skill.lower() in COMMON_WORD_SKILLS:
        spans = [(a, b) for a, b in spans if not _is_plain_opener(text, a, original_resume)]
    return spans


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
    return any(_find_skill(v, original_resume) for v in _variants(term))


def _reworded_spans(revised: str, original_resume: str) -> list[tuple[int, int]]:
    """Where the rewrite uses a SAME_TERMS term the resume says another way, so
    "Amazon" in "Amazon Web Services" is not a new name when the resume has "AWS".
    Also where it capitalizes a job title from the resume."""
    found = [
        span
        for term in sorted(set().union(*SAME_TERMS))
        if (spans := _find_skill(term, revised)) and _variant_in_resume(term, original_resume)
        for span in spans
    ]
    for m in TITLE_PAIR.finditer(revised):
        if _find_skill(f"{m[1]} {m[2]}", original_resume):
            found.append((m.start(1), m.end(2)))
    return found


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
    lower = word.lower()
    # "Github" for "GitHub". The capital inside shows that it is a name.
    if lower in lower_resume_words and (
        CAMEL_CASE.search(word)
        or any(w.lower() == lower and CAMEL_CASE.search(w) for w in resume_words)
    ):
        return True
    # "spring release" in the resume does not cover "Spring services".
    if lower in COMMON_WORD_SKILLS:
        return False
    # Only a sentence's first word may differ in case from the resume, since
    # grammar capitalized it. Elsewhere "React" must not match "react to".
    return starts_sentence and bool({f.lower() for f in forms} & lower_resume_words)


def _starts_sentence(text: str, position: int) -> bool:
    before = text[:position].rstrip(BULLET)
    return not before or before[-1] in SENTENCE_END


def _is_common_opener(text: str, match: re.Match[str], original_resume: str) -> bool:
    """True when a sentence's first word is capitalized by grammar, not because
    it is a name."""
    word = match.group(0).lower()
    # "builds" and "launches" open a sentence the way "build" and "launch" do.
    bases = {word, word.removesuffix("s"), word.removesuffix("es")}
    if bases & COMMON_FIRST_WORDS or (bases - {word}) & COMMON_WORD_SKILLS:
        return True
    return word in COMMON_WORD_SKILLS and _is_plain_opener(text, match.start(), original_resume)


def _may_be_name(text: str, start: int, end: int) -> bool:
    word = text[start:end].lstrip(".")
    if len(word) == 1:
        around = text[start - 1 : start] + text[end : end + 1]
        return word in ONE_LETTER_NAMES and not set(around) & set("&/")
    # A name has a capital letter somewhere ("iOS", "eBay").
    return any(c.isupper() for c in word) and word not in UNITS


def flag(suggestion: SuggestionDraft, original_resume: str, skills: list[str]) -> Suggestion:
    reasons: list[str] = []
    revised = suggestion.revised.translate(LOOKALIKES)
    original_resume = _capitalize_listed_skills(original_resume.translate(LOOKALIKES))
    number_spans = [(start, end) for start, end, _ in _numbers(revised)]
    candidates = [
        m
        for m in WORD_TOKEN.finditer(revised)
        if _may_be_name(revised, m.start(), m.end())
        # "Million" in "$2 Million" and "Three" opening a sentence are numbers.
        and not any(
            a < m.start() < b or (a == m.start() and m.end() <= b and _starts_sentence(revised, a))
            for a, b in number_spans
        )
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
        skill = skill.translate(LOOKALIKES).strip()
        if skill:
            unique_skills.setdefault(skill.lower(), (skill, as_written))

    # Where flagged skills sit in the rewrite, so their words ("Google" in
    # "Google Cloud") are not reported again as new names, and a CLAIM_TERMS
    # entry inside one already flagged ("data pipeline" in "Data Pipelines")
    # is not reported twice.
    skill_spans: list[tuple[int, int]] = []
    for skill, as_written in unique_skills.values():
        # A variant in the rewrite is the same claim ("unit testing" for "unit test").
        found = sorted(
            span
            for term in [skill, *_variants(skill)]
            for span in _find_skill(term, revised, original_resume)
        )
        overlaps = as_written and any(
            a <= start < b for start, _ in found for a, b in skill_spans
        )
        if (
            found
            and not overlaps
            and not _find_skill(skill, original_resume)
            and not _variant_in_resume(skill, original_resume)
        ):
            shown = suggestion.revised[slice(*found[0])] if as_written else skill
            reasons.append(f"Adds a skill not in your resume: {shown}.")
            skill_spans.extend(found)

    for tool in dict.fromkeys(
        m.group(0)
        for m in LOWERCASE_TOOL.finditer(revised)
        if not any(a <= m.start() < b for a, b in skill_spans)
    ):
        if not _find_skill(tool, original_resume) and not _variant_in_resume(tool, original_resume):
            reasons.append(f"Adds a skill not in your resume: {tool}.")

    known_spans = skill_spans + _reworded_spans(revised, original_resume)
    resume_words = {w.lstrip(".") for w in WORD_TOKEN.findall(original_resume)}
    lower_resume_words = {w.lower() for w in resume_words}
    new_names: set[str] = set()
    for match in candidates:
        noun = match.group(0)
        starts = _starts_sentence(revised, match.start())
        if _in_resume(noun, resume_words, lower_resume_words, starts):
            continue
        if starts and _is_common_opener(revised, match, original_resume):
            continue
        if _variant_in_resume(noun, original_resume):
            continue
        if not any(start <= match.start() < end for start, end in known_spans):
            new_names.add(noun)
    reasons.extend(f"Adds a name not in your resume: {noun}." for noun in sorted(new_names))

    return Suggestion(
        **suggestion.model_dump(include=set(SuggestionDraft.model_fields)),
        flagged=bool(reasons),
        flag_reasons=reasons,
    )
