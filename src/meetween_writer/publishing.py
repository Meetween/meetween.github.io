"""Resumable publication without operating on a writer's local Git checkout."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

from .content import ID_PATTERN, ROOT
from .github import SITE, GitHubError, TransientGitHubError

TERMINAL = {"live", "failed"}
RETRYING = (
    "GitHub could not be reached. Retrying automatically; your progress is saved."
)


def allowed_paths(article_id):
    if not ID_PATTERN.fullmatch(article_id):
        raise ValueError("Invalid article identifier.")
    return {f"{ROOT}/{article_id}/index.md", f"{ROOT}/{article_id}/image.webp"}


class Publisher:
    """Context: A published article must pass checks before reaching the website.

    What it does: Track an article-only branch, its checks, merge and deployment.
    Purpose: Prevent unrelated local edits from entering a publication and preserve
    progress when the application closes or a request fails.
    """

    def __init__(self, github, store, owner=None):
        self.gh, self.store, self.owner = github, store, owner
        self.lock = threading.RLock()
        self.job_locks = {}

    def job_lock(self, key):
        """Context: The background worker spends many seconds talking to GitHub.

        What it does: Give each publication its own lock.
        Purpose: Advancing one publication never blocks starting another.
        """
        with self.lock:
            return self.job_locks.setdefault(key, threading.RLock())

    def start(self, article_id, files, baseline, action, draft_id=None, extra=None):
        if set(files) != allowed_paths(article_id):
            raise ValueError(
                "Publication must contain exactly this article and its image."
            )
        with self.lock:
            for job in self.store.all("jobs"):
                if job["article_id"] == article_id and job["status"] not in TERMINAL:
                    # A repeated click returns its own publication; a different
                    # action must not be reported as if it had started.
                    if job["action"] == action and job.get("draft_id") == draft_id:
                        return job
                    raise ValueError(
                        "This article already has a publication in progress. Wait for it to finish in publication history, then try again."
                    )
                if (
                    job["article_id"] == article_id
                    and job.get("merged")
                    and job["status"] != "live"
                ):
                    raise ValueError(
                        "This article has a deployment to resolve. Resume it from publication history first."
                    )
            key = uuid.uuid4().hex
            job = dict(
                id=key,
                article_id=article_id,
                files=files,
                baseline=baseline,
                action=action,
                draft_id=draft_id,
                branch=f"writer/{key}",
                phase="prepare",
                status="checking",
                message="Preparing publication.",
                created=timestamp(),
                **(extra or {}),
            )
            return self.save(job)

    def save(self, job, **changes):
        # Each phase, and each new commit needing fresh checks, gets its own
        # waiting time instead of sharing one clock from job creation.
        if any(k in changes and changes[k] != job.get(k) for k in ("phase", "head")):
            changes.setdefault("waiting_since", timestamp())
        job.update(changes)
        return self.store.save("jobs", job["id"], job)

    def tick(self, job):
        """Context: Publication spans several requests and may outlive one app session.

        What it does: Advance one persisted step, verifying remote state before changes.
        Purpose: Restarting or losing a response does not duplicate a publication.
        """
        with self.job_lock(job["id"]):
            # Another request (resume) may have changed the stored record.
            fresh = self.store.get("jobs", job["id"])
            if fresh is not None:
                job.clear()
                job.update(fresh)
            if job["status"] in TERMINAL:
                return
            try:
                if self.owner and self.gh.api("user")["login"] != self.owner:
                    raise GitHubError(
                        "The active GitHub account changed. Reconnect with the account that started this publication."
                    )
                self._advance(job)
                if job.get("retrying"):
                    message = job["message"]
                    if message == RETRYING:
                        message = job.get("resume_message", "Continuing publication.")
                    self.save(job, retrying=False, message=message)
            except TransientGitHubError:
                # Every step verifies remote state first, so repeating it is safe.
                try:
                    if not job.get("retrying"):
                        job["resume_message"] = job["message"]
                    self.wait(job, RETRYING, retrying=True)
                except GitHubError as exc:
                    self.save(job, status="failed", message=str(exc)[:1800])
            except Exception as exc:
                self.save(job, status="failed", message=str(exc)[:1800])

    def _advance(self, job):
        gh, prefix = self.gh, self.gh.prefix
        phase = job["phase"]
        if phase == "prepare":
            base = gh.head()
            current = gh.snapshot(job["article_id"], base)
            if current != job["baseline"]:
                raise GitHubError(
                    "Another writer changed this article. Your draft is safe. Open the current article and reconcile the changes before publishing again."
                )
            sha = gh.commit(
                base,
                job["files"],
                f"{job['action'].capitalize()} update: {job['article_id']}",
            )
            self.save(
                job,
                base=base,
                head=sha,
                phase="branch",
                message="Uploading article branch.",
            )
        elif phase == "branch":
            try:
                remote = gh.api(f"{prefix}/git/ref/heads/{job['branch']}")["object"][
                    "sha"
                ]
                if remote != job["head"]:
                    raise GitHubError(
                        "The publication branch changed unexpectedly. Ask a maintainer for help."
                    )
            except GitHubError as exc:
                if "404" not in str(exc):
                    raise
                gh.api(
                    f"{prefix}/git/refs",
                    "POST",
                    {"ref": f"refs/heads/{job['branch']}", "sha": job["head"]},
                )
            self.save(job, phase="pr")
        elif phase == "pr":
            owner = gh.repository.split("/")[0]
            prs = gh.api(f"{prefix}/pulls?state=all&head={owner}:{job['branch']}")
            pr = next(iter(prs), None)
            if not pr:
                pr = gh.api(
                    f"{prefix}/pulls",
                    "POST",
                    {
                        "title": f"{job['action'].capitalize()} update: {job['article_id']}",
                        "head": job["branch"],
                        "base": "main",
                        "body": "Submitted through MEETWEEN Writer. Only the selected article and its image may change.",
                    },
                )
            self.save(
                job,
                pr=pr["number"],
                pr_url=pr["html_url"],
                phase="checking",
                message="Waiting for the website checks.",
            )
        elif phase == "checking":
            pr = gh.api(f"{prefix}/pulls/{job['pr']}")
            if pr.get("merged"):
                self.save(
                    job,
                    merged=pr["merge_commit_sha"],
                    phase="deploy",
                    status="deploying",
                    message="Waiting for website deployment.",
                )
                return
            if pr["state"] != "open":
                raise GitHubError(
                    "The publication request was closed. Ask a maintainer to review it."
                )
            latest = gh.head()
            if pr["head"]["sha"] != job["head"]:
                # Context: GitHub may have updated the branch before a response was lost.
                # What it does: Recognize only our expected merge with current main.
                # Purpose: Recover the interrupted operation without accepting other edits.
                remote_head = pr["head"]["sha"]
                remote_commit = gh.api(f"{prefix}/git/commits/{remote_head}")
                parents = [p["sha"] for p in remote_commit["parents"]]
                if (
                    parents != [job["head"], latest]
                    or gh.snapshot(job["article_id"], latest) != job["baseline"]
                ):
                    raise GitHubError(
                        "The publication branch changed unexpectedly. Ask a maintainer to review it."
                    )
                self.save(
                    job,
                    head=remote_head,
                    base=latest,
                    message="Recovered an interrupted branch update. Waiting for fresh checks.",
                )
                return
            if latest != job["base"]:
                if gh.snapshot(job["article_id"], latest) != job["baseline"]:
                    raise GitHubError(
                        "Another writer changed this article before publication. Your local draft is safe; review the current version."
                    )
                # A real merge commit triggers fresh pull-request checks; never force-push.
                merged = gh.api(
                    f"{prefix}/merges",
                    "POST",
                    {
                        "base": job["branch"],
                        "head": latest,
                        "commit_message": "Validate update against current main",
                    },
                )
                head = merged["sha"] if merged else job["head"]
                self.save(
                    job,
                    base=latest,
                    head=head,
                    message="The website changed; running checks again.",
                )
                return
            changed = gh.pages(f"{prefix}/pulls/{job['pr']}/files")
            if (
                not changed
                or not {f["filename"] for f in changed}
                <= allowed_paths(job["article_id"])
                or any(f.get("previous_filename") for f in changed)
            ):
                raise GitHubError(
                    "Unexpected files in the publication. Nothing was merged; ask a maintainer for help."
                )
            # Verify the exact submitted tree, not just its filenames.
            snapshot = gh.snapshot(job["article_id"], job["head"])
            import base64

            for path, value in job["files"].items():
                if value is None:
                    if path in snapshot:
                        raise GitHubError("Removal content changed unexpectedly.")
                elif path not in snapshot or gh.blob(
                    snapshot[path]
                ) != base64.b64decode(value):
                    raise GitHubError(
                        "Article content changed unexpectedly on its publication branch."
                    )
            runs = gh.api(
                f"{prefix}/actions/workflows/writer-validation.yml/runs?event=pull_request&head_sha={job['head']}&per_page=30"
            )["workflow_runs"]
            runs = [
                r
                for r in runs
                if r["head_sha"] == job["head"]
                and any(p["number"] == job["pr"] for p in r.get("pull_requests", []))
            ]
            if not runs:
                self.wait(job, "Waiting for GitHub to start article validation.")
                return
            run = max(runs, key=lambda r: (r["run_number"], r.get("run_attempt", 1)))
            if run["status"] != "completed":
                self.wait(job, "Checking the article and building the website.")
                return
            if run["conclusion"] != "success":
                raise GitHubError(
                    f"Website validation failed. Your article is not live. Details: {run['html_url']}"
                )
            if gh.head() != job["base"]:
                return
            # The merge endpoint checks head SHA and respects repository protection rules.
            response = gh.api(
                f"{prefix}/pulls/{job['pr']}/merge",
                "PUT",
                {"sha": job["head"], "merge_method": "squash"},
            )
            if not response.get("merged"):
                raise GitHubError(
                    "GitHub did not allow the merge. Ask a maintainer to review the publication request."
                )
            self.save(
                job,
                merged=response["sha"],
                phase="deploy",
                status="deploying",
                message="Article accepted. Waiting for website deployment.",
            )
        elif phase == "deploy":
            runs = gh.api(
                f"{prefix}/actions/workflows/hugo.yml/runs?branch=main&per_page=30"
            )["workflow_runs"]
            candidates = []
            for run in runs:
                if run["head_sha"] == job["merged"]:
                    candidates.append(run)
                    continue
                # Context: Older deployments cannot contain a newly submitted article.
                # What it does: Skip old runs before asking GitHub about their ancestry.
                # Purpose: Keep waiting inexpensive while still accepting a later deployment.
                created_at = run.get("created_at")
                if created_at and datetime.fromisoformat(
                    created_at.replace("Z", "+00:00")
                ) < datetime.fromisoformat(job["created"]) - timedelta(minutes=2):
                    continue
                compare = gh.api(
                    f"{prefix}/compare/{job['merged']}...{run['head_sha']}"
                )
                if compare["status"] in ("ahead", "identical"):
                    candidates.append(run)
            successes = [
                r
                for r in candidates
                if r["status"] == "completed" and r["conclusion"] == "success"
            ]
            if successes:
                self.save(
                    job,
                    status="live",
                    phase="done",
                    message="The website has been updated.",
                    url=f"{getattr(gh, 'site', SITE)}/updates/"
                    + ("" if job["action"] == "remove" else job["article_id"] + "/"),
                )
                if job.get("draft_id"):
                    self.store.delete("drafts", job["draft_id"])
                try:
                    gh.api(f"{prefix}/git/refs/heads/{job['branch']}", "DELETE")
                except GitHubError:
                    pass
            elif candidates and all(r["status"] == "completed" for r in candidates):
                raise GitHubError(
                    "The article was merged, but deployment failed. Do not publish a second copy. Ask a maintainer to rerun the website deployment, then Resume here."
                )
            else:
                self.wait(
                    job,
                    "Deploying the website. You may close the app and return later.",
                )

    def wait(self, job, message, **changes):
        if (
            datetime.now(timezone.utc)
            - datetime.fromisoformat(job.get("waiting_since", job["created"]))
        ).total_seconds() > 3600:
            raise GitHubError(
                "Publication is taking longer than expected. Your progress is saved. Inspect the GitHub request and Resume when ready."
            )
        self.save(job, message=message, **changes)

    def resume(self, key):
        with self.job_lock(key):
            job = self.store.get("jobs", key)
            if not job:
                raise ValueError("Publication not found.")
            if job["status"] == "failed":
                self.save(
                    job,
                    status="deploying" if job.get("merged") else "checking",
                    waiting_since=timestamp(),
                    retrying=False,
                    message="Resuming publication.",
                )
            return job


def timestamp():
    return datetime.now(timezone.utc).isoformat()
