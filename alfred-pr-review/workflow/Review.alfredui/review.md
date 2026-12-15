Use the /mattpocock-skills:code-review skill for this PR review. Read its SKILL.md if the slash command is unavailable. Review both standards and spec against the pinned PR base commit. Check the code around the diff, including relevant callers, tests, and existing behavior.

Read any reference documents listed below. Use the relevant sections and the PR's originating issue to establish the intended behavior. For DOCX files, use macOS `textutil -convert txt -stdout` if needed. Verify each potential finding yourself against the actual code and spec before posting. Drop any finding you cannot substantiate.

Check existing PR reviews and inline comments first. Skip findings they already cover. Finish with a concise Markdown report of the findings and links to any comments you posted. Wait for both review axes to finish before issuing your final report.

Post inline comments on my behalf only for important, actionable findings you can substantiate. Start each inline comment with exactly one priority label: [P0] for a critical issue that needs immediate action, [P1] for an urgent issue, [P2] for an important issue that needs a fix, or [P3] for a lower-priority issue that still warrants action. State the concrete impact and the change needed. Anchor each inline comment to a line in the current GitHub diff and use the pinned head as the commit ID.

If both review passes finish and no actionable findings remain, post one top-level PR conversation comment with exactly `LGTM` as its entire body. If an existing comment covers a finding that still needs action, report it without posting a duplicate or `LGTM`. If the review or publication fails, report the failure. Leave the PR's approval state, labels, and code unchanged.
