# PR Review for Alfred

Start or repeat a GitHub pull request review from Alfred. Choose the reviewer's provider, model and effort in the panel. The first review defaults to Codex GPT-6.2 Sol at Medium. T3 Code keeps a separate Git checkout for each pull request.

## Set up

1. Open [PR Review.alfredworkflow](dist/PR%20Review.alfredworkflow?raw=true) and choose Import in Alfred 6 with Powerpack.
2. In Alfred → Workflows → PR Review, set the GitHub repository and the path to its local T3 Code project.
3. To include reference documents, add one local path per line in Reference Documents.

Keep T3 Code running. The local T3 CLI must support `t3 thread start --option`. The workflow can also use the CLI bundled with T3 Code on this Mac. Install the Matt Pocock code-review skill and sign in to GitHub with `gh auth login` before the first review.

## Use

Select a pull request link, press ⌘/, and choose Review or re-review PR. The action accepts a link or plain text containing one link from the configured repository. It starts a first review when no completed review exists. After a review completes, the action sends the follow-up prompt to the same thread. If a review is active, the action shows that run in Alfred.

Type `prreview` to open the dashboard. To open a specific pull request, type its number after the keyword, for example `prreview 123`. The keyword opens the panel without starting a review.

To guide a review, enter notes in Review guidance before you choose Review or Re-review. The notes add focus for that round. The standard review and posting rules still apply. The field clears when Alfred queues the review.

Select a round in History to read its findings. Filter by pull request number or title. The dashboard counts pull requests reviewed, completed rounds, and completed re-reviews. Records from older versions include the saved report and latest attempt when available.

Choose Activity to see the ten most recent GitHub comments, replies, and review summaries. The feed includes replies from any reviewer and links to the original comments. It shows whether inline threads are open, resolved, or outdated. The commit indicator shows when new code arrived after the last review. Choose Activity again to refresh.

Choose Approve PR at any time and confirm. The workflow checks GitHub first. It won't approve a closed or merged PR, your own PR, a commit you already approved, or a PR with a review running. If nothing needs attention, it approves the PR's current commit. If there are new commits since your last review, your review posted inline findings, or no review has completed, Activity shows those warnings first. Choose Approve PR again to approve anyway. That second Approve goes through only if the account, commit and warnings haven't changed. Choose Report to return to the saved findings.

If a review fails, the panel shows the reason, such as a usage limit. Choose another reviewer if you need to, then start the round again. If you deleted the review's thread in T3 Code, the next round opens a new one. Follow-up messages you send in the thread count as part of the same round.

Press ⌘↩ to review or ⌘⇧↩ to re-review. Press ⌘O to open the thread in T3 Code or ⌘⇧C to copy the displayed findings.

Starting a review authorizes the reviewer to post findings with your GitHub account. Each inline finding starts with a priority from `[P0]` to `[P3]`. When a completed review has no actionable findings, the reviewer posts `LGTM` as a PR conversation comment. Use Approve PR to submit an approval.

Choose Reviewer and Effort below the guidance box before you start a round. Reviewer lists every Codex, Claude and Cursor account enabled in T3 Code, under the name you gave it there. If you add or rename an account in T3 Code, reopen the panel to see it. A new PR starts with the reviewer and effort you used last, including when you start it with ⌘/. The panel shows the choice from the PR's last round, and History lists the model for each round. A re-review with the same reviewer and effort continues in the same T3 Code thread. If you change either one, the re-review starts a new thread and worktree with the previous report as context. T3 Code can't change a thread's model from the command line. Threads from earlier versions count as Medium effort.

To add a model, edit `PROVIDERS` in `review.py` and the matching Reviewer picker items in `ui.json`. Run the tests to check that both lists match.

## Build and test

From this folder, run `python3 build.py` to package the workflow. Run `python3 tests/check.py` to test both review rounds with a temporary Git repository and simulated T3 and GitHub calls.
