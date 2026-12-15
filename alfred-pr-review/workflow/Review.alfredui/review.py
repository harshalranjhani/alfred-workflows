#!/usr/bin/python3
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import github_activity

HERE = Path(__file__).resolve().parent
HOME = Path.home()
REPO = os.environ.get("review_repository", "").strip()
REPO_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
PROJECT = Path(os.environ.get("review_project", "").strip()).expanduser()
WORKFLOW_DATA = Path(os.environ.get("alfred_workflow_data") or
                     HOME / "Library/Application Support/Alfred/Workflow Data/local.harshal.trellis-pr-review")
DATA = WORKFLOW_DATA / (REPO.lower().replace("/", "_") if REPO_SLUG.fullmatch(REPO) else "unconfigured")
DOCUMENTS = tuple(Path(line.strip()).expanduser() for line in
                  os.environ.get("review_documents", "").splitlines() if line.strip())
LATEST_DOCUMENTS = os.environ.get("review_latest_documents", "1") != "0"
VERSIONED = re.compile(r"(?P<stem>.+-v)(?P<version>[0-9]+(?:[-.][0-9]+)*)(?P<tail>(?:-[A-Za-z][A-Za-z0-9-]*)?)(?P<ext>\.[A-Za-z0-9]+)")


def newest_version(path):
    """The newest file in the same folder that differs only by its -vX-Y version, such as -v3-11-DRAFT."""
    match = VERSIONED.fullmatch(path.name)
    if not match or not path.parent.is_dir():
        return path
    best, best_version = path, None
    for candidate in path.parent.iterdir():
        other = VERSIONED.fullmatch(candidate.name)
        if other and candidate.is_file() and other["stem"] == match["stem"] and other["ext"] == match["ext"]:
            version = tuple(int(part) for part in re.split(r"[-.]", other["version"]))
            if best_version is None or version > best_version or (version == best_version and candidate == path):
                best, best_version = candidate, version
    return best


REFERENCES = tuple(newest_version(path) if LATEST_DOCUMENTS else path for path in DOCUMENTS)
SKILL = (HOME / ".codex/plugins/cache/mattpocock/mattpocock-skills/1.3.2"
         / "skills/engineering/code-review/SKILL.md")
EFFORTS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "XHigh", "max": "Max"}
FULL = tuple(EFFORTS)
T3_SETTINGS = HOME / ".t3/userdata/settings.json"
# T3 driver (also its built-in account's ID), display name, and models: (id, label, effort option id, supported efforts).
PROVIDERS = (
    ("codex", "Codex", (
        ("gpt-6.2-sol", "GPT-6.2 Sol", "reasoningEffort", FULL),
        ("gpt-6.2-astra", "GPT-6.2 Astra", "reasoningEffort", FULL),
        ("gpt-6.1-terra", "GPT-6.1 Terra", "reasoningEffort", FULL),
        ("gpt-6.1-sol", "GPT-6.1 Sol", "reasoningEffort", FULL),
        ("gpt-6-astra", "GPT-6 Astra", "reasoningEffort", FULL),
        ("gpt-6-luna", "GPT-6 Luna", "reasoningEffort", FULL),
    )),
    ("claudeAgent", "Claude", (
        ("claude-opus-5-5", "Claude Opus 5.5", "effort", FULL),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", "effort", FULL),
        ("claude-fable-5-2", "Claude Fable 5.2", "effort", FULL),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "effort", FULL),
    )),
    ("cursor", "Grok Build", (
        ("grok-4.7", "Grok 4.7", "reasoning_effort", FULL[:4]),
        ("gemini-4-neon", "Gemini 4 Neon", "reasoning_effort", FULL[:4]),
        ("claude-opus-5-5", "Claude Opus 5.5", "effort", FULL),
        ("composer-2.5", "Composer 2.5", "", ()),
    )),
)


def load_models(settings=T3_SETTINGS):
    """List the models for every enabled T3 account, including extra accounts for one provider."""
    try:
        instances = json.loads(settings.read_text()).get("providerInstances") or {}
    except (OSError, ValueError, AttributeError):
        instances = {}
    models = {}
    for driver, name, catalog in PROVIDERS:
        accounts = {driver: {}}
        accounts.update((id, item) for id, item in instances.items() if item.get("driver") == driver)
        for account, item in accounts.items():
            if item.get("enabled") is False:
                continue
            for model, label, option, efforts in catalog:
                models[f"{account}/{model}"] = {
                    "provider": account, "model": model, "label": f"{item.get('displayName') or name} · {label}",
                    "option": option, "efforts": efforts}
    return models


def picker_items():
    items = []
    previous = ""
    for value, model in MODELS.items():
        if previous and model["provider"] != previous:
            items.append({"type": "separator"})
        previous = model["provider"]
        items.append({"text": model["label"], "value": value})
    return items


MODELS = load_models()
DEFAULT_CHOICE = {"reviewer": "codex/gpt-6.2-sol", "effort": "medium"}
BUSY = {"preparing", "queued", "starting", "running", "waiting", "submitted", "following"}
ROUND_LABELS = {"review": "Review", "rereview": "Re-review", "saved": "Saved review"}
STATUS_LABELS = {"waiting": "Needs input", "completed": "Complete", "failed": "Failed",
                 "interrupted": "Stopped", "cancelled": "Cancelled", "rolled_back": "Rolled back",
                 "no_result": "No report", "missing": "Thread deleted in T3"}
PR_URL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/"
                    r"([1-9][0-9]*)(?:[/?#][^\s<>()\[\]]*)?(?=$|[\s<>()\[\]])", re.IGNORECASE)

os.environ["PATH"] = os.pathsep.join((str(HOME / ".local/bin"), "/opt/homebrew/bin",
                                      "/usr/local/bin", os.environ.get("PATH", "/usr/bin:/bin")))


class ReviewError(Exception):
    pass


class MissingThread(ReviewError):
    """The review's T3 thread was deleted."""


def make_choice(reviewer, effort):
    """Validate the Reviewer and Effort pickers and return the saved choice."""
    reviewer = reviewer.strip() or DEFAULT_CHOICE["reviewer"]
    effort = effort.strip() or DEFAULT_CHOICE["effort"]
    model = MODELS.get(reviewer)
    if not model:
        raise ReviewError("That reviewer is not enabled in T3. Choose another one from the list.")
    if effort not in EFFORTS:
        raise ReviewError("Choose an effort level from the list.")
    if not model["efforts"]:
        effort = ""
    elif effort not in model["efforts"]:
        raise ReviewError(f"{model['label']} supports effort up to {EFFORTS[model['efforts'][-1]]}.")
    return {"reviewer": reviewer, "effort": effort}


def choice_label(choice):
    model = MODELS.get((choice or {}).get("reviewer", ""))
    if not model:
        return ""
    effort = EFFORTS.get(choice.get("effort", ""), "")
    return " · ".join(part for part in (model["label"], effort) if part)


def thread_choice(record, thread):
    """The model a review thread runs, including threads from versions without the picker."""
    if record.get("choice"):
        return record["choice"]
    reviewer = f"{thread['providerInstanceId']}/{thread['model']}"
    return {"reviewer": reviewer, "effort": "medium"} if reviewer in MODELS else {}


def starting_choice(record):
    """The PR's own reviewer, or the last one you used when the PR has no rounds yet."""
    candidates = [record.get("choice")]
    if not rounds(record):
        used = [(entry.get("started", ""), entry["choice"]) for _, saved in saved_records().values()
                for entry in rounds(saved) if entry.get("choice")]
        candidates += [choice for _, choice in sorted(used, key=lambda item: item[0], reverse=True)]
    return next((choice for choice in candidates if choice and choice["reviewer"] in MODELS), DEFAULT_CHOICE)


def command(*args, timeout=25, stdin=None, env=None):
    result = subprocess.run(args, input=stdin, text=True, capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        error = (result.stderr.strip() or result.stdout.strip() or "Command failed.").splitlines()
        raise ReviewError(error[-1][:500])
    return result.stdout


def t3(*args, stdin=None):
    exe = shutil.which("t3") or shutil.which("t3", path=str(HOME / "bin"))
    if exe:
        return json.loads(command(exe, "thread", *args, "--json", stdin=stdin))

    # Alfred can also use the CLI shipped in the running Nightly app.
    for name in ("T3 Code (Nightly)", "T3 Code"):
        contents = Path(f"/Applications/{name}.app/Contents")
        executable = contents / "MacOS" / name
        if executable.is_file():
            entry = contents / "Resources/app.asar/apps/server/dist/bin.mjs"
            env = dict(os.environ, ELECTRON_RUN_AS_NODE="1")
            return json.loads(command(str(executable), str(entry), "thread", *args, "--json",
                                      stdin=stdin, env=env))
    raise ReviewError("Install the t3 command in T3 Code → Settings → About.")


def number(value):
    value = value.strip()
    match = re.fullmatch(r"#?([1-9][0-9]*)", value)
    return match[1] if match and len(match[1]) <= 10 else url_number(PR_URL.fullmatch(value))


def url_number(match):
    return match[2] if match and match[1].lower() == REPO.lower() and len(match[2]) <= 10 else ""


def selected_number(value):
    matches = list(PR_URL.finditer(value))
    return url_number(matches[0]) if len(matches) == 1 else ""


def read_record(pr):
    path = DATA / f"{pr}.json"
    return json.loads(path.read_text()) if pr and path.is_file() else {}


def save_record(pr, record):
    DATA.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=DATA, delete=False) as file:
        json.dump(record, file)
    os.replace(file.name, DATA / f"{pr}.json")


def rounds(record):
    if "rounds" in record:
        return record["rounds"]
    if not record.get("head") and not record.get("reviewed_head"):
        return []
    saved = record.get("reviewed_head")
    entries = []
    if saved:
        entries.append({"id": "saved", "kind": "saved", "head": saved,
                        "status": "completed", "findings": record.get("findings", "")})
    if not saved or record.get("status") != "completed" or record.get("head") != saved:
        entries.append({"id": "latest", "kind": "rereview" if saved else "review",
                        "head": record.get("head", ""), "status": record.get("status", "")})
    return entries


def status_label(state):
    return STATUS_LABELS.get(state, "In progress" if state in BUSY else "")


def saved_records():
    records = {}
    for path in DATA.glob("[0-9]*.json"):
        if not re.fullmatch(r"[1-9][0-9]{0,9}", path.stem):
            continue
        try:
            records[path.stem] = (path.stat().st_mtime, json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return records


def history_fields(selected):
    items = []
    completed = rereviews = 0
    reviewed_prs = set()
    for pr, (modified, record) in saved_records().items():
        for index, entry in enumerate(rounds(record)):
            state, kind = entry["status"], entry["kind"]
            if state == "completed":
                completed += 1
                rereviews += kind == "rereview"
                reviewed_prs.add(pr)
            started = datetime.fromisoformat(entry["started"]).astimezone() if entry.get("started") else None
            model = MODELS.get((entry.get("choice") or {}).get("reviewer", ""), {}).get("label", "")
            subtitle = " · ".join(part for part in (status_label(state), started.strftime("%b %d") if started else "",
                                                    model.rsplit(" · ", 1)[-1]) if part)
            row = {"uid": f"{pr}:{entry['id']}", "historyTitle.text": f"#{pr}    {ROUND_LABELS[kind]}",
                   "historyMeta.text": subtitle, "title": record.get("title", "")}
            items.append((started.timestamp() if started else modified, index, row))
    items.sort(key=lambda item: item[:2], reverse=True)
    return {"history": {"enabled": True, "data": {"src": [row for _, _, row in items]}, "select": selected},
            "countPrs": {"text": str(len(reviewed_prs))}, "countRounds": {"text": str(completed)},
            "countRereviews": {"text": str(rereviews)}}


def read_thread(record):
    try:
        return t3("show", record["thread"], "--messages", "10")
    except ReviewError as error:
        if f"Thread {record['thread']} is no longer available" in str(error):
            raise MissingThread("The T3 thread for this review was deleted. Start the round again.") from error
        raise


def failure_text(info):
    """T3's error for a failed run, or the provider's last message, such as a usage limit."""
    error = info.get("error")
    if isinstance(error, dict):
        error = error.get("message")
    messages = [message.get("text", "") for message in info["messages"] if message["role"] == "assistant"]
    return str(error or (messages[-1] if messages else "")).strip()[:500]


def refresh(pr, record):
    try:
        info = read_thread(record)
    except MissingThread:
        # Nothing is left to wait for, so unlock the PR for another round.
        record.setdefault("rounds", rounds(record))
        record["rounds"][-1]["status"] = record["status"] = "missing"
        record["link"] = ""
        save_record(pr, record)
        return True
    thread = info["thread"]
    run = thread.get("activeRunId") or thread.get("latestRunId")
    if not run:
        return False  # T3 may still be provisioning the worktree.
    # A later run belongs to this round too: a child review can wake the thread, and you can
    # send a follow-up in T3, such as "Continue where you left off". Follow the latest run.
    previous = json.dumps(record)
    record.setdefault("rounds", rounds(record))
    entry = record["rounds"][-1]
    record["run"] = run
    record["status"] = thread["status"]
    record["link"] = thread.get("link") or record.get("link", "")
    if thread.get("pendingRequestCount"):
        record["status"] = "waiting"
    elif thread.get("pendingBackgroundTasks"):
        record["status"] = "following"
    elif thread["status"] == "completed":
        findings = [message["text"] for message in info["messages"]
                    if message["runId"] == run and message["role"] == "assistant"
                    and message.get("text", "").strip()]
        if findings:
            record["findings"] = findings[-1]
            record["reviewed_head"] = record["head"]
            entry["findings"] = findings[-1]
        else:
            record["status"] = "no_result"
    if record["status"] == "failed" and failure_text(info):
        entry["error"] = failure_text(info)
    else:
        entry.pop("error", None)
    entry["status"] = record["status"]
    if json.dumps(record) == previous:
        return False
    save_record(pr, record)
    return True


def git(directory, *args):
    return command("/usr/bin/git", "-C", str(directory), *args).strip()


def worktree(pr, record, thread, head):
    path = Path(thread.get("worktreePath") or "")
    if (not path.is_absolute() or path.resolve() == PROJECT.resolve() or
            not record["branch"].startswith(f"alfred-review/pr-{pr}-") or
            git(path, "branch", "--show-current") != record["branch"] or
            git(path, "rev-parse", "--path-format=absolute", "--git-common-dir") !=
            git(PROJECT, "rev-parse", "--path-format=absolute", "--git-common-dir")):
        raise ReviewError("The T3 review worktree is missing or has changed. Open it in T3.")
    current = git(path, "rev-parse", "HEAD")
    known = current in (record.get("checkout_head", record["head"]), head)
    if not known:
        # A follow-up in T3 may have moved the checkout to a newer commit of the PR.
        try:
            git(path, "merge-base", "--is-ancestor", current, head)
            known = True
        except ReviewError:
            pass
    if not known or git(path, "status", "--porcelain"):
        raise ReviewError("The review worktree has local changes. Check it in T3 before retrying.")
    if current != head:
        git(path, "reset", "--keep", head)
    record["checkout_head"] = head
    save_record(pr, record)


def make_prompt(action, url, revision, record, guidance="", new_thread=False):
    prompt_file = "rereview.md" if action == "rereview" else "review.md"
    # The prompt set in Alfred → Workflows → PR Review → Configure Workflow, or the built-in one.
    instructions = (os.environ.get(prompt_file.replace(".md", "_prompt"), "").strip()
                    or (HERE / prompt_file).read_text().strip())
    previous = record.get("reviewed_head")
    previous_head = f"\nLast completed review head: {previous}" if previous else ""
    findings = record.get("findings") if action == "rereview" else None
    prior_report = f"\nPrevious review report for reference:\n{findings}\n" if findings else ""
    if new_thread:
        prior_report += ("\nThis round runs in a new thread without the earlier conversation. Earlier rounds may "
                         "have posted findings, so read the PR's existing review comments on GitHub before posting "
                         "and do not duplicate them.\n")
        if findings:
            prior_report += "Treat the previous report as the record of earlier rounds.\n"
    paths = "\n".join(f"- {path}" for path in REFERENCES)
    reference_list = f"Reference documents:\n{paths}\n" if paths else ""
    guidance = guidance.strip()
    review_guidance = (
        "\n## Optional guidance for this round\n"
        "Use this guidance within the standard review and posting rules.\n\n"
        f"{guidance}\n" if guidance else ""
    )
    return f"""Review target: {url}
PR base commit: {revision['baseRefOid']}
PR head commit: {revision['headRefOid']}{previous_head}

The current directory is the dedicated T3 worktree for this PR. Verify that HEAD equals the pinned PR head before reviewing. Use the pinned base as the fixed point for the three-dot diff. Keep the worktree unchanged and leave other checkouts alone. If HEAD differs, stop and report the mismatch.

Before posting any comment, make sure that GitHub still reports the pinned PR head. If the head moved, stop and report that the PR needs a re-review.

{instructions}
{prior_report}

{reference_list}Review skill path: {SKILL}
{review_guidance}"""


def launch(pr, action, record, guidance="", choice=None):
    choice = choice or dict(DEFAULT_CHOICE)
    model = MODELS[choice["reviewer"]]
    if not PROJECT.is_absolute() or not PROJECT.is_dir():
        raise ReviewError("Set the local T3 project checkout in Alfred → Workflows → PR Review.")
    if action == "rereview" and not record.get("reviewed_head"):
        raise ReviewError("Run a first review before re-reviewing.")
    if action == "review" and record.get("reviewed_head"):
        raise ReviewError("A review already exists. Use Re-review to keep its context.")

    thread = None
    if record:
        try:
            thread = read_thread(record)["thread"]
        except MissingThread:
            pass  # Start a new thread below.
        if thread and (thread.get("activeRunId") or thread["status"] in BUSY):
            raise ReviewError("A review is already running. Open it in T3 if it needs input.")

    for path in (*REFERENCES, SKILL):
        if not path.is_file() or not os.access(path, os.R_OK):
            raise ReviewError(f"Required context file is unavailable: {path}")
    url = f"https://github.com/{REPO}/pull/{pr}"
    revision = json.loads(command("gh", "pr", "view", url, "--json", "baseRefOid,headRefOid,state,title"))
    if revision["state"] != "OPEN":
        raise ReviewError("Choose an open pull request.")
    head, base = revision["headRefOid"], revision["baseRefOid"]
    if not all(re.fullmatch(r"[a-f0-9]{40}", sha) for sha in (head, base)):
        raise ReviewError("GitHub did not supply valid PR commit IDs.")
    remote = git(PROJECT, "remote", "get-url", "origin")
    if remote.lower().removesuffix(".git") not in (
            f"git@github.com:{REPO.lower()}", f"https://github.com/{REPO.lower()}"):
        raise ReviewError("The local checkout's origin does not match the configured repository.")
    git(PROJECT, "fetch", "--no-tags", "--no-write-fetch-head", "origin", base, head)

    # T3 cannot switch a thread's model from the CLI, so a different choice gets a new
    # thread. The re-review prompt carries the previous report into that thread.
    same_thread = bool(thread and thread.get("worktreePath") and thread_choice(record, thread) == choice)
    prompt = make_prompt(action, url, revision, record, guidance, new_thread=bool(record) and not same_thread)
    if same_thread:
        worktree(pr, record, thread, head)
        result = t3("send", record["thread"], "-", stdin=prompt)
    else:
        options = ("--option", f"{model['option']}={choice['effort']}") if model["option"] and choice["effort"] else ()
        branch = f"alfred-review/pr-{pr}-{uuid.uuid4().hex[:8]}"
        kind = "re-review" if action == "rereview" else "review"
        result = t3("start", str(PROJECT), "-", "--title", f"{REPO.rsplit('/', 1)[-1]} PR #{pr} {kind}",
                    "--provider", model["provider"], "--model", model["model"], *options,
                    "--worktree", head, "--branch", branch, stdin=prompt)
        record["branch"] = branch
        record.pop("checkout_head", None)

    record.setdefault("rounds", rounds(record)).append({
        "id": uuid.uuid4().hex, "kind": action, "head": head, "status": "submitted",
        "started": datetime.now(timezone.utc).isoformat(), "choice": choice,
    })
    record.update(thread=result["threadId"], run=result["runId"], head=head, status="submitted",
                  title=revision.get("title", ""), choice=choice,
                  link=result.get("link") or ("" if not same_thread else record.get("link", "")))
    save_record(pr, record)


def thread_url(link):
    match = re.fullmatch(r"\[[^\n]+\]\(([^\s]+)\)", link)
    url = match[1] if match else link
    return url if url.startswith(("t3-thread://", "https://app.t3.codes/")) else ""


STATUS_COLOURS = {"completed": "systemGreenColor", "failed": "systemRedColor", "waiting": "systemOrangeColor",
                  "no_result": "systemOrangeColor", "missing": "systemOrangeColor", "interrupted": "systemOrangeColor",
                  "cancelled": "secondaryLabelColor", "rolled_back": "secondaryLabelColor"}


def render(pr, record, *, fill=False, error="", selected="", dashboard=False, pick=False):
    state = record.get("status")
    active = state in BUSY
    reviewed = bool(record.get("reviewed_head"))
    entries = rounds(record)
    latest = entries[-1] if entries else {}
    entry = next((item for item in entries if f"{pr}:{item['id']}" == selected), latest)
    selected = f"{pr}:{entry['id']}" if entry else ""
    status = " · ".join(part for part in (ROUND_LABELS.get(entry.get("kind"), ""),
                        status_label(entry.get("status")), entry.get("head", "")[:8]) if part)
    report = entry.get("findings", "")
    findings = report
    if entry is latest and not report and record.get("findings"):
        report = record["findings"]
        findings = f"**Previous saved report**\n\n{report}"
    notice = {"missing": "**This review's T3 thread was deleted.** Start the round again to open a new thread.",
              "failed": "**The review failed.** " + (entry.get("error") or "Open it in T3 for the reason.") +
                        "\n\nTry again, or choose another reviewer first."}.get(entry.get("status"))
    if notice and entry is latest:
        findings = f"{notice}\n\n---\n\n{findings}" if findings else notice
    link = thread_url(record.get("link", ""))
    title = f"PR #{pr}" if pr else "Select a pull request"
    if record.get("title"):
        title += f" · {record['title']}"
    last_choice = entry.get("choice") or record.get("choice")
    colour = ("systemRedColor" if error else "systemBlueColor" if entry.get("status") in BUSY
              else STATUS_COLOURS.get(entry.get("status"), "secondaryLabelColor"))
    fields = {
        "pr": {"enabled": True},
        "guidance": {"editable": True},
        "reviewer": {"enabled": not active},
        "effort": {"enabled": not active},
        "modelBadge": {"text": f"Round model: {choice_label(last_choice)}" if last_choice else
                       f"Default: {choice_label(starting_choice(record))}"},
        "history": {"enabled": True},
        "repository": {"text": REPO},
        "detailTitle": {"text": title},
        "review": {"enabled": bool(pr) and not active and not reviewed},
        "rereview": {"enabled": reviewed and not active},
        "status": {"text": error or status, "colour": colour},
        "findings": {"text": findings},
        "open": {"enabled": bool(link)},
        "copy": {"enabled": bool(report)},
        "activity": {"enabled": bool(pr)},
        "reportTab": {"enabled": False},
        "approve": {"enabled": bool(pr) and not active,
                    "tooltip": "Check GitHub, then approve the PR's current commit"},
        "github": {"enabled": bool(pr)},
    }
    if fill:
        fields["pr"]["text"] = pr
    if pick:
        # Show the PR's last reviewer so the next round continues in the same thread by default.
        saved = starting_choice(record)
        fields["reviewer"]["selected"] = saved["reviewer"]
        fields["effort"]["selected"] = saved.get("effort") or DEFAULT_CHOICE["effort"]
    if dashboard:
        fields.update(history_fields(selected))
    return {
        "update": {"ids": fields},
        "variables": {"selected_pr": pr, "selected_round": selected, "thread_url": link, "report": report,
                      "github_url": f"https://github.com/{REPO}/pull/{pr}" if pr else "",
                      "approval_token": "",
                      "approval_note": "Alfred checks GitHub first. If there are new commits or posted "
                                       "findings, it shows them before approving."},
        "pulse": {"interval": 2 if active else 0},
    }


def activity_view(pr, record, selection, approval=None):
    """Show GitHub activity. With `approval`, approve if allowed.

    An empty approval token comes from the Report view: approve right away when nothing needs
    attention, otherwise show the warnings and let a second Approve go through. A token comes
    from this view and is valid only while the account and commit stay the same.
    """
    view = render(pr, record, selected=selection, fill=True)
    fields = view["update"]["ids"]
    fields["reportTab"]["enabled"] = True
    fields["approve"]["enabled"] = False
    view["pulse"]["interval"] = 0
    message = ""
    token = ""
    done = False
    try:
        viewer, pull, threads = github_activity.load(command, REPO, pr)
        entries = rounds(record)
        head = pull["headRefOid"]
        blocker, warnings = github_activity.eligibility(viewer, pull, threads, entries, record.get("status") in BUSY)
        # The token covers what you saw: account, commit and warnings.
        current = f"{viewer}:{head}:{hashlib.sha1(json.dumps(warnings).encode()).hexdigest()[:8]}"
        if not blocker:
            token = current
            if approval is not None:
                if approval and approval != current:
                    message = "**Something changed since you checked.** Review the activity below and approve again."
                elif approval or not warnings:
                    result = github_activity.approve(command, REPO, pr, head)
                    pull["reviews"]["nodes"].append({"author": {"login": viewer}, "state": "APPROVED",
                                                     "commit": {"oid": head}})
                    token, warnings, done = "", [], True
                    message = github_activity.link({"url": result.get("html_url", "")}, "Approved on GitHub")
                else:
                    message = "**Check before approving.** Choose Approve PR again to approve anyway."
        markdown = github_activity.summarize(pull, viewer, threads, entries, record.get("reviewed_head"))
        notes = [message] if message else []
        notes += [f"⚠️ {warning}" for warning in warnings if token]
        if blocker:
            notes.append(f"**{blocker}**")
        if notes:
            markdown = "\n\n".join(notes) + "\n\n---\n\n" + markdown
        fields["detailTitle"]["text"] = f"PR #{pr} · {pull['title']}"
        fields["status"]["text"] = (f"Approved {head[:8]} as @{viewer}" if done else blocker or
                                    (warnings[0].replace("`", "") if warnings else f"Ready to approve as @{viewer}"))
        fields["status"]["colour"] = ("systemGreenColor" if done or not (blocker or warnings) else
                                      "secondaryLabelColor" if blocker else "systemOrangeColor")
        fields["approve"]["enabled"] = bool(token)
        fields["approve"]["tooltip"] = ("You approved this commit." if done else
                                        blocker or f"Approve commit {head[:8]} as @{viewer}")
        note = f"Submit approval as @{viewer} for commit {head[:8]}."
        if warnings:
            note += " " + " ".join(warning.replace("`", "") for warning in warnings)
        view["variables"].update(approval_token=token, approval_note=note)
    except (ReviewError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        headline = "Approval could not be confirmed" if approval is not None else "GitHub activity unavailable"
        markdown = f"**{headline}**\n\n{github_activity.excerpt(str(error), 450)}"
        fields["status"]["text"] = "Refresh Activity to try again"
        fields["status"]["colour"] = "systemRedColor"
    fields["findings"]["text"] = markdown
    fields["copy"]["enabled"] = True
    view["variables"]["report"] = markdown
    return view


def open_settings():
    bundle = os.environ.get("alfred_workflow_bundleid") or "local.harshal.trellis-pr-review"
    command("/usr/bin/osascript", "-e", f'tell application id "com.runningwithcrayons.Alfred" '
            f'to reveal workflow "{bundle}" with configuration')
    return {}


def main(action, value, selection="", approval="", *, guidance="", choice=None):
    if action == "settings":
        return open_settings()
    if action == "auto" and not value:
        return {}
    if not REPO_SLUG.fullmatch(REPO):
        return render("", {}, error="Set the GitHub repository in Alfred → Workflows → PR Review.", dashboard=True)
    if action == "history":
        match = re.fullmatch(r"([1-9][0-9]{0,9}):(?:[a-f0-9]{32}|saved|latest)", value)
        if not match or value == selection:
            return {}
        return render(match[1], read_record(match[1]), fill=True, selected=value, pick=True)
    pr = selected_number(value) if action in ("init", "auto") else number(value)
    selection_error = "Select one PR link from the configured repository."
    if action == "init":
        if value:
            if not pr:
                return render("", {}, error=selection_error, dashboard=True)
            view = render(pr, read_record(pr), fill=True, error="Opening review…", dashboard=True, pick=True)
            for field in ("pr", "history", "review", "rereview", "reviewer", "effort"):
                view["update"]["ids"][field]["enabled"] = False
            view["update"]["ids"]["guidance"]["editable"] = False
            view["pulse"]["interval"] = 0
            return view
        if selection:
            pr = number(selection)
            return render(pr, read_record(pr), fill=True, dashboard=True, pick=True,
                          error="Enter a PR number or URL from the configured repository." if not pr else "")
        records = saved_records()
        pr = max(records, key=lambda key: records[key][0], default="")
        return render(pr, read_record(pr), fill=True, dashboard=True, pick=True)
    if not pr:
        error = selection_error if action == "auto" else "Enter a PR number or URL from the configured repository."
        return render("", {}, error=error if value.strip() else "", dashboard=True)

    record = read_record(pr)
    if action == "report":
        return render(pr, record, selected=selection)
    if action == "activity" and record.get("status") not in BUSY:
        return activity_view(pr, record, selection)
    if action == "select" or (action == "poll" and record.get("status") not in BUSY):
        return render(pr, record, selected=selection, dashboard=True, pick=action == "select")

    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / f"{pr}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {} if action == "poll" else render(pr, record, error="This review is being updated.")
        record = read_record(pr)
        try:
            changed = False
            if record.get("status") in BUSY:
                changed = refresh(pr, record)
            if action in ("activity", "approve"):
                return activity_view(pr, record, selection, approval=approval if action == "approve" else None)
            if action == "poll" and not changed:
                return {}
            if action == "auto" and record.get("status") not in BUSY:
                action = "rereview" if record.get("reviewed_head") else "review"
                saved = record.get("choice") or starting_choice(record)
                choice = make_choice(saved["reviewer"], saved["effort"])
            elif action in ("review", "rereview"):
                choice = make_choice(*(choice or ("", "")))
            if action in ("review", "rereview"):
                launch(pr, action, record, guidance, choice)
                view = render(pr, record, selected=selection, dashboard=True)
                view["update"]["ids"]["guidance"]["text"] = ""
                return view
        except (ReviewError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
            if action == "activity":
                return activity_view(pr, record, selection)
            return render(pr, record, selected=selection, error=str(error), dashboard=True)
    return render(pr, record, selected=selection, dashboard=True)


if __name__ == "__main__":
    try:
        action, value, selection, approval, effort = (sys.argv[1:] + [""] * 5)[:5]
        if action in ("review", "rereview"):
            # Arguments: action, PR, guidance, reviewer picker value, effort picker value.
            output = main(action, value, guidance=selection, choice=(approval, effort))
        else:
            output = main(action, value, selection, approval)
            if action == "init":
                # ui.json lists only the built-in accounts. Fill in the ones set up in T3.
                output["update"]["ids"]["reviewer"]["items"] = picker_items()
        print(json.dumps(output))
    except (ReviewError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        print(json.dumps(render("", {}, error=str(error))))
