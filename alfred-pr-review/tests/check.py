"""Exercise the two review rounds with real Git and simulated GitHub and T3."""
import importlib.util
import json
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "workflow/Review.alfredui/review.py"
sys.path.insert(0, str(SOURCE.parent))
spec = importlib.util.spec_from_file_location("review", SOURCE)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)
review.MODELS = review.load_models(Path("/nonexistent"))  # Ignore the accounts on this Mac.


def check_accounts():
    with tempfile.TemporaryDirectory() as directory:
        settings = Path(directory) / "settings.json"
        settings.write_text(json.dumps({"providerInstances": {
            "cursor": {"driver": "cursor", "enabled": False},
            "claudeAgent_2": {"driver": "claudeAgent", "displayName": "Claude Work", "enabled": True},
            "claudeAgent_3": {"driver": "claudeAgent", "displayName": "Claude Off", "enabled": False},
            "claudeAgent": {"driver": "claudeAgent"},
            "other": {"driver": "unsupported"},
        }}))
        work = "claudeAgent_2/claude-opus-5-5"
        with patch.multiple(review, MODELS=review.load_models(settings), DATA=Path(directory) / "state"):
            assert {model["provider"] for model in review.MODELS.values()} == {"codex", "claudeAgent", "claudeAgent_2"}
            items = review.picker_items()
            assert {"text": "Claude Work · Claude Opus 5.5", "value": work} in items
            assert [item.get("type") for item in items].count("separator") == 2
            choice = review.make_choice(work, "high")
            # A PR without rounds starts from the last reviewer used; earlier PRs keep their own.
            assert review.starting_choice({}) == review.DEFAULT_CHOICE
            def saved(choice, day):
                return {"choice": choice, "rounds": [{"id": "a" * 32, "kind": "review", "status": "completed",
                                                      "head": "a" * 40, "choice": choice, "started": day}]}
            codex = saved(review.DEFAULT_CHOICE, "2026-01-01T00:00:00+00:00")
            review.save_record("2", saved(choice, "2026-01-02T00:00:00+00:00"))
            review.save_record("1", codex)
            assert review.starting_choice({}) == choice
            assert review.starting_choice(codex) == review.DEFAULT_CHOICE
            assert review.starting_choice({"head": "a" * 40, "status": "completed"}) == review.DEFAULT_CHOICE
            # An account turned off in T3 is skipped, and starting with it fails clearly.
            with patch.object(review, "MODELS", review.load_models(Path("/nonexistent"))):
                assert review.starting_choice({}) == review.DEFAULT_CHOICE
                try:
                    review.make_choice(work, "high")
                except review.ReviewError as error:
                    assert "not enabled in T3" in str(error)
                else:
                    raise AssertionError(work)
    print("T3 accounts passed, including a second account for one provider and the last-used default.")


def check():
    info = plistlib.loads((SOURCE.parents[1] / "info.plist").read_bytes())
    objects = {obj["uid"]: obj for obj in info["objects"]}
    assert not any(obj["type"].endswith(".hotkey") for obj in objects.values())
    keyword = next(obj for obj in objects.values() if obj["type"].endswith(".keyword"))
    assert keyword["config"]["keyword"] == "prreview" and keyword["config"]["argumenttype"] == 1
    trigger = next(obj for obj in objects.values() if obj["type"].endswith(".universalaction"))
    assert trigger["config"]["acceptsurls"] and trigger["config"]["acceptstext"]
    selection = objects[info["connections"][trigger["uid"]][0]["destinationuid"]]
    assert selection["config"]["variables"] == {"review_selection": "{query}"}
    panel = objects[info["connections"][selection["uid"]][0]["destinationuid"]]
    assert panel["type"].endswith(".alfredui")
    for obj in objects.values():
        if obj["type"].endswith(".external"):
            assert info["connections"][obj["uid"]][0]["destinationuid"] == panel["uid"]
    config = {item["variable"]: item for item in info["userconfigurationconfig"]}
    for name in ("review", "rereview"):
        assert config[f"{name}_prompt"]["config"]["default"] == SOURCE.with_name(f"{name}.md").read_text().strip()
    assert config["review_latest_documents"]["config"]["default"] is True
    ui = json.loads(SOURCE.with_name("ui.json").read_text())
    for name in ("review_prompt", "rereview_prompt", "review_latest_documents", "review_documents"):
        assert ui["variablesconfig"][name]["scriptenv"]
    assert ui["variablesconfig"]["review_selection"]["src"] == "variable"
    assert ui["variablesconfig"]["keyword_pr"]["src"] == "args[0]"

    def component(node, id):
        if node.get("id") == id:
            return node
        return next(filter(None, (component(child, id) for child in node.get("components", []))), None)

    pickers = {id: component(ui["window"]["root"], id) for id in ("reviewer", "effort")}
    assert {item["value"] for item in pickers["reviewer"]["items"] if "value" in item} == set(review.MODELS)
    assert [item["value"] for item in pickers["effort"]["items"]] == list(review.EFFORTS)
    assert pickers["reviewer"]["selected"] == review.DEFAULT_CHOICE["reviewer"]
    assert pickers["effort"]["selected"] == review.DEFAULT_CHOICE["effort"]
    for action in ("review", "rereview"):
        assert ui["variables"][f"{action}_action"][-1]["args"] == [
            action, "{value:pr.text}", "{value:guidance.text}",
            "{value:reviewer.selected.value}", "{value:effort.selected.value}"]
    assert review.make_choice("", "") == review.DEFAULT_CHOICE
    assert review.make_choice("cursor/composer-2.5", "high") == {"reviewer": "cursor/composer-2.5", "effort": ""}
    for reviewer, effort in (("cursor/grok-4.7", "max"), ("codex/unknown", "low"), ("codex/gpt-6.2-sol", "ultra")):
        try:
            review.make_choice(reviewer, effort)
        except review.ReviewError:
            continue
        raise AssertionError((reviewer, effort))
    assert any(event["triggers"] == "launched" and
               event["action"]["args"] == ["auto", "{var:review_selection}"]
               for event in ui["window"]["root"]["events"])

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        remote, repo, worktree = (root / name for name in ("remote", "repo", "worktree"))
        remote.mkdir()

        def git(path, *args):
            return subprocess.check_output(
                ["git", "-C", str(path), *args], text=True, stderr=subprocess.DEVNULL
            ).strip()

        def commit(branch, content):
            if git(remote, "symbolic-ref", "--short", "HEAD") != branch:
                git(remote, "switch", branch)
            (remote / "code").write_text(content)
            git(remote, "add", "code")
            git(remote, "commit", "-m", content)
            return git(remote, "rev-parse", "HEAD")

        git(remote, "init", "-b", "main")
        git(remote, "config", "user.email", "test@example.invalid")
        git(remote, "config", "user.name", "Workflow test")
        git(remote, "config", "commit.gpgsign", "false")
        base = commit("main", "base")
        git(remote, "branch", "pr")
        head = commit("pr", "first")
        git(root, "clone", "-b", "main", str(remote), str(repo))

        refs = [root / "context.html", root / "context.docx", root / "SKILL.md"]
        for ref in refs:
            ref.touch()
        run_id = "run-1"
        sent = []
        starts = []
        expected = {"provider": "codex", "model": "gpt-6.2-sol", "option": "reasoningEffort=medium"}
        thread = {
            "providerInstanceId": "codex", "model": "gpt-6.2-sol",
            "worktreePath": "", "link": "t3-thread://v2/environment/thread",
            "status": "running", "activeRunId": run_id, "latestRunId": run_id,
        }

        def mock_command(*args, **kwargs):
            assert args[:3] == ("gh", "pr", "view"), args
            return json.dumps({"headRefOid": head, "baseRefOid": base, "state": "OPEN", "title": "Fix review target"})

        def mock_git(path, *args):
            if args == ("remote", "get-url", "origin"):
                return "git@github.com:example/repo.git"
            try:
                return git(path, *args)
            except subprocess.CalledProcessError as error:
                raise review.ReviewError(str(error)) from error

        def mock_t3(action, *args, stdin=None):
            if action == "show":
                assert args[0] == "thread"
                if thread.get("deleted"):
                    raise review.ReviewError("Thread thread is no longer available. Thread ids belong to one environment")
                return {"thread": thread, "error": thread.get("error"), "messages": [
                    {"role": "assistant", "runId": run_id, "text": f"Findings for {run_id}"},
                ]}
            sent.append(stdin)
            if action == "start":
                starts.append(args)
                assert args[args.index("--provider") + 1] == expected["provider"]
                assert args[args.index("--model") + 1] == expected["model"]
                assert args[args.index("--option") + 1] == expected["option"]
                assert args[args.index("--worktree") + 1] == head
                path = root / f"worktree-{len(starts)}"
                git(repo, "worktree", "add", "-b", args[args.index("--branch") + 1], str(path), head)
                thread.update(providerInstanceId=expected["provider"], model=expected["model"], worktreePath=str(path))
            else:
                assert action == "send" and args[0] == "thread"
                assert git(thread["worktreePath"], "rev-parse", "HEAD") == head
            return {"threadId": "thread", "runId": run_id, "link": thread["link"]}

        with patch.multiple(review, REPO="example/repo", PROJECT=repo, DATA=root / "state", REFERENCES=refs[:2], SKILL=refs[2],
                            command=mock_command, git=mock_git, t3=mock_t3):
            url = "https://github.com/example/repo/pull/42"
            selection = f"[Pull request]({url}#discussion)"
            assert review.number(f"{url}#discussion") == "42"
            assert not review.number("https://github.com/example/other/pull/42")
            assert review.main("auto", "") == {}
            assert review.main("auto", "#42")["update"]["ids"]["status"]["text"]
            assert review.main("auto", "https://github.com/example/other/pull/42")["update"]["ids"]["status"]["text"]
            assert review.main("auto", f"{url} {url}0")["update"]["ids"]["status"]["text"]
            assert not sent
            assert review.main("init", "", "42")["update"]["ids"]["pr"]["text"] == "42"
            assert not sent
            assert not review.main("select", "#42")["update"]["ids"]["rereview"]["enabled"]
            assert review.main("init", url)["update"]["ids"]["pr"]["text"] == "42"
            default_prompt = review.make_prompt("review", url, {"baseRefOid": base, "headRefOid": head}, {}, " \n")
            assert "Optional guidance for this round" not in default_prompt
            with patch.dict(review.os.environ, review_prompt="Custom review steps for [P9]."):
                custom = review.make_prompt("review", url, {"baseRefOid": base, "headRefOid": head}, {})
                assert "Custom review steps" in custom and "[P0]" not in custom and head in custom
                assert "Custom" not in review.make_prompt("rereview", url, {"baseRefOid": base, "headRefOid": head}, {})
            with patch.dict(review.os.environ, review_prompt=" "):
                assert review.make_prompt("review", url, {"baseRefOid": base, "headRefOid": head}, {}) == default_prompt
            docs = root / "docs"
            docs.mkdir()
            for name in ("Spec-v3-9-DRAFT.html", "Spec-v3-11-DRAFT.html", "Spec-v3-10.html", "Spec-v4-0-DRAFT.docx",
                         "Other-v9-0-DRAFT.html", "Notes.html"):
                (docs / name).touch()
            assert review.newest_version(docs / "Spec-v3-9-DRAFT.html").name == "Spec-v3-11-DRAFT.html"
            assert review.newest_version(docs / "Notes.html").name == "Notes.html"
            assert review.newest_version(docs / "Spec-v4-0-DRAFT.docx").name == "Spec-v4-0-DRAFT.docx"
            first_guidance = 'Focus on the queue changes.\nCheck when "needs_review" is set.'
            submitted = review.main("review", "#42", guidance=first_guidance)
            assert submitted["pulse"]["interval"] == 2
            assert submitted["update"]["ids"]["guidance"]["text"] == ""
            assert review.main("auto", selection)["pulse"]["interval"] == 2
            assert len(sent) == 1
            assert all(str(ref) in sent[0] for ref in refs)
            assert first_guidance in sent[0]
            assert review.main("review", "#42")["update"]["ids"]["status"]["text"].startswith("A review")
            first_head = head
            thread.update(status="completed", activeRunId=None, pendingBackgroundTasks=[{"awaited": True}])
            assert review.main("poll", "42")["pulse"]["interval"] == 2
            run_id = "run-1-final"
            thread.update(latestRunId=run_id, pendingBackgroundTasks=[])
            assert review.main("poll", "42")["variables"]["report"] == "Findings for run-1-final"
            assert review.read_record("42")["reviewed_head"] == first_head
            head = commit("pr", "updated")
            run_id = "run-2"
            worktree = Path(thread["worktreePath"])
            assert review.main("select", "#42")["update"]["ids"]["reviewer"]["selected"] == "codex/gpt-6.2-sol"
            (worktree / "untracked").touch()
            second_guidance = "Recheck only the case where both workers are waiting."
            result = review.main("rereview", "42", guidance=second_guidance)
            assert "local changes" in result["update"]["ids"]["status"]["text"]
            assert "text" not in result["update"]["ids"]["guidance"]
            assert len(sent) == 1
            (worktree / "untracked").unlink()
            # A local commit is refused. A checkout that only moved along the PR is accepted.
            git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                "commit", "--allow-empty", "-m", "local")
            assert "local changes" in review.main("rereview", "42")["update"]["ids"]["status"]["text"]
            git(worktree, "reset", "--hard", first_head)
            review.save_record("42", {**review.read_record("42"), "checkout_head": "0" * 40})
            assert review.main("rereview", "42", guidance=second_guidance)["pulse"]["interval"] == 2
            assert f"Last completed review head: {first_head}" in sent[-1]
            assert "Re-review this PR" in sent[-1]
            assert "Findings for run-1-final" in sent[-1]
            assert second_guidance in sent[-1] and first_guidance not in sent[-1]
            thread.update(status="completed", latestRunId=run_id)
            assert review.main("poll", "42")["variables"]["report"] == "Findings for run-2"
            assert review.read_record("42")["thread"] == "thread"
            assert review.read_record("42")["reviewed_head"] == head
            assert git(repo, "rev-parse", "HEAD") == base
            assert len(starts) == 1

            # A different reviewer starts a new thread that carries the previous report.
            run_id = "run-3"
            expected.update(provider="claudeAgent", model="claude-opus-5-5", option="effort=high")
            third = review.main("rereview", "42", choice=("claudeAgent/claude-opus-5-5", "high"))
            assert third["pulse"]["interval"] == 2 and len(starts) == 2
            assert "Findings for run-2" in sent[-1] and "new thread without the earlier conversation" in sent[-1]
            assert "repo PR #42 re-review" in starts[-1]
            record = review.read_record("42")
            assert record["choice"] == {"reviewer": "claudeAgent/claude-opus-5-5", "effort": "high"}
            assert record["rounds"][-1]["choice"] == record["choice"]
            assert record["branch"] in starts[-1]
            assert review.main("init", "", "42")["update"]["ids"]["reviewer"]["selected"] == "claudeAgent/claude-opus-5-5"
            thread.update(status="completed", latestRunId=run_id)
            assert review.main("poll", "42")["variables"]["report"] == "Findings for run-3"
            assert review.main("select", "42")["update"]["ids"]["status"]["colour"] == "systemGreenColor"
            assert len(sent) == 3
            sent.pop()

            dashboard = review.main("init", "")
            fields = dashboard["update"]["ids"]
            assert fields["detailTitle"]["text"] == "PR #42 · Fix review target"
            rows = fields["history"]["data"]["src"]
            assert [row["historyTitle.text"] for row in rows] == ["#42    Re-review"] * 2 + ["#42    Review"]
            assert "Claude Opus 5.5" in rows[0]["historyMeta.text"]
            assert fields["countPrs"]["text"] == "1"
            assert fields["countRounds"]["text"] == "3"
            assert fields["countRereviews"]["text"] == "2"
            previous = review.main("history", rows[2]["uid"], rows[0]["uid"])
            assert previous["variables"]["report"] == "Findings for run-1-final"
            assert review.main("history", rows[0]["uid"], rows[0]["uid"]) == {}
            assert len(sent) == 2
            for prompt in sent:
                assert all(f"[P{level}]" in prompt for level in range(4))
                assert "top-level PR conversation comment with exactly `LGTM` as its entire body" in prompt

            # A failed first review shows the reason. After its thread is deleted, Review starts a new one.
            def stuck(pr):
                review.save_record(pr, {"thread": "thread", "run": "run-1", "head": head, "status": "preparing",
                                        "branch": "alfred-review/pr-44-old", "choice": record["choice"],
                                        "link": thread["link"], "rounds": [{
                                            "id": "b" * 32, "kind": "review", "head": head, "status": "preparing",
                                            "started": "2020-01-01T00:00:00+00:00", "choice": record["choice"]}]})
            saved_thread = dict(thread)
            stuck("44")
            thread.update(status="failed", error={"message": "You've hit your 5-hour limit"})
            fields = review.main("poll", "44")["update"]["ids"]
            assert "5-hour limit" in fields["findings"]["text"] and fields["review"]["enabled"]
            for state in ("failed", "preparing"):
                stuck("44")
                thread.update(deleted=True)
                if state == "preparing":
                    view = review.main("poll", "44")
                    fields = view["update"]["ids"]
                    assert fields["review"]["enabled"] and fields["reviewer"]["enabled"] and not fields["open"]["enabled"]
                    assert "deleted" in fields["findings"]["text"] and view["pulse"]["interval"] == 0
                else:
                    review.save_record("44", {**review.read_record("44"), "status": "failed"})
                count = len(starts)
                view = review.main("review", "44", choice=("claudeAgent/claude-opus-5-5", "high"))
                assert view["pulse"]["interval"] == 2 and len(starts) == count + 1
                assert "new thread without the earlier conversation" in sent.pop()
            # Other T3 errors keep the round in progress.
            stuck("44")
            with patch.object(review, "t3", side_effect=review.ReviewError("T3 is not running")):
                assert "not running" in review.main("poll", "44")["update"]["ids"]["status"]["text"]
            assert review.read_record("44")["status"] == "preparing"
            # A follow-up sent in T3 finishes the round instead of locking the PR.
            thread.clear()
            thread.update(saved_thread, status="completed", activeRunId=None, latestRunId="run-5")
            run_id = "run-5"
            view = review.main("poll", "44")
            assert view["variables"]["report"] == "Findings for run-5" and view["update"]["ids"]["rereview"]["enabled"]
            (review.DATA / "44.json").unlink()

            review.save_record("43", {"status": "interrupted", "reviewed_head": first_head,
                                      "head": head, "findings": "Older saved report"})
            legacy = review.main("history", "43:saved")
            assert legacy["variables"]["report"] == "Older saved report"
            fields = review.history_fields("")
            assert fields["countPrs"]["text"] == "2" and fields["countRounds"]["text"] == "4"
            assert fields["countRereviews"]["text"] == "2"
            assert len(fields["history"]["data"]["src"]) == 5
    print("Keyword, review history, and both review rounds passed, including a reviewer switch that starts a new thread.")


def check_activity():
    head = "a" * 40
    viewer = {"login": "reviewer"}
    contributor = {"login": "contributor"}
    url = "https://github.com/example/repo/pull/42"

    def comment(id, author, message, created="2026-01-02T09:00:00Z"):
        return {"url": f"{url}#discussion_r{id}", "author": author, "bodyText": message, "createdAt": created}

    def thread(root, replies=(), *, resolved=False, outdated=False):
        return {"path": "example.py", "isResolved": resolved, "isOutdated": outdated,
                "first": {"nodes": [root], "totalCount": len(replies) + 1},
                "recent": {"nodes": [root, *replies]}}

    threads = [thread(comment(1, viewer, "Return the empty result"), [comment(2, contributor, "Updated this")]),
               thread(comment(3, viewer, "Resolve this"), resolved=True),
               thread(comment(4, viewer, "Old line"), outdated=True),
               thread(comment(5, contributor, "Another inline comment"),
                      [comment(8, viewer, "Reply on another review", "2026-01-02T10:00:00Z")])]
    pull = {"title": "Example change", "state": "OPEN", "headRefOid": head, "viewerDidAuthor": False,
            "reviewDecision": "REVIEW_REQUIRED", "reviews": {"nodes": []},
            "reviewMessages": {"nodes": [{"url": f"{url}#pullrequestreview-99", "author": contributor,
                                           "bodyText": "Submitted a review summary", "submittedAt": "2026-01-02T11:00:00Z"}]},
            "comments": {"totalCount": 1, "nodes": [comment(6, contributor, "New tests are ready")]},
            "reviewThreads": {"totalCount": len(threads), "pageInfo": {"hasNextPage": False}, "nodes": []}}
    posts = []

    def mock_command(*args, **kwargs):
        if args[4] == "graphql":
            pull["reviewThreads"].update(totalCount=len(threads), nodes=threads)
            return json.dumps([{"data": {"viewer": viewer, "repository": {"pullRequest": pull}}}])
        assert args[4:10] == ("--method", "POST", "repos/example/repo/pulls/42/reviews", "-f", "event=APPROVE", "-f")
        assert args[10] == f"commit_id={head}"
        posts.append(args)
        pull["reviews"]["nodes"].append({"author": viewer, "state": "APPROVED", "commit": {"oid": head}})
        return json.dumps({"state": "APPROVED", "commit_id": head, "html_url": f"{url}#pullrequestreview-1"})

    with tempfile.TemporaryDirectory() as directory, patch.multiple(review, REPO="example/repo", DATA=Path(directory),
                                                                     command=mock_command):
        review.save_record("42", {"status": "completed", "reviewed_head": head, "rounds": [
            {"id": "saved", "kind": "review", "status": "completed", "head": head,
             "started": "2026-01-03T09:00:00+00:00", "findings": "No new findings."},
        ]})

        def view(action="activity", token=""):
            result = review.main(action, "42", "42:saved", token)
            return result["update"]["ids"], result["variables"]

        fields, variables = view()
        report = fields["findings"]["text"]
        assert "1 open · 1 resolved · 1 outdated" in report and "Updated this" in report
        assert "New tests are ready" in report and "Another inline comment" in report
        assert "Reply on another review" in report and "Submitted a review summary" in report
        assert report.index("Submitted a review summary") < report.index("No inline findings posted by you")
        assert "No inline findings posted by you" in report and fields["approve"]["enabled"]
        assert fields["status"]["text"] == "Ready to approve as @reviewer"
        token = variables["approval_token"]
        assert token.startswith(f"reviewer:{head}:") and not posts
        assert head[:8] in variables["approval_note"]

        # Approve is available from the Report view whenever a PR is selected.
        assert review.main("select", "42")["update"]["ids"]["approve"]["enabled"]

        # A token from before the commit moved is refused; the new commit shows as a warning.
        pull["headRefOid"] = "b" * 40
        fields, variables = view("approve", token)
        assert "Something changed" in fields["findings"]["text"] and not posts
        assert "New commits since your last review" in fields["findings"]["text"]
        assert fields["approve"]["enabled"] and fields["status"]["colour"] == "systemOrangeColor"
        # One click from Report stops at the warning, without approving.
        fields, variables = view("approve")
        assert "Check before approving" in fields["findings"]["text"] and not posts
        pull["headRefOid"] = head

        # Posted findings are a warning, not a block, and a stale token can't skip them.
        threads.append(thread(comment(7, viewer, "New finding", "2026-01-03T09:00:01Z")))
        fields, variables = view("approve", token)
        assert "Something changed" in fields["findings"]["text"] and not posts
        assert "posted 1 inline finding" in fields["findings"]["text"]
        warned = variables["approval_token"]
        threads.pop()

        pull["viewerDidAuthor"] = True
        fields, _ = view("approve", token)
        assert not fields["approve"]["enabled"] and "your own PR" in fields["status"]["text"]
        pull["viewerDidAuthor"] = False
        pull["state"] = "MERGED"
        fields, _ = view("approve", token)
        assert not fields["approve"]["enabled"] and "merged" in fields["status"]["text"]
        pull["state"] = "OPEN"
        assert not posts

        # With no warnings, one Approve from the Report view submits after the confirmation.
        fields, _ = view("approve")
        assert "Approved on GitHub" in fields["findings"]["text"] and not fields["approve"]["enabled"]
        assert len(posts) == 1 and fields["status"]["text"].startswith("Approved")
        fields, _ = view("approve", token)
        assert not fields["approve"]["enabled"] and "already approved" in fields["status"]["text"]
        assert len(posts) == 1

        # A second Approve after seeing the warnings goes through.
        pull["reviews"]["nodes"].clear()
        threads.append(thread(comment(7, viewer, "New finding", "2026-01-03T09:00:01Z")))
        fields, variables = view("activity")
        assert variables["approval_token"] == warned and "posted 1 inline finding" in variables["approval_note"]
        fields, _ = view("approve", warned)
        assert "Approved on GitHub" in fields["findings"]["text"] and len(posts) == 2
        threads.pop()
        threads.clear()
        pull["comments"] = {"totalCount": 0, "nodes": []}
        pull["reviewMessages"]["nodes"] = []
        assert "No inline or discussion comments on this PR" in view()[0]["findings"]["text"]
        pull["reviewThreads"]["pageInfo"]["hasNextPage"] = True
        assert "GitHub activity unavailable" in view()[0]["findings"]["text"]
        assert not view("approve", token)[0]["approve"]["enabled"] and len(posts) == 2
    print("Activity and approval passed. Warnings need a second look; closed, own and repeat approvals are blocked.")


if __name__ == "__main__":
    check_accounts()
    check()
    check_activity()
