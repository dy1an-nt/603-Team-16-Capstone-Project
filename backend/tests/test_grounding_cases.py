"""Edge cases for the grounding check (FR-18, NFR-6), one row each.

Every row is a resume line, a rewrite of it, the job's skills, and exactly what
the check should report. An empty set means the rewrite adds nothing new. When a
rule in services/grounding.py changes, add the case here so that a fix for one
row cannot quietly break another.
"""

import pytest

from app.schemas import SuggestionDraft
from app.services import grounding


def reported(resume_line: str, revised: str, skills: list[str]) -> set[str]:
    """The items named in the flag reasons, without the sentence around them."""
    draft = SuggestionDraft(
        section="experience", original=resume_line, revised=revised, reason="test"
    )
    out = grounding.flag(draft, f"Experience\n{resume_line}\n", skills)
    assert out.flagged == bool(out.flag_reasons)
    return {reason.split(": ", 1)[1].removesuffix(".") for reason in out.flag_reasons}


# The rewrite says something the resume does not. Missing one breaks NFR-6.
INVENTED = [
    pytest.param(
        "- Built pages with HTML", "- Built React pages with HTML", ["React"],
        {"React"}, id="new-skill-mid-sentence",
    ),
    pytest.param(
        "- Built mobile screens in React", "- Built mobile screens in React Native",
        ["React Native"], {"React Native"}, id="longer-name-than-resume-skill",
    ),
    pytest.param(
        "- Built a parser in C++", "- Built a parser in C++ and C", [],
        {"C"}, id="c-is-not-covered-by-c-plus-plus",
    ),
    pytest.param(
        "- Interned at Acme in Boston", "- Interned at Boston Dynamics", [],
        {"Dynamics"}, id="employer-sharing-a-resume-word",
    ),
    pytest.param(
        "- Hit every sales target", "- Hit every sales goal at Target", [],
        {"Target"}, id="employer-that-is-a-plain-word-in-resume",
    ),
    pytest.param(
        "- Planned the spring release", "- Spring services shipped for the release", [],
        {"Spring"}, id="skill-opening-bullet-plain-word-in-resume",
    ),
    pytest.param(
        "- Deployed services", "- Deployed services on kubernetes", [],
        {"kubernetes"}, id="lowercase-tool-not-in-job-skills",
    ),
    pytest.param(
        "- Built alerts in Python", "- Built real\u2011time alerts in Python", [],
        {"real\u2011time"}, id="claim-with-non-breaking-hyphen",
    ),
    pytest.param(
        "- Supported 40 users", "- Raised usage 40%", [],
        {"40%"}, id="percent-not-covered-by-count",
    ),
    pytest.param(
        "- Improved sign-ups", "- Improved sign-ups and doubled retention", [],
        {"doubled"}, id="multiplier-verb",
    ),
    pytest.param(
        "- Supported users", "- Supported hundreds of users", [],
        {"hundreds"}, id="vague-large-count",
    ),
    pytest.param(
        "- Supported users", "- Supported a thousand users", [],
        {"thousand"}, id="spelled-out-thousand",
    ),
    # Counter-cases: each is one step away from a rewording the check accepts.
    pytest.param(
        "- Moved a site to Vue", "- React to Vue migration finished", ["React"],
        {"React"}, id="react-to-vue-is-not-the-verb",
    ),
    pytest.param(
        "- React to incidents on call", "- Built pages in React", ["React"],
        {"React"}, id="verb-in-resume-does-not-cover-skill",
    ),
    pytest.param(
        "- Managed a $2 million budget", "- Managed a $2B budget", [],
        {"2B"}, id="million-is-not-billion",
    ),
    pytest.param(
        "- Served 10,000 users", "- Served 100K users", [],
        {"100K"}, id="ten-thousand-is-not-100k",
    ),
    pytest.param(
        "- Won first place", "- Won 1 award", [],
        {"1"}, id="ordinal-does-not-cover-count",
    ),
    pytest.param(
        "- Added a third-party login", "- Won 3rd place for a login", [],
        {"3rd"}, id="third-party-is-not-3rd",
    ),
    pytest.param(
        "- Trained 20 interns", "- Trained interns twenty percent faster", [],
        {"twenty percent"}, id="percent-word-not-covered-by-count",
    ),
    pytest.param(
        "- Worked as a software engineer", "- Served as a Senior Software Engineer", [],
        {"Senior"}, id="inflated-job-title",
    ),
    pytest.param(
        "- Set up continuous delivery", "- Set up continuous deployment", [],
        {"continuous deployment"}, id="delivery-is-not-deployment",
    ),
    pytest.param(
        "- Set up continuous integration", "- Set up CI/CD", [],
        {"CI/CD"}, id="ci-alone-is-not-ci-cd",
    ),
    pytest.param(
        "- Kept latency under 200 ms", "- Earned a Master of Science", [],
        {"Master", "Science"}, id="milliseconds-are-not-a-degree",
    ),
    pytest.param(
        "- Handled the rest of the backlog", "- Handled REST calls", [],
        {"REST"}, id="acronym-that-is-a-plain-word-in-resume",
    ),
    pytest.param(
        "- Reported to the director", "- Served as Director", [],
        {"Director"}, id="title-of-someone-else-in-resume",
    ),
    pytest.param(
        "- Served models", "- Flask to serve models", ["Flask"],
        {"Flask"}, id="skill-before-to-is-not-a-verb",
    ),
    pytest.param(
        "- Cut load time", "- Cut load time in half", [],
        {"in half"}, id="cut-in-half",
    ),
    pytest.param(
        "- Stay calm, react, and adapt to whatever happens", "- Built React apps", ["React"],
        {"React"}, id="verb-between-commas-is-not-a-listed-skill",
    ),
]

# The rewrite only rewords the resume. A flag here is a false alarm.
FAITHFUL = [
    pytest.param(
        "- Service handles alerts in Python", "- Reacts to alerts in Python", ["React"],
        set(), id="reacts-verb-opening-bullet",
    ),
    pytest.param(
        "- Good at debugging Python", "- Excels at debugging Python", ["Excel"],
        set(), id="excels-verb-opening-bullet",
    ),
    pytest.param(
        "- Found the cause of outages", "- Diagnosed the cause of outages", [],
        set(), id="past-tense-opener-not-in-list",
    ),
    pytest.param(
        "- Built internal tools", "- Build internal tools", [],
        set(), id="present-tense-opener",
    ),
    pytest.param(
        "- Worked as a software engineer", "- Served as a Software Engineer", [],
        set(), id="job-title-capitalized",
    ),
    pytest.param(
        "- Ran unit\n  tests nightly", "- Ran unit tests nightly", [],
        set(), id="phrase-wrapped-across-lines",
    ),
    pytest.param(
        "- Hosted on Amazon Web Services", "- Hosted on AWS", ["AWS"],
        set(), id="aws-abbreviation",
    ),
    pytest.param(
        "- Ran Kubernetes clusters", "- Ran K8s clusters", [],
        set(), id="k8s-abbreviation",
    ),
    pytest.param(
        "- Wrote services in Golang", "- Wrote services in Go", ["Go"],
        set(), id="golang-is-go",
    ),
    pytest.param(
        "- Wrote services in NodeJS", "- Wrote services in Node.js", ["Node.js"],
        set(), id="nodejs-spelling",
    ),
    pytest.param(
        "- Reviewed code on GitHub", "- Reviewed code on Github", [],
        set(), id="name-with-different-inner-case",
    ),
    pytest.param(
        "- Set up CI/CD for the team", "- Set up continuous integration for the team", [],
        set(), id="ci-cd-spelled-out",
    ),
    pytest.param(
        "- Earned a B.S. in Biology", "- Earned a Bachelor of Science in Biology", [],
        set(), id="degree-spelled-out",
    ),
    pytest.param(
        "- Interned from Jan 2023", "- Interned from January 2023", [],
        set(), id="month-spelled-out",
    ),
    pytest.param(
        "- Cut load time 40 percent", "- Cut load time 40%", [],
        set(), id="percent-word-to-sign",
    ),
    pytest.param(
        "- Served 1,000 users", "- Served 1000 users", [],
        set(), id="thousands-comma-dropped",
    ),
    pytest.param(
        "- Served 10,000 users", "- Served 10K users", [],
        set(), id="thousands-to-k",
    ),
    pytest.param(
        "- Managed a $2 million budget", "- Managed a $2M budget", [],
        set(), id="million-to-m",
    ),
    pytest.param(
        "- Won first place", "- Won 1st place", [],
        set(), id="ordinal-word-to-digit",
    ),
    pytest.param(
        "- Grew sign-ups 2x", "- Doubled sign-ups", [],
        set(), id="multiplier-to-verb",
    ),
    pytest.param(
        "- Worked with 3 teams", "- Three teams supported", [],
        set(), id="count-word-opening-bullet",
    ),
    pytest.param(
        "- Managed a $2M budget", "- Managed a $2 Million budget", [],
        set(), id="capitalized-million",
    ),
    pytest.param(
        "- Cut load time 40%", "- Cut load time 40\u202f%", [],
        set(), id="percent-after-narrow-space",
    ),
    pytest.param(
        "- Built a twelve-factor app", "- Built a 12-factor app", [],
        set(), id="twelve-factor-is-not-a-count",
    ),
    pytest.param(
        "- Tester and team lead", "- Tester who doubled as team lead", [],
        set(), id="doubled-as-is-not-a-metric",
    ),
    pytest.param(
        "- Hosted on AWS", "- Hosted on Amazon Web Services", [],
        set(), id="aws-spelled-out",
    ),
    pytest.param(
        "- Shipped apps with Docker", "- Shipped docker images", [],
        set(), id="lowercase-tool-in-resume",
    ),
    pytest.param(
        "- Respond to alerts", "- React to alerts", ["React"],
        set(), id="react-to-verb-opening-bullet",
    ),
    pytest.param(
        "- I make dashboards weekly", "- Make dashboards weekly", ["Make"],
        set(), id="make-verb-used-the-same-way",
    ),
    pytest.param(
        "- Built tools", "- ... %% -- ()", ["", " "],
        set(), id="only-symbols",
    ),
    pytest.param(
        "- Cut costs by half", "- Halved costs", [],
        set(), id="by-half-to-halved",
    ),
    pytest.param(
        "- Imported 3 million rows", "- Built a 3-million-row import", [],
        set(), id="hyphenated-million",
    ),
    pytest.param(
        "- Won a first prize", "- Won 1st prize", [],
        set(), id="ordinal-after-a",
    ),
    pytest.param(
        "- Interned Sept 2023", "- Built tools, Sep 2023", [],
        set(), id="short-month-forms",
    ),
    pytest.param(
        "Skills: python, react, docker", "- React apps built", [],
        set(), id="lowercase-listed-skill-opening-bullet",
    ),
    pytest.param(
        "Skills: python, react, docker", "- Built React apps", ["React"],
        set(), id="lowercase-listed-skill-mid-sentence",
    ),
]


@pytest.mark.parametrize(("resume_line", "revised", "skills", "expected"), INVENTED)
def test_reports_invented_facts(resume_line, revised, skills, expected):
    assert reported(resume_line, revised, skills) == expected


@pytest.mark.parametrize(("resume_line", "revised", "skills", "expected"), FAITHFUL)
def test_accepts_faithful_rewording(resume_line, revised, skills, expected):
    assert reported(resume_line, revised, skills) == expected
