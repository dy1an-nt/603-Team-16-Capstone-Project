// To handle job analysis and display results

// Bumped whenever the current resume changes, so a response for an older
// resume or account is dropped instead of rendered.
let analysisGeneration = 0;
let analysisResumeId = null;
let analyzing = false;
// True while a rewrite suggestion request runs, so a new analysis cannot replace its panel.
let revising = false;

//read job description box
function getJobDescription() {
    const jobInput = document.getElementById("job-text");
    return jobInput.value.trim();
}

//show scores/issues/suggested fixes in results section
// `revision` is a saved revision to reopen in the panel. `revisionNote` explains
// why one that should exist could not be loaded.
function displayAnalysis(analysis, { revision = null, revisionNote = "" } = {}) {
    const resultsSection = document.getElementById("results");
    const resultsBody = document.getElementById("results-body");

    resultsBody.replaceChildren();

    const summary = revisionElement("div", "", "score-summary");
    summary.append(scoreTile("ATS score", analysis.ats_score,
        "Rule-based check of your original resume."));

    let matchTile = null;
    if (typeof analysis.match_score === "number") { //if analysis contains job match score, show it
        matchTile = scoreTile("Job match score", analysis.match_score,
            "How well your resume fits this job description.");
        summary.append(matchTile);
    } else {
        const note = revisionElement("div", "", "score-tile score-tile-empty");
        note.append(revisionElement("p", "No job match score", "score-label"),
            revisionElement("p", "Paste a job description on the Analyze page to compare your resume to a job.",
                "score-note"));
        summary.append(note);
    }
    resultsBody.append(summary);

    const job = analysis.job_requirements;
    if (job?.job_title) {
        const title = revisionElement("p", "Matched against: ", "job-title");
        title.append(revisionElement("strong", job.job_title));
        resultsBody.append(title);
    }

    // keywords is null for an ATS-only analysis.
    if (analysis.keywords) {
        const keywordsSection = revisionElement("section", "", "results-section");
        keywordsSection.append(revisionElement("h3", "Keywords"));
        const matched = new Set(analysis.keywords.matched);
        // Required and preferred come from the job description. Fall back to the
        // combined report when the requirements are missing.
        const groups = job
            ? [["Required skills", job.required_skills], ["Preferred skills", job.preferred_skills]]
            : [["Skills", [...analysis.keywords.matched, ...analysis.keywords.missing]]];
        for (const [label, skills] of groups) {
            if (skills.length === 0) continue;
            const found = skills.filter((skill) => matched.has(skill));
            const missing = skills.filter((skill) => !matched.has(skill));
            const group = revisionElement("div", "", "keyword-group");
            group.append(revisionElement("h4", `${label}: ${found.length} of ${skills.length} found`));
            group.append(keywordList("Found in your resume", found, "keyword-found"));
            group.append(keywordList("Missing from your resume", missing, "keyword-missing"));
            keywordsSection.append(group);
        }
        if (keywordsSection.childElementCount === 1) {
            keywordsSection.append(revisionElement("p", "No skills were found in the job description.", "muted"));
        }
        resultsBody.append(keywordsSection);
    }

    const issuesSection = revisionElement("section", "", "results-section");
    issuesSection.append(revisionElement("h3", `ATS issues (${analysis.issues.length})`));

    if (analysis.issues.length === 0) { //if no issues are found
        issuesSection.append(revisionElement("p", "No ATS issues found."));
    } else {
        const issuesList = revisionElement("ul", "", "issue-list");

        for (const issue of analysis.issues) { //list item for each issue
            const item = document.createElement("li");
            item.append(
                revisionElement("p", issue.message, "issue-message"),
                revisionElement("p", `Suggested fix: ${issue.fix}`),
                revisionElement("p", `Rule: ${issue.rule}`, "issue-rule"),
            );
            issuesList.append(item);
        }

        issuesSection.append(issuesList);
    }
    resultsBody.append(issuesSection);

    resultsBody.append(createRevisionPanel(analysis.id, (updated) => {
        updateMatchTile(matchTile, updated);
    }, { saved: revision, note: revisionNote, issueRules: analysis.issues.map((issue) => issue.rule) }));
    resultsSection.hidden = false;
}

function scoreTile(label, score, note) {
    const tile = revisionElement("div", "", "score-tile");
    const value = revisionElement("p", "", "score-value");
    value.append(revisionElement("span", String(score), "score-number"),
        revisionElement("span", "/100", "score-max"));
    tile.append(revisionElement("p", label, "score-label"), value,
        revisionElement("p", note, "score-note"));
    return tile;
}

// The match tile shows the re-scored resume once a decision changes it.
// Only the match score is re-scored, so the ATS tile keeps the original.
function updateMatchTile(tile, revision) {
    if (!tile || !tile.isConnected || revision.new_match_score == null) return;
    tile.querySelector(".score-number").textContent = String(revision.new_match_score);
    tile.querySelector(".score-note").textContent = revision.new_match_score === revision.original_match_score
        ? "Your accepted suggestions have not changed this score."
        : `Was ${revision.original_match_score} before your accepted suggestions.`;
}

function keywordList(label, keywords, className) {
    const wrapper = revisionElement("div", "", "keyword-row");
    wrapper.append(revisionElement("p", `${label} (${keywords.length})`, "keyword-label"));
    if (keywords.length === 0) {
        wrapper.append(revisionElement("p", "None", "muted"));
        return wrapper;
    }
    const list = revisionElement("ul", "", "tag-list");
    for (const keyword of keywords) {
        list.append(revisionElement("li", keyword, `tag ${className}`));
    }
    wrapper.append(list);
    return wrapper;
}

// A spinner and a time estimate for slow requests. Callers put it in a status line.
function progressElement(message, note) {
    const progress = revisionElement("div", "", "progress");
    const spinner = revisionElement("span", "", "spinner");
    spinner.setAttribute("aria-hidden", "true");
    const text = document.createElement("div");
    text.append(revisionElement("p", message, "progress-message"));
    if (note) text.append(revisionElement("p", note, "muted"));
    progress.append(spinner, text);
    return progress;
}

//get analysis results, display them or show error
async function runAnalysis(resumeId, jobDescription) {
    if (analyzing) return; //one request at a time, so double clicks do not save duplicates

    const resultsSection = document.getElementById("results");
    const resultsBody = document.getElementById("results-body");
    const generation = analysisGeneration;

    analyzing = true;
    updateAnalysisControls();
    resultsSection.hidden = false;
    //show while waiting for results. The status line goes in empty, so the message is announced.
    const progress = statusLine("progress-live");
    resultsBody.replaceChildren(progress);
    setTimeout(() => {
        if (!progress.isConnected) return;
        progress.append(progressElement(
            jobDescription ? "Analyzing your resume against the job description..." : "Checking your resume...",
            jobDescription ? "This can take up to about 20 seconds." : "This usually takes a few seconds.",
        ));
    }, 50);

    try {
        const analysis = await api.createAnalysis(resumeId, jobDescription);
        if (generation !== analysisGeneration) return;
        displayAnalysis(analysis);
    } catch (error) {
        if (generation !== analysisGeneration) return;
        displayAnalysisError(error, resumeId, jobDescription);
    } finally {
        // A resume change already reset `analyzing` and may have started a newer request.
        if (generation === analysisGeneration) {
            analyzing = false;
            updateAnalysisControls();
        }
    }
}

// display analysis errors and recovery options for a 502 response or a network failure.
function displayAnalysisError(error, resumeId, jobDescription) {
    const resultsBody = document.getElementById("results-body");
    resultsBody.replaceChildren(); //clear prev results

    if (error.status === 401) { //token is already cleared by api.js, so return to login
        renderAccount("Your session has expired. Log in again to run the analysis.");
        return;
    }

    // fetch rejects with a TypeError and no status when the server can't be reached.
    const networkError = error.status === undefined && error instanceof TypeError;

    const message = document.createElement("p");
    message.textContent = networkError
        ? "Could not reach the server. Check your connection and try again."
        : error.message;
    resultsBody.append(message);

    if (error.status === 502 || networkError) { //show recovery buttons only for these errors
        const retryButton = document.createElement("button");
        retryButton.type = "button";
        retryButton.textContent = "Retry";
        // Retry the same resume the failed request used.
        retryButton.addEventListener("click", () => runAnalysis(resumeId, jobDescription));
        resultsBody.append(retryButton);
    }

    if (error.status === 502) {
        const atsOnlyButton = document.createElement("button");
        atsOnlyButton.type = "button";
        atsOnlyButton.textContent = "ATS score only"; //only ATS
        atsOnlyButton.className = "ats-only-btn";
        atsOnlyButton.addEventListener("click", () => runAnalysis(resumeId, ""));
        resultsBody.append(atsOnlyButton);
    }
}

// once a resume has been uploaded, enable analysis
function updateAnalysisControls() {
    const resumeId = window.currentResumeId;
    const hasResume = Number.isInteger(resumeId);
    const jobInput = document.getElementById("job-text");
    const analyzeButton = document.getElementById("analyze-btn");
    const analysisHelp = document.getElementById("analysis-help");

    if (resumeId !== analysisResumeId) { //new upload, logout, or account deletion
        analysisResumeId = resumeId;
        analysisGeneration += 1;
        analyzing = false;
        revising = false;
        document.getElementById("results-body").replaceChildren();
        document.getElementById("results").hidden = true;
    }

    document.getElementById("analysis-upload-link").hidden = hasResume;
    jobInput.disabled = !hasResume;
    analyzeButton.disabled = !hasResume || analyzing || revising;
    analyzeButton.textContent = analyzing ? "Analyzing..." : "Analyze";

    analysisHelp.textContent = hasResume
        ? "Paste a job description for matching, or leave it blank for ATS-only analysis."
        : "Upload a resume first to enable analysis.";

    if (!hasResume) {
        jobInput.value = ""; //empty the box when there is no current resume/choosing a new file/logging out
    }
}

// update analysis controls when the resume section is shown or hidden
const resumeStateObserver = new MutationObserver(updateAnalysisControls);

resumeStateObserver.observe(document.getElementById("parsed-resume"), {
    attributes: true,
    attributeFilter: ["hidden"],
});

updateAnalysisControls();

// Starts step 1 with nothing on screen. The resume, analyses and rewrites stay saved in History.
function startNewResume() {
    clearParsedResume();
    updateUploadControls();
    updateAnalysisControls();
    goTo("upload");
}


//run analysis using the currently uploaded resume
document.getElementById("analyze-btn").addEventListener("click", () => {
    const resumeId = window.currentResumeId;

    if (!Number.isInteger(resumeId)) {
        document.getElementById("results").hidden = false;
        document.getElementById("results-body").textContent = "Upload a resume first.";
        return;
    }

    runAnalysis(resumeId, getJobDescription());
    goTo("results");
});

function revisionElement(tag, text, className) {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    return element;
}

function revisionButton(text) {
    const button = revisionElement("button", text);
    button.type = "button";
    return button;
}

// A status line beside the control it reports on, so feedback shows where the user clicked.
function statusLine(className) {
    const status = revisionElement("div", "", className);
    status.setAttribute("role", "status");
    return status;
}

// `saved` reopens an existing revision, drawn as it looked after it was generated.
// `issueRules` are the analysis's ATS issue rules. The download fixes some of them.
function createRevisionPanel(analysisId, onRevision, { saved = null, note = "", issueRules = [] } = {}) {
    const panel = revisionElement("section", "", "revision-panel");
    const heading = revisionElement("h3", "Rewrite suggestions");
    const disclosure = revisionElement("p",
        "Generating suggestions sends your resume text to a third-party AI service.", "muted");
    const generate = revisionButton("Get rewrite suggestions");
    const generateStatus = statusLine("revision-status");
    const review = document.createElement("div");

    // Runs one request with every panel button disabled. Feedback goes to `status`,
    // the line next to the control that started it.
    async function runRevisionAction({ action, status, pending, success = "", fallback, trigger }) {
        const buttons = [...panel.querySelectorAll("button:not(:disabled)")];
        buttons.forEach((button) => { button.disabled = true; });
        const generation = analysisGeneration;
        revising = true;
        updateAnalysisControls();
        status.classList.remove("error-message");
        status.replaceChildren(pending);

        try {
            const result = await action();
            if (!panel.isConnected) return;
            status.textContent = typeof success === "function" ? success(result) : success;
            return result;
        } catch (error) {
            if (!panel.isConnected) return;
            if (error.status === 401) {
                renderAccount("Your session has expired. Log in again to review suggestions.");
                return;
            }
            // fetch rejects with a TypeError and no status when the server can't be reached.
            const networkError = error.status === undefined && error instanceof TypeError;
            status.classList.add("error-message");
            if (networkError) {
                status.textContent = "Could not reach the server. Check your connection and try again.";
            } else {
                status.textContent = error.status === 502 && fallback ? fallback : error.message;
            }
        } finally {
            buttons.forEach((button) => { button.disabled = false; });
            // A disabled button drops keyboard focus. Give it back to the control the user used.
            if (trigger?.isConnected && (document.activeElement === document.body || document.activeElement === trigger)) {
                trigger.focus();
            }
            // A resume change already reset `revising`.
            if (generation === analysisGeneration) {
                revising = false;
                updateAnalysisControls();
            }
        }
    }

    function matchSummary(revision) {
        if (revision.original_match_score == null) return "";
        // new_match_score stays null until the first decision is saved.
        return revision.new_match_score == null || revision.new_match_score === revision.original_match_score
            ? `Match score: ${revision.original_match_score}`
            : `Match score: ${revision.original_match_score} → ${revision.new_match_score}`;
    }

    function savedMessage(revision, saved = "Decision saved.") {
        const score = revision.new_match_score == null ? "" : ` Match score is now ${revision.new_match_score}.`;
        return `${saved}${score}`;
    }

    function renderRevision(initial) {
        review.replaceChildren();
        let revision = initial;

        if (revision.suggestions.length === 0) {
            review.append(revisionElement("p", "No rewrite suggestions were returned."));
            return;
        }

        review.append(revisionElement("p",
            "Review every suggestion before using it. Flagged items add things not found in your resume.",
            "revision-warning"));

        // Stays in view while scrolling the cards, so the score and counts are always visible.
        const summary = revisionElement("div", "", "revision-summary");
        const summaryScore = revisionElement("p", "", "revision-summary-score");
        const summaryCounts = revisionElement("p", "", "revision-summary-counts");
        const bulk = revisionElement("div", "", "revision-actions");
        const hasFlagged = revision.suggestions.some((suggestion) => suggestion.flagged);
        // Flagged suggestions add claims not found in the resume, so each needs its own review.
        const acceptAll = revisionButton(hasFlagged ? "Accept all unflagged" : "Accept all");
        const rejectAll = revisionButton("Reject all");
        acceptAll.className = "secondary";
        rejectAll.className = "secondary";
        const bulkStatus = statusLine("revision-status");
        // On the button row, so a message does not make the sticky bar taller.
        bulk.append(acceptAll, rejectAll, bulkStatus);
        summary.tabIndex = -1;
        summary.append(summaryScore, summaryCounts, bulk);
        review.append(summary);

        const cards = revision.suggestions.map((suggestion, index) => {
            const card = revisionElement("article", "", "suggestion-card");
            const label = `${index + 1}. ${suggestion.section}`;
            card.append(revisionElement("h4", label, "suggestion-section"));

            if (suggestion.flagged) {
                card.classList.add("suggestion-flagged");
                const flag = revisionElement("div", "", "revision-warning");
                flag.append(revisionElement("strong", "Flagged for review"));
                const reasons = document.createElement("ul");
                suggestion.flag_reasons.forEach((reason) => {
                    reasons.append(revisionElement("li", reason));
                });
                flag.append(reasons);
                card.append(flag);
            }

            const comparison = revisionElement("dl", "", "suggestion-comparison");
            for (const [title, text, className] of [
                ["Original", suggestion.original, "comparison-original"],
                ["Revised", suggestion.revised, "comparison-revised"],
            ]) {
                const side = revisionElement("div", "", className);
                const body = document.createElement("dd");
                body.append(resumeTextElement(text));
                side.append(revisionElement("dt", title), body);
                comparison.append(side);
            }
            card.append(comparison, revisionElement("p", `Reason: ${suggestion.reason}`, "suggestion-reason"));

            if (suggestion.keywords_added.length > 0) {
                const keywords = revisionElement("div", "", "suggestion-keywords");
                keywords.append(revisionElement("span", "Keywords added"));
                suggestion.keywords_added.forEach((keyword) => {
                    keywords.append(revisionElement("span", keyword, "suggestion-tag"));
                });
                card.append(keywords);
            }

            const actions = revisionElement("div", "", "revision-actions");
            const status = statusLine("revision-status");
            const buttons = {};
            for (const [text, accepted] of [["Accept", true], ["Reject", false]]) {
                const button = revisionButton(text);
                button.className = "secondary";
                // The visible text alone repeats on every card.
                button.setAttribute("aria-label", `${text} suggestion ${label}`);
                button.addEventListener("click", async () => {
                    // Already saved. Sending it again would only re-run the match score.
                    if (revision.suggestions[index].accepted === accepted) return;
                    const updated = await runRevisionAction({
                        action: () => api.updateRevision(revision.id, [{ index, accepted }]),
                        status,
                        pending: "Saving decision...",
                        success: savedMessage,
                        trigger: button,
                    });
                    if (updated) applyRevision(updated, status);
                });
                buttons[accepted] = button;
                actions.append(button);
            }
            actions.append(status);
            card.append(actions);
            review.append(card);
            return { card, buttons };
        });

        const downloadSection = revisionElement("div", "", "revision-downloads");
        const downloadNote = revisionElement("p", "", "muted");
        const downloads = revisionElement("div", "", "revision-actions");
        const downloadStatus = statusLine("revision-status");

        // The resume text has no email or phone an ATS can read, so offer to add them.
        // They go into the download only and are not saved.
        const contactInputs = {};
        const contactSection = revisionElement("div", "", "revision-contact");
        if (issueRules.includes("missing_contact_info")) {
            contactSection.append(revisionElement("p",
                "Your resume has no email or phone number an ATS can read. Add them to your download (not saved):",
                "muted"));
            for (const [key, label, type, autocomplete] of [
                ["email", "Email", "email", "email"],
                ["phone", "Phone (with area code)", "tel", "tel"],
            ]) {
                const field = revisionElement("p", "", "contact-field");
                const input = document.createElement("input");
                input.type = type;
                input.id = `revision-contact-${key}`;
                input.autocomplete = autocomplete;
                const fieldLabel = revisionElement("label", label);
                fieldLabel.htmlFor = input.id;
                field.append(fieldLabel, input);
                contactSection.append(field);
                contactInputs[key] = input;
            }
        }
        const fixedRules = [
            ["mixed_date_formats", "one date format"],
            ["unusual_symbols", "plain characters in place of unusual symbols"],
        ].filter(([rule]) => issueRules.includes(rule)).map(([, text]) => text);
        const fixesNote = fixedRules.length
            ? revisionElement("p", `Your download also uses ${fixedRules.join(" and ")}.`, "muted")
            : null;

        function contactDetails() {
            const contact = {};
            for (const [key, input] of Object.entries(contactInputs)) {
                if (input.value.trim()) contact[key] = input.value.trim();
            }
            return contact;
        }

        for (const format of ["txt", "docx", "pdf"]) {
            const button = revisionButton(`Download .${format}`);
            button.addEventListener("click", async () => {
                const file = await runRevisionAction({
                    action: () => api.exportRevision(revision.id, format, contactDetails()),
                    status: downloadStatus,
                    pending: `Preparing .${format} download...`,
                    success: `Your .${format} download has started.`,
                    trigger: button,
                });
                if (!file) return;

                const url = URL.createObjectURL(file.blob);
                const link = document.createElement("a");
                link.href = url;
                link.download = file.filename || `resume-revised.${format}`;
                panel.append(link);
                link.click();
                link.remove();
                setTimeout(() => URL.revokeObjectURL(url), 1000);
            });
            downloads.append(button);
        }
        downloadSection.append(revisionElement("h4", "Download your resume"), downloadNote);
        if (fixesNote) downloadSection.append(fixesNote);
        if (contactSection.childElementCount) downloadSection.append(contactSection);
        downloadSection.append(downloads, downloadStatus);
        review.append(downloadSection);

        const nextSection = revisionElement("div", "", "revision-downloads");
        const nextNote = revisionElement("p", "Your scores and decisions are saved. Reopen them any time from ", "muted");
        const historyLink = revisionElement("a", "History");
        historyLink.href = "#/history";
        nextNote.append(historyLink, ".");
        const startOver = revisionElement("a", "Check another resume", "button");
        startOver.href = "#/upload";
        startOver.addEventListener("click", (event) => {
            event.preventDefault();
            startNewResume();
        });
        nextSection.append(revisionElement("h4", "Done with this resume?"), nextNote, startOver);
        review.append(nextSection);

        // Bulk actions send every changed decision in one request.
        for (const [button, accepted] of [[acceptAll, true], [rejectAll, false]]) {
            button.addEventListener("click", async () => {
                const decisions = revision.suggestions
                    .map((suggestion, index) => ({ suggestion, index }))
                    .filter(({ suggestion }) => suggestion.accepted !== accepted && !(accepted && suggestion.flagged))
                    .map(({ index }) => ({ index, accepted }));
                if (decisions.length === 0) {
                    bulkStatus.classList.remove("error-message");
                    bulkStatus.textContent = accepted
                        ? `Every ${hasFlagged ? "unflagged " : ""}suggestion is already accepted.`
                        : "Every suggestion is already rejected.";
                    return;
                }
                const updated = await runRevisionAction({
                    action: () => api.updateRevision(revision.id, decisions),
                    status: bulkStatus,
                    pending: "Saving decisions...",
                    success: (result) => savedMessage(result, `${decisions.length} decisions saved.`),
                    trigger: button,
                });
                if (updated) applyRevision(updated, bulkStatus);
            });
        }

        // Updates the cards in place, so each status line and the focused button survive a save.
        // Other status lines are cleared, since an older "Match score is now" would be stale.
        function applyRevision(updated, reportedBy) {
            revision = updated;
            review.querySelectorAll(".revision-status").forEach((line) => {
                if (line !== reportedBy) line.replaceChildren();
            });
            revision.suggestions.forEach((suggestion, index) => {
                const { card, buttons } = cards[index];
                card.classList.toggle("suggestion-accepted", suggestion.accepted === true);
                card.classList.toggle("suggestion-rejected", suggestion.accepted === false);
                buttons.true.setAttribute("aria-pressed", String(suggestion.accepted === true));
                buttons.false.setAttribute("aria-pressed", String(suggestion.accepted === false));
            });

            const accepted = revision.suggestions.filter((suggestion) => suggestion.accepted === true).length;
            const rejected = revision.suggestions.filter((suggestion) => suggestion.accepted === false).length;
            const open = revision.suggestions.length - accepted - rejected;
            summaryScore.textContent = matchSummary(revision);
            summaryScore.hidden = summaryScore.textContent === "";
            summaryCounts.textContent = `${accepted} accepted, ${rejected} rejected, ${open} to review`;

            // The export falls back to the original resume until a suggestion is accepted.
            downloadNote.textContent = accepted === 0
                ? "No suggestions are accepted yet, so a download contains your original resume."
                : `The download includes your ${accepted} accepted ${accepted === 1 ? "suggestion" : "suggestions"}.`;
            onRevision?.(revision);
        }

        applyRevision(revision);
    }

    generate.addEventListener("click", async () => {
        const revision = await runRevisionAction({
            action: () => api.createRevision(analysisId),
            status: generateStatus,
            pending: progressElement("Generating rewrite suggestions...",
                "This can take up to about 20 seconds."),
            success: "Rewrite suggestions are ready.",
            fallback: "Suggestions are unavailable right now. Your ATS score is still valid. Try again.",
            trigger: generate,
        });
        if (revision) {
            generate.remove();
            disclosure.remove();
            renderRevision(revision);
            // The focused button is gone, so move focus to the new summary.
            review.querySelector(".revision-summary")?.focus();
        }
    });

    // A saved revision with no suggestions leaves nothing to review, so offer to generate again.
    if (saved?.suggestions.length > 0) {
        panel.append(heading, review);
        renderRevision(saved);
    } else {
        panel.append(heading, disclosure, generate, generateStatus, review);
        // Set after the panel is drawn, so the status line announces it.
        if (note) setTimeout(() => { generateStatus.textContent = note; }, 50);
    }
    return panel;
}
