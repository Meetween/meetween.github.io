import base64
import io
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from meetween_writer.app import create_app
from meetween_writer.content import (
    ROOT,
    Article,
    article_files,
    delta_markdown,
    encode_files,
    new_id,
    now,
    parse_article,
    process_image,
    render_body,
    youtube_id,
)
from meetween_writer.github import GitHubError, TransientGitHubError
from meetween_writer.publishing import RETRYING, Publisher, allowed_paths
from meetween_writer.storage import Store
from meetween_writer.validation import validate_articles, validate_diff


@pytest.fixture
def article():
    return Article(
        article_id="research-story-1234abcd",
        title="Research story",
        description="A short introduction.",
        image_alt="Researchers at a meeting",
        tags=["Research"],
        date=now(),
        delta={
            "ops": [
                {"insert": "Hello "},
                {"insert": "world", "attributes": {"bold": True}},
                {"insert": "\n"},
            ]
        },
    )


@pytest.fixture
def image():
    out = io.BytesIO()
    Image.new("RGB", (2200, 1100), "blue").save(out, format="JPEG", exif=b"")
    return process_image(out.getvalue())


def test_article_roundtrip_and_metadata(article, image, tmp_path):
    files = article_files(article, image)
    for name, data in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    assert (
        parse_article(next(v for p, v in files.items() if p.endswith(".md"))) == article
    )
    validate_articles(tmp_path)
    with Image.open(io.BytesIO(image)) as processed:
        assert processed.size == (2000, 1000)
        assert not processed.getexif()
    assert "<strong>world</strong>" in render_body(article.delta)


@pytest.mark.parametrize("insert", [{"image": "bad"}, 42, None])
def test_reject_embedded_content(insert):
    with pytest.raises(ValueError):
        delta_markdown({"ops": [{"insert": insert}]})


@pytest.mark.parametrize(
    "delta",
    [
        {"ops": [{"insert": "Bad", "attributes": {"link": "javascript:alert(1)"}}]},
        {"ops": [{"insert": "{{< dangerous >}}"}]},
        {"ops": [{"insert": "Bad", "attributes": {"header": 1}}]},
        {"ops": [{"insert": "\n"}]},
    ],
)
def test_reject_unsafe_body(delta):
    with pytest.raises(ValueError):
        delta_markdown(delta)


def test_html_escaped_and_lists():
    rendered = render_body({"ops": [{"insert": "<script>alert(1)</script>\n"}]})
    assert "<script>" not in rendered
    md = delta_markdown(
        {
            "ops": [
                {"insert": "First"},
                {"insert": "\n", "attributes": {"list": "bullet"}},
                {"insert": "Second"},
                {"insert": "\n", "attributes": {"list": "bullet"}},
            ]
        }
    )
    assert md == "- First\n- Second\n"


def test_invalid_image_and_identifier():
    with pytest.raises(ValueError):
        process_image(b"not an image")
    with pytest.raises(ValueError):
        allowed_paths("../escape")
    assert new_id("À story about research!") == "a-story-about-research"


def test_modified_markdown_rejected(article, image):
    raw = article_files(article, image)[f"{ROOT}/{article.article_id}/index.md"]
    with pytest.raises(ValueError, match="differs"):
        parse_article(raw + b"Unexpected text")


def test_local_store_recovers_and_limits_paths(tmp_path):
    store = Store("test_user", tmp_path)
    store.save("drafts", "abc", {"title": "A draft"})
    assert Store("test_user", tmp_path).get("drafts", "abc")["title"] == "A draft"
    with pytest.raises(ValueError):
        store.get("drafts", "../../escape")
    assert Store("other_user", tmp_path).all("drafts") == []


class FakeGitHub:
    repository = "test/repo"
    prefix = "repos/test/repo"
    site = "https://example.test"

    def __init__(self):
        self.main = "base"
        self.snapshots = {"base": {}}
        self.blobs = {}
        self.branch = None
        self.pr = None
        self.run_status = "completed"
        self.conclusion = "success"
        self.deploy_status = "completed"
        self.deploy_conclusion = "success"
        self.changed = []
        self.merges = 0
        self.calls = []
        self.login = "writer"

    def identity(self):
        return {"login": self.login, "can_publish": True, "repository": self.repository}

    def head(self):
        return self.main

    def snapshot(self, article_id, commit=None):
        return self.snapshots.get(commit or self.main, {}).copy()

    def tree(self, commit):
        return self.snapshots.get(commit, {}).copy()

    def blob(self, sha):
        return self.blobs[sha]

    def files(self, article_id):
        prefix = f"{ROOT}/{article_id}/"
        hashes = {
            p: sha
            for p, sha in self.snapshot(article_id).items()
            if p.startswith(prefix)
        }
        return hashes, {p: self.blobs[sha] for p, sha in hashes.items()}

    def commit(self, base, files, message):
        sha = "head"
        self.snapshots[sha] = self.snapshots[base].copy()
        self.changed = []
        for i, (path, value) in enumerate(files.items()):
            self.changed.append({"filename": path})
            if value is None:
                self.snapshots[sha].pop(path, None)
            else:
                blob = f"blob{i}"
                self.blobs[blob] = base64.b64decode(value)
                self.snapshots[sha][path] = blob
        return sha

    def pages(self, endpoint):
        return self.changed

    def api(self, endpoint, method="GET", payload=None):
        self.calls.append((endpoint, method))
        if endpoint == "user":
            return {"login": self.login}
        if "/git/ref/heads/" in endpoint:
            if not self.branch:
                raise GitHubError("HTTP 404")
            return {"object": {"sha": self.branch}}
        if endpoint.endswith("/git/refs"):
            self.branch = payload["sha"]
            return {}
        if "/pulls?state=all" in endpoint:
            return [self.pr] if self.pr else []
        if endpoint.endswith("/pulls"):
            self.pr = {
                "number": 1,
                "html_url": "https://example.test/pr/1",
                "state": "open",
                "head": {"sha": "head"},
                "merged": False,
            }
            return self.pr
        if endpoint.endswith("/pulls/1"):
            return self.pr
        if "writer-validation.yml/runs" in endpoint:
            return {
                "workflow_runs": [
                    {
                        "head_sha": "head",
                        "pull_requests": [{"number": 1}],
                        "run_number": 1,
                        "status": self.run_status,
                        "conclusion": self.conclusion,
                        "html_url": "https://example.test/checks",
                    }
                ]
            }
        if endpoint.endswith("/pulls/1/merge"):
            self.merges += 1
            self.main = "merged"
            self.snapshots["merged"] = self.snapshots["head"].copy()
            self.pr.update(merged=True, merge_commit_sha="merged")
            return {"merged": True, "sha": "merged"}
        if "hugo.yml/runs" in endpoint:
            return {
                "workflow_runs": [
                    {
                        "head_sha": "merged",
                        "status": self.deploy_status,
                        "conclusion": self.deploy_conclusion,
                    }
                ]
            }
        if "/compare/" in endpoint:
            return {"status": "identical"}
        if "/git/refs/heads/" in endpoint and method == "DELETE":
            return None
        raise AssertionError((endpoint, method, payload))


@pytest.fixture
def publication(article, image, tmp_path):
    gh = FakeGitHub()
    store = Store("test_writer", tmp_path)
    publisher = Publisher(gh, store, "writer")
    job = publisher.start(
        article.article_id,
        encode_files(article_files(article, image)),
        {},
        "publish",
        "draft",
    )
    return gh, store, publisher, job


def advance(publisher, job, count=6):
    for _ in range(count):
        publisher.tick(job)
    return job


def test_publication_success_and_repeat_click(publication):
    gh, store, pub, job = publication
    duplicate = pub.start(job["article_id"], job["files"], {}, "publish", "draft")
    assert duplicate["id"] == job["id"]
    advance(pub, job)
    assert job["status"] == "live"
    assert job["url"].startswith("https://example.test/")
    assert gh.merges == 1
    pub.tick(job)
    assert gh.merges == 1


def test_failed_checks_do_not_merge(publication):
    gh, _, pub, job = publication
    gh.conclusion = "failure"
    advance(pub, job)
    assert job["status"] == "failed"
    assert gh.merges == 0


def test_pending_checks_do_not_merge(publication):
    gh, _, pub, job = publication
    gh.run_status = "in_progress"
    advance(pub, job)
    assert job["status"] == "checking"
    assert gh.merges == 0


def test_changed_article_stops_before_commit(publication):
    gh, _, pub, job = publication
    gh.snapshots["base"] = {"unexpected": "new"}
    pub.tick(job)
    assert job["status"] == "failed"
    assert "Another writer" in job["message"]
    assert not gh.branch


def test_unexpected_files_and_remote_content_block_merge(publication):
    gh, _, pub, job = publication
    advance(pub, job, 3)
    gh.changed.append({"filename": ".github/workflows/hugo.yml"})
    pub.tick(job)
    assert job["status"] == "failed"
    assert gh.merges == 0


def test_changed_image_on_branch_blocks_merge(publication):
    gh, _, pub, job = publication
    advance(pub, job, 3)
    gh.blobs["blob1"] = b"unexpected replacement"
    pub.tick(job)
    assert job["status"] == "failed"
    assert gh.merges == 0


def test_deployment_failure_and_resume(publication):
    gh, store, pub, job = publication
    gh.deploy_conclusion = "failure"
    advance(pub, job)
    assert job["status"] == "failed"
    assert job["merged"] == "merged"
    assert gh.merges == 1
    gh.deploy_conclusion = "success"
    job = Publisher(gh, store, "writer").resume(job["id"])
    pub.tick(job)
    assert job["status"] == "live"
    assert gh.merges == 1


def test_lost_merge_response_recovers_without_duplicate(publication):
    gh, store, pub, job = publication
    advance(pub, job, 3)
    gh.pr.update(merged=True, merge_commit_sha="merged")
    pub.tick(job)
    assert job["phase"] == "deploy"
    pub.tick(job)
    assert job["status"] == "live"
    assert gh.merges == 0


def test_changed_account_stops_publication(publication):
    gh, _, pub, job = publication
    gh.login = "other-writer"
    pub.tick(job)
    assert job["status"] == "failed"
    assert gh.merges == 0


def test_removal_publishes_only_deletions(article, image, tmp_path):
    gh = FakeGitHub()
    original = article_files(article, image)
    for i, (p, data) in enumerate(original.items()):
        gh.blobs[str(i)] = data
        gh.snapshots["base"][p] = str(i)
    pub = Publisher(gh, Store("remove_test", tmp_path))
    job = pub.start(
        article.article_id,
        dict.fromkeys(original),
        gh.snapshots["base"].copy(),
        "remove",
    )
    advance(pub, job)
    assert job["status"] == "live"
    assert gh.snapshots["merged"] == {}
    assert job["url"] == "https://example.test/updates/"


def test_local_api_security_and_draft_recovery(tmp_path):
    app = create_app(FakeGitHub(), tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/drafts").status_code == 403
        headers = {"X-Writer-Session": app.state.session_token}
        assert client.get("/api/connection", headers=headers).json()["connected"]
        assert (
            client.post(
                "/api/drafts/new", headers={**headers, "Origin": "https://evil.test"}
            ).status_code
            == 403
        )
        draft = client.post("/api/drafts/new", headers=headers).json()
        response = client.put(
            "/api/drafts/" + draft["id"],
            headers=headers,
            json={"article": {"title": "Recovered draft"}},
        )
        assert response.status_code == 200
        assert (
            client.get("/api/drafts", headers=headers).json()[0]["article"]["title"]
            == "Recovered draft"
        )
        assert (
            client.post("/api/publish/" + draft["id"], headers=headers).status_code
            == 400
        )
        assert client.get("/", headers={"Host": "evil.test"}).status_code == 400


def test_diff_rejects_code_changes_and_accepts_text_only(article, image, tmp_path):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init")
    git("config", "user.email", "test@example.test")
    git("config", "user.name", "Test")
    for path, data in article_files(article, image).items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    git("add", ".")
    git("commit", "-m", "initial")
    base = git("rev-parse", "HEAD")
    target = tmp_path / ROOT / article.article_id / "index.md"
    target.write_text(target.read_text() + "\n")
    git("add", ".")
    git("commit", "-m", "text only")
    validate_diff(tmp_path, base, git("rev-parse", "HEAD"))
    (tmp_path / "hugo.toml").write_text("unrelated")
    git("add", ".")
    git("commit", "-m", "unrelated config")
    with pytest.raises(ValueError):
        validate_diff(tmp_path, base, git("rev-parse", "HEAD"))


def test_unrelated_main_change_rechecks_before_merge(publication):
    gh, _, pub, job = publication
    advance(pub, job, 3)
    gh.main = "new-base"
    gh.snapshots["new-base"] = {}
    original_api = gh.api

    def api(endpoint, method="GET", payload=None):
        if endpoint.endswith("/merges"):
            gh.snapshots["refreshed-head"] = gh.snapshots["head"].copy()
            gh.pr["head"]["sha"] = "refreshed-head"
            return {"sha": "refreshed-head"}
        if "writer-validation.yml/runs" in endpoint:
            # Old checks must never authorize a refreshed head.
            return {
                "workflow_runs": [
                    {
                        "head_sha": "head",
                        "pull_requests": [{"number": 1}],
                        "run_number": 1,
                        "status": "completed",
                        "conclusion": "success",
                    }
                ]
            }
        return original_api(endpoint, method, payload)

    gh.api = api
    pub.tick(job)
    assert job["head"] == "refreshed-head"
    assert job["base"] == "new-base"
    pub.tick(job)
    assert job["status"] == "checking"
    assert gh.merges == 0


def test_lost_base_refresh_response_recovers(publication):
    gh, _, pub, job = publication
    advance(pub, job, 3)
    gh.main = "new-base"
    gh.snapshots["new-base"] = {}
    gh.pr["head"]["sha"] = "refreshed-head"
    original_api = gh.api

    def api(endpoint, method="GET", payload=None):
        if endpoint.endswith("/git/commits/refreshed-head"):
            return {"parents": [{"sha": "head"}, {"sha": "new-base"}]}
        return original_api(endpoint, method, payload)

    gh.api = api
    pub.tick(job)
    assert job["head"] == "refreshed-head"
    assert job["base"] == "new-base"
    assert job["status"] == "checking"
    assert gh.merges == 0


def test_disconnected_request_preserves_draft_and_resume(publication):
    gh, store, pub, job = publication
    store.save("drafts", "draft", {"title": "My work"})
    original = gh.head
    gh.head = lambda: (_ for _ in ()).throw(GitHubError("Network unavailable"))
    pub.tick(job)
    assert job["status"] == "failed"
    assert store.get("drafts", "draft")["title"] == "My work"
    gh.head = original
    job = pub.resume(job["id"])
    advance(pub, job)
    assert job["status"] == "live"


def test_cli_rejects_non_keychain_credentials():
    from meetween_writer.github import GitHub

    gh = GitHub()
    gh.command = lambda args, payload=None: {
        "hosts": {
            "github.com": [
                {"active": True, "state": "success", "tokenSource": "oauth_token"}
            ]
        }
    }
    with pytest.raises(GitHubError, match="credential store"):
        gh.identity()


def test_repository_with_dots_uses_safe_local_namespace(tmp_path):
    gh = FakeGitHub()
    gh.repository = "Meetween/meetween.github.io"
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        connection = client.get("/api/connection", headers=headers)
        assert connection.status_code == 200
        assert connection.json()["connected"]
        assert client.post("/api/drafts/new", headers=headers).status_code == 200


def test_image_upload_does_not_overwrite_newer_text(monkeypatch, tmp_path, image):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import meetween_writer.app as app_module

    processing, finish = threading.Event(), threading.Event()

    def delayed_image(raw):
        processing.set()
        assert finish.wait(10)
        return image

    monkeypatch.setattr(app_module, "process_image", delayed_image)
    app = create_app(FakeGitHub(), tmp_path)
    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        ThreadPoolExecutor() as pool,
    ):
        headers = {"X-Writer-Session": app.state.session_token}
        client.get("/api/connection", headers=headers)
        draft = client.post("/api/drafts/new", headers=headers).json()
        pending = pool.submit(
            client.put,
            "/api/drafts/" + draft["id"] + "/image",
            headers=headers,
            content=b"image bytes",
        )
        assert processing.wait(10)
        client.put(
            "/api/drafts/" + draft["id"],
            headers=headers,
            json={"article": {"title": "New text typed during upload"}},
        )
        finish.set()
        assert pending.result().status_code == 200
        saved = client.get("/api/drafts", headers=headers).json()[0]
        assert saved["article"]["title"] == "New text typed during upload"
        assert saved["image"]


def test_frontmatter_separator_inside_excerpt_roundtrips(article, image):
    article.description = "First paragraph\n---\nSecond paragraph"
    raw = article_files(article, image)[f"{ROOT}/{article.article_id}/index.md"]
    assert parse_article(raw).description == article.description


def test_inline_formatting_preserves_spaces_and_literal_entities():
    html = render_body(
        {
            "ops": [
                {"insert": "Bold ", "attributes": {"bold": True}},
                {"insert": "&copy; is literal.\n"},
            ]
        }
    )
    assert "<strong>Bold</strong> " in html
    assert "&amp;copy;" in html


@pytest.mark.parametrize(
    "delta",
    [
        {"ops": [{"insert": "\n", "attributes": {"header": 2}}]},
        {"ops": [{"insert": "\n", "attributes": {"list": "bullet"}}]},
        {"ops": ["not an operation"]},
    ],
)
def test_formatted_empty_or_malformed_body_is_rejected(delta):
    with pytest.raises(ValueError):
        delta_markdown(delta)


def test_indented_or_padded_lines_render_as_paragraphs():
    delta = {"ops": [{"insert": "first\n    indented text  \n\tTabbed\n"}]}
    assert delta_markdown(delta) == "first\n\nindented text\n\nTabbed\n"
    html = render_body(delta)
    assert "<p>indented text</p>" in html and "<br" not in html


def test_transient_failure_retries_without_failing(publication):
    gh, _, pub, job = publication
    advance(pub, job, 3)
    progress = job["message"]
    original = gh.head
    gh.head = lambda: (_ for _ in ()).throw(TransientGitHubError("HTTP 502"))
    pub.tick(job)
    assert job["status"] == "checking"
    assert job["message"] == RETRYING
    gh.head = original
    pub.tick(job)
    assert job["message"] != RETRYING
    assert not job["retrying"]
    advance(pub, job)
    assert job["status"] == "live"
    assert gh.merges == 1
    assert progress


def test_transient_failure_gives_up_after_waiting_limit(publication):
    gh, store, pub, job = publication
    pub.save(job, waiting_since="2000-01-01T00:00:00+00:00")
    gh.head = lambda: (_ for _ in ()).throw(TransientGitHubError("HTTP 503"))
    pub.tick(job)
    assert job["status"] == "failed"
    assert "longer than expected" in job["message"]


def test_each_phase_gets_its_own_waiting_time(publication):
    gh, _, pub, job = publication
    pub.save(job, waiting_since="2000-01-01T00:00:00+00:00")
    gh.run_status = "in_progress"
    advance(pub, job, 4)
    # Entering a new phase resets the clock, so slow early steps do not
    # consume the time allowed for checks and deployment.
    assert job["status"] == "checking"
    assert job["waiting_since"] > "2000-01-01"


def test_tick_uses_latest_stored_record(publication):
    gh, store, pub, job = publication
    stale = dict(job)
    pub.tick(job)
    assert job["phase"] == "branch"
    pub.tick(stale)
    assert stale["phase"] == "pr"
    assert gh.branch == "head"


def test_different_action_on_busy_article_is_refused(publication, article):
    _, _, pub, job = publication
    with pytest.raises(ValueError, match="in progress"):
        pub.start(job["article_id"], dict.fromkeys(job["files"]), {}, "remove", "draft")
    with pytest.raises(ValueError, match="in progress"):
        pub.start(job["article_id"], job["files"], {}, "publish", "other-draft")


def test_cli_classifies_transient_failures(monkeypatch):
    from meetween_writer import github

    gh = github.GitHub()
    monkeypatch.setattr(github.shutil, "which", lambda name: "/usr/bin/gh")

    def run(stderr):
        monkeypatch.setattr(
            github.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 1, "", stderr),
        )

    run("gh: Server Error (HTTP 502)")
    with pytest.raises(TransientGitHubError):
        gh.api("user")
    run("dial tcp: lookup api.github.com: no such host")
    with pytest.raises(TransientGitHubError):
        gh.api("user")
    # Exact gh wording seen during a real staging publication.
    run(
        "error connecting to api.github.com\n"
        "check your internet connection or https://githubstatus.com"
    )
    with pytest.raises(TransientGitHubError):
        gh.api("user")
    run("gh: Not Found (HTTP 404)")
    with pytest.raises(GitHubError) as exc:
        gh.api("user")
    assert not isinstance(exc.value, TransientGitHubError)

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("gh", 60)

    monkeypatch.setattr(github.subprocess, "run", timeout)
    with pytest.raises(TransientGitHubError):
        gh.api("user")


def test_blobs_are_cached_by_hash():
    from meetween_writer.github import GitHub

    gh = GitHub()
    calls = []
    gh.api = lambda endpoint, *a: calls.append(endpoint) or {
        "content": base64.b64encode(b"data").decode()
    }
    assert gh.blob("a" * 40) == b"data"
    assert gh.blob("a" * 40) == b"data"
    assert len(calls) == 1


def test_broken_article_does_not_hide_the_list(article, image, tmp_path):
    gh = FakeGitHub()
    files = article_files(article, image)
    for i, (path, data) in enumerate(files.items()):
        gh.blobs[f"good{i}"] = data
        gh.snapshots["base"][path] = f"good{i}"
    gh.blobs["bad"] = b"not an article"
    gh.snapshots["base"][f"{ROOT}/broken-story-1234abcd/index.md"] = "bad"
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        client.get("/api/connection", headers=headers)
        listed = client.get("/api/articles", headers=headers).json()
    assert [item["article_id"] for item in listed] == [
        article.article_id,
        "broken-story-1234abcd",
    ]
    assert listed[1]["broken"] and not listed[0].get("broken")


def test_malformed_content_length_is_rejected(tmp_path):
    app = create_app(FakeGitHub(), tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {
            "X-Writer-Session": app.state.session_token,
            "Content-Length": "abc",
        }
        response = client.get("/api/drafts", headers=headers)
    assert response.status_code == 413


def test_removal_stores_restore_files_with_the_job(article, image, tmp_path):
    gh = FakeGitHub()
    for i, (path, data) in enumerate(article_files(article, image).items()):
        gh.blobs[str(i)] = data
        gh.snapshots["base"][path] = str(i)
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        client.get("/api/connection", headers=headers)
        draft = client.get(
            f"/api/articles/{article.article_id}", headers=headers
        ).json()
        job = client.post(f"/api/remove/{draft['id']}", headers=headers).json()
    store = Store(
        __import__("hashlib").sha256(b"test/repo").hexdigest()[:16] + "_writer",
        tmp_path,
    )
    saved = store.get("jobs", job["id"])
    assert set(saved["restore_files"]) == set(allowed_paths(article.article_id))


@pytest.mark.parametrize(
    "line,code",
    [
        ("! One-time code (7405-4800) copied to clipboard\n", "7405-4800"),
        ("! First copy your one-time code: AB12-CD34\n", "AB12-CD34"),
        (
            "Open this URL to continue in your web browser: https://github.com/login/device\n",
            None,
        ),
        ("Logged in as writer-2024-test\n", None),
    ],
)
def test_device_code_is_read_from_both_gh_formats(line, code):
    from meetween_writer.app import device_code

    assert device_code(line) == code


def test_invalid_fields_are_reported_in_plain_language(tmp_path):
    app = create_app(FakeGitHub(), tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        client.get("/api/connection", headers=headers)
        draft = client.post("/api/drafts/new", headers=headers).json()
        client.put(
            "/api/drafts/" + draft["id"],
            headers=headers,
            json={
                "article": {
                    "title": "<b>Bold title</b>",
                    "description": "Intro",
                    "image_alt": "A photo",
                    "delta": {"ops": [{"insert": "Body\n"}]},
                }
            },
        )
        response = client.post("/api/publish/" + draft["id"], headers=headers)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail == "Title: Use plain text, without HTML or template commands."


def test_article_addresses_are_clean_and_unique():
    assert new_id("Lorem ipsum") == "lorem-ipsum"
    assert new_id("Lorem ipsum", {"lorem-ipsum"}) == "lorem-ipsum-2"
    assert new_id("Lorem ipsum", {"lorem-ipsum", "lorem-ipsum-2"}) == "lorem-ipsum-3"
    # Addresses the site already uses under /updates/ are never assigned.
    assert new_id("Events") == "events-2"
    assert new_id("Page!") == "page-2"
    assert new_id("???") == "article"


def test_reserved_and_old_style_identifiers(article):
    # Articles published with the earlier random suffix keep their address.
    assert allowed_paths("lorem-ipsum-9f7b9d6a")
    for reserved in ("events", "page"):
        with pytest.raises(ValueError):
            allowed_paths(reserved)
    with pytest.raises(ValueError):
        Article(**{**article.model_dump(), "article_id": "events"})


def publish_new_draft(gh, tmp_path, title):
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        client.get("/api/connection", headers=headers)
        draft = client.post("/api/drafts/new", headers=headers).json()
        client.put(
            "/api/drafts/" + draft["id"],
            headers=headers,
            json={
                "article": {
                    "title": title,
                    "description": "Intro",
                    "image_alt": "A photo",
                    "delta": {"ops": [{"insert": "Body\n"}]},
                }
            },
        )
        out = io.BytesIO()
        Image.new("RGB", (40, 30), "red").save(out, format="PNG")
        client.put(
            f"/api/drafts/{draft['id']}/image",
            headers={**headers, "Content-Type": "application/octet-stream"},
            content=out.getvalue(),
        )
        return client.post("/api/publish/" + draft["id"], headers=headers).json()


def test_publishing_assigns_a_clean_address(tmp_path):
    job = publish_new_draft(FakeGitHub(), tmp_path, "Lorem ipsum")
    assert job["article_id"] == "lorem-ipsum"


def test_publishing_avoids_an_address_already_on_the_website(tmp_path):
    gh = FakeGitHub()
    gh.snapshots["base"][f"{ROOT}/lorem-ipsum/index.md"] = "x"
    gh.snapshots["base"][f"{ROOT}/lorem-ipsum/image.webp"] = "y"
    job = publish_new_draft(gh, tmp_path, "Lorem ipsum")
    assert job["article_id"] == "lorem-ipsum-2"


def test_diff_rejects_changes_to_reserved_pages(tmp_path):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.test")
    git("config", "user.name", "Test")
    target = tmp_path / ROOT / "events"
    target.mkdir(parents=True)
    (target / "index.md").write_text("old\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (target / "index.md").write_text("changed\n")
    git("commit", "-qam", "edit events")
    with pytest.raises(ValueError):
        validate_diff(tmp_path, base, git("rev-parse", "HEAD"))


def run_main(monkeypatch, tmp_path, argv, pages=None):
    """Run the launcher's main() without starting a server; return what it chose."""
    from meetween_writer import main as launcher

    chosen = {}

    class FakeCLI:
        def __init__(self, repository):
            chosen["repository"] = repository

        def pages_url(self, fallback):
            return (pages or fallback).rstrip("/")

    def fake_run(app, **kwargs):
        chosen["site"] = app.state.gh.site

    monkeypatch.setattr(launcher, "GitHub", FakeCLI)
    monkeypatch.setattr(launcher, "user_cache_path", lambda *a, **k: tmp_path)
    monkeypatch.setattr(launcher.uvicorn, "run", fake_run)
    monkeypatch.setattr("sys.argv", ["meetween-writer", "--no-browser", *argv])
    launcher.main()
    return chosen


def test_launcher_targets_live_site_by_default(monkeypatch, tmp_path):
    chosen = run_main(monkeypatch, tmp_path, [])
    assert chosen == {
        "repository": "Meetween/meetween.github.io",
        "site": "https://www.meetween.eu",
    }


def test_launcher_test_mode_targets_staging(monkeypatch, tmp_path):
    chosen = run_main(monkeypatch, tmp_path, ["--test"])
    assert chosen == {
        "repository": "Meetween/meetween-staging",
        "site": "https://www.meetween.eu/meetween-staging",
    }
    chosen = run_main(
        monkeypatch, tmp_path, ["--test"], pages="https://staging.meetween.eu/"
    )
    assert chosen["site"] == "https://staging.meetween.eu"


def test_pages_url_falls_back_when_github_fails():
    from meetween_writer.github import GitHub

    gh = GitHub("Meetween/meetween-staging")
    gh.api = lambda *a, **k: (_ for _ in ()).throw(GitHubError("HTTP 404"))
    assert gh.pages_url("https://fallback.test/") == "https://fallback.test"
    gh.api = lambda *a, **k: {"html_url": "https://staging.meetween.eu/"}
    assert gh.pages_url("https://fallback.test") == "https://staging.meetween.eu"


def test_connection_reports_test_mode(tmp_path):
    for test in (False, True):
        app = create_app(FakeGitHub(), tmp_path, test=test)
        with TestClient(app, base_url="http://127.0.0.1") as client:
            headers = {"X-Writer-Session": app.state.session_token}
            status = client.get("/api/connection", headers=headers).json()
        assert status["test"] is test
        assert status["site"] == "https://example.test"


def test_network_blip_keeps_the_confirmed_account(tmp_path):
    from meetween_writer.github import OFFLINE

    gh = FakeGitHub()
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        assert client.get("/api/connection", headers=headers).json()["connected"]
        gh.identity = lambda: (_ for _ in ()).throw(TransientGitHubError(OFFLINE))
        status = client.get("/api/connection", headers=headers).json()
        assert status["connected"] and status["login"] == "writer"
        assert status["warning"] == OFFLINE
        # Drafts stay usable during the blip.
        assert client.get("/api/drafts", headers=headers).status_code == 200


def test_network_blip_before_sign_in_is_not_reported_as_signed_out(tmp_path):
    from meetween_writer.github import OFFLINE

    gh = FakeGitHub()
    gh.identity = lambda: (_ for _ in ()).throw(TransientGitHubError(OFFLINE))
    app = create_app(gh, tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        headers = {"X-Writer-Session": app.state.session_token}
        status = client.get("/api/connection", headers=headers).json()
    assert not status["connected"] and status["offline"]
    assert "could not be reached" in status["message"]


def test_cli_offline_sign_in_check_is_temporary():
    from meetween_writer.github import GitHub

    gh = GitHub()
    gh.command = lambda args, payload=None: {
        "hosts": {
            "github.com": [
                {
                    "active": True,
                    "state": "error",
                    "error": "error connecting to api.github.com",
                    "tokenSource": "keyring",
                }
            ]
        }
    }
    with pytest.raises(TransientGitHubError):
        gh.identity()
    gh.command = lambda args, payload=None: {
        "hosts": {
            "github.com": [
                {"active": True, "state": "error", "error": "bad credentials"}
            ]
        }
    }
    with pytest.raises(GitHubError, match="Connect to GitHub") as exc:
        gh.identity()
    assert not isinstance(exc.value, TransientGitHubError)


VIDEO = "dQw4w9WgXcQ"
EMBED = (
    '<iframe width="560" height="315" src="https://www.youtube.com/embed/'
    + VIDEO
    + '?si=AbC" title="YouTube video player" frameborder="0" allow="accelerometer;'
    ' autoplay; clipboard-write" referrerpolicy="strict-origin-when-cross-origin"'
    " allowfullscreen></iframe>"
)


@pytest.mark.parametrize(
    "text",
    [
        f"https://www.youtube.com/watch?v={VIDEO}",
        f"https://www.youtube.com/watch?feature=share&v={VIDEO}&t=42",
        f"https://m.youtube.com/watch?v={VIDEO}",
        f"https://youtu.be/{VIDEO}?si=xyz",
        f"https://www.youtube.com/shorts/{VIDEO}",
        f"https://www.youtube.com/live/{VIDEO}",
        f"https://www.youtube-nocookie.com/embed/{VIDEO}".replace("-nocookie", ""),
        f"  https://youtu.be/{VIDEO}  ",
        EMBED,
        EMBED.replace("youtube.com", "youtube-nocookie.com"),
    ],
)
def test_youtube_links_and_embed_code_are_recognised(text):
    assert youtube_id(text) == VIDEO


@pytest.mark.parametrize(
    "text",
    [
        f"Watch https://youtu.be/{VIDEO}",
        f"https://evil.example/watch?v={VIDEO}",
        f"https://youtube.com.evil.example/watch?v={VIDEO}",
        f"https://youtu.be/{VIDEO}x",
        f'https://www.youtube.com/watch?v={VIDEO}"',
        "https://www.youtube.com/watch?v=short",
        f"javascript://youtu.be/{VIDEO}",
        f"https://www.youtube-nocookie.com/embed/{VIDEO}",
        EMBED.replace("</iframe>", "</iframe><script>alert(1)</script>"),
        EMBED.replace("src=", "onload=alert(1) src=").replace(VIDEO, "bad"),
        f'<iframe src="https://evil.example/embed/{VIDEO}"></iframe>',
    ],
)
def test_other_text_is_not_a_video(text):
    assert youtube_id(text) is None


def test_video_line_becomes_player_and_round_trips(article, image):
    delta = {
        "ops": [
            {"insert": "Before.\n" + EMBED + "\n"},
            {
                "insert": f"https://youtu.be/{VIDEO}",
                "attributes": {"link": f"https://youtu.be/{VIDEO}"},
            },
            {"insert": "\nAfter.\n"},
        ]
    }
    shortcode = '{{< writer-video id="' + VIDEO + '" >}}'
    assert (
        delta_markdown(delta)
        == f"Before\\.\n\n{shortcode}\n\n{shortcode}\n\nAfter\\.\n"
    )
    html = render_body(delta)
    assert "iframe" not in html and "{{" not in html
    assert html.count(f'<a href="https://www.youtube.com/watch?v={VIDEO}">') == 2
    files = article_files(article.model_copy(update={"delta": delta}), image)
    parsed = parse_article(files[f"{ROOT}/{article.article_id}/index.md"])
    assert parsed.delta == delta


def test_video_in_heading_or_list_or_last_line(article):
    link = f"https://youtu.be/{VIDEO}"
    heading = {"ops": [{"insert": link}, {"insert": "\n", "attributes": {"header": 2}}]}
    assert "writer-video" not in delta_markdown(heading)
    listed = {
        "ops": [{"insert": link}, {"insert": "\n", "attributes": {"list": "bullet"}}]
    }
    assert "writer-video" not in delta_markdown(listed)
    last = {"ops": [{"insert": "Intro\n" + link}]}
    assert delta_markdown(last).endswith('{{< writer-video id="' + VIDEO + '" >}}\n')


def test_typed_shortcode_is_still_rejected():
    with pytest.raises(ValueError, match="Template commands"):
        delta_markdown(
            {"ops": [{"insert": '{{< writer-video id="' + VIDEO + '" >}}\n'}]}
        )
