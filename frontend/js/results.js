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
function displayAnalysis(analysis) {
    const resultsSection = document.getElementById("results");
    const resultsBody = document.getElementById("results-body");

    resultsBody.replaceChildren();

    const atsScore = document.createElement("h3"); //create heading for ATS /100
    atsScore.textContent = `ATS score: ${analysis.ats_score}/100`;
    resultsBody.append(atsScore);

    if (typeof analysis.match_score === "number") { //if analysis contains job match score, show it
        const matchScore = document.createElement("h3");
        matchScore.textContent = `Job match score: ${analysis.match_score}/100`;
        resultsBody.append(matchScore);
    }

    // keywords is null for an ATS-only analysis.
    if (analysis.keywords) {
        const matchedHeading = document.createElement("h3");
        matchedHeading.textContent = "Matched keywords";
        resultsBody.append(matchedHeading);

        const matchedKeywords = document.createElement("p");
        matchedKeywords.textContent = analysis.keywords.matched.length > 0
            ? analysis.keywords.matched.join(", ")
            : "No matching keywords found.";
        resultsBody.append(matchedKeywords);

        const missingHeading = document.createElement("h3");
        missingHeading.textContent = "Missing keywords";
        resultsBody.append(missingHeading);

        const missingKeywords = document.createElement("p");
        missingKeywords.textContent = analysis.keywords.missing.length > 0
            ? analysis.keywords.missing.join(", ")
            : "No missing keywords.";
        resultsBody.append(missingKeywords);
    }

    const issuesHeading = document.createElement("h3");
    issuesHeading.textContent = "ATS issues";
    resultsBody.append(issuesHeading);

    if (analysis.issues.length === 0) { //if no issues are found
        const message = document.createElement("p");
        message.textContent = "No ATS issues found.";
        resultsBody.append(message);
    } else {
        const issuesList = document.createElement("ul");

        for (const issue of analysis.issues) { //list item for each issue
            const item = document.createElement("li");

            const rule = document.createElement("p");
            rule.textContent = `Rule: ${issue.rule}`;

            const message = document.createElement("p");
            message.textContent = issue.message;

            const fix = document.createElement("p");
            fix.textContent = `Suggested fix: ${issue.fix}`;

            item.append(rule, message, fix);
            issuesList.append(item);
        }

        resultsBody.append(issuesList);
    }

    resultsBody.append(createRevisionPanel(analysis.id));
    resultsSection.hidden = false;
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
    resultsBody.textContent = "Analyzing..."; //show while waiting for results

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
        atsOnlyButton.style.marginLeft = "8px";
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

function createRevisionPanel(analysisId) {
    const panel = revisionElement("section", "", "revision-panel");
    const disclosure = revisionElement("p",
        "Generating suggestions sends your resume text to a third-party AI service.", "muted");
    const generate = revisionButton("Get rewrite suggestions");
    const status = revisionElement("p", "");
    status.setAttribute("role", "status");
    const review = document.createElement("div");

    async function runRevisionAction(action, pendingMessage, successMessage = "", fallbackMessage) {
        const buttons = [...panel.querySelectorAll("button:not(:disabled)")];
        buttons.forEach((button) => { button.disabled = true; });
        const generation = analysisGeneration;
        revising = true;
        updateAnalysisControls();
        status.classList.remove("error-message");
        status.textContent = pendingMessage;

        try {
            const result = await action();
            if (!panel.isConnected) return;
            status.textContent = successMessage;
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
                status.textContent = error.status === 502 && fallbackMessage
                    ? fallbackMessage
                    : error.message;
            }
        } finally {
            buttons.forEach((button) => { button.disabled = false; });
            // A resume change already reset `revising`.
            if (generation === analysisGeneration) {
                revising = false;
                updateAnalysisControls();
            }
        }
    }

    function renderRevision(revision, focusedIndex, focusedChoice) {
        review.replaceChildren();

        if (revision.suggestions.length === 0) {
            review.append(revisionElement("p", "No rewrite suggestions were returned."));
            return;
        }

        review.append(revisionElement("p",
            "Review every suggestion before using it. Flagged items add things not found in your resume.",
            "revision-warning"));

        if (revision.original_match_score != null && revision.new_match_score != null) {
            review.append(revisionElement("p",
                `Match score: ${revision.original_match_score} → ${revision.new_match_score}`));
        }

        let focusTarget;
        revision.suggestions.forEach((suggestion, index) => {
            const card = revisionElement("article", "", "suggestion-card");
            if (suggestion.accepted === true) card.classList.add("suggestion-accepted");
            if (suggestion.accepted === false) card.classList.add("suggestion-rejected");
            card.append(revisionElement("h4", suggestion.section, "suggestion-section"));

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
            for (const [label, text, className] of [
                ["Original", suggestion.original, "comparison-original"],
                ["Revised", suggestion.revised, "comparison-revised"],
            ]) {
                const side = revisionElement("div", "", className);
                const body = document.createElement("dd");
                body.append(resumeTextElement(text));
                side.append(revisionElement("dt", label), body);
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
            for (const [label, accepted] of [["Accept", true], ["Reject", false]]) {
                const button = revisionButton(label);
                button.className = "secondary";
                button.setAttribute("aria-pressed", String(suggestion.accepted === accepted));
                button.addEventListener("click", async () => {
                    // Already saved. Sending it again would only re-run the match score.
                    if (suggestion.accepted === accepted) return;
                    const updated = await runRevisionAction(
                        () => api.updateRevision(revision.id, [{ index, accepted }]),
                        "Saving decision...",
                        "Decision saved.",
                    );
                    if (updated) renderRevision(updated, index, accepted);
                });
                if (index === focusedIndex && accepted === focusedChoice) focusTarget = button;
                actions.append(button);
            }
            card.append(actions);
            review.append(card);
        });

        const downloads = revisionElement("div", "", "revision-actions");
        for (const format of ["txt", "docx", "pdf"]) {
            const button = revisionButton(`Download .${format}`);
            button.addEventListener("click", async () => {
                const file = await runRevisionAction(
                    () => api.exportRevision(revision.id, format),
                    "Preparing download...",
                );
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
        review.append(downloads);
        focusTarget?.focus();
    }

    generate.addEventListener("click", async () => {
        const revision = await runRevisionAction(
            () => api.createRevision(analysisId),
            "Generating rewrite suggestions...",
            "Rewrite suggestions are ready.",
            "Suggestions are unavailable right now. Your ATS score is still valid. Try again.",
        );
        if (revision) {
            generate.remove();
            disclosure.remove();
            renderRevision(revision);
        }
    });

    panel.append(disclosure, generate, status, review);
    return panel;
}
