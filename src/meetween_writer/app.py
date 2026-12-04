"""Loopback-only editor, local drafts, and publication API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .content import (
    MAX_IMAGE_BYTES,
    ROOT,
    Article,
    article_files,
    encode_files,
    new_id,
    now,
    parse_article,
    process_image,
    render_body,
)
from .github import GitHub, GitHubError, TransientGitHubError
from .publishing import Publisher, allowed_paths
from .storage import Store

STATIC = Path(__file__).parent / "static"
FIELD_LABELS = {
    "title": "Title",
    "description": "Preview text",
    "image_alt": "Image description",
    "tags": "Tags",
    "delta": "Article text",
    "date": "Publication date",
    "article_id": "Article address",
}


def friendly_error(exc):
    """Context: Article checks report errors in a developer-oriented format.

    What it does: Name the form field and keep only the explanation.
    Purpose: A writer can see which box to correct.
    """
    if not isinstance(exc, ValidationError):
        return str(exc)
    lines = []
    for error in exc.errors():
        field = error["loc"][0] if error["loc"] else ""
        message = error["msg"].removeprefix("Value error, ")
        lines.append(f"{FIELD_LABELS.get(field, 'Article')}: {message}")
    return "\n".join(dict.fromkeys(lines))


# gh prints the device code as "one-time code: ABCD-1234" in older releases and
# "One-time code (ABCD-1234) copied to clipboard" in newer ones.
DEVICE_CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")


def device_code(line):
    """Return the one-time GitHub sign-in code printed on a gh output line."""
    if "code" not in line.lower():
        return None
    match = DEVICE_CODE.search(line)
    return match[0] if match else None


def create_app(github=None, data_root=None):
    """Context: Writers interact through a browser on their own computer.

    What it does: Serve the editor and its account-specific draft/publication actions.
    Purpose: Provide a small content interface without an externally hosted service.
    """
    gh = github or GitHub()
    token = secrets.token_urlsafe(32)
    stop = threading.Event()
    state = {
        "identity": None,
        "auth": {"running": False, "message": "", "code": ""},
        "store": None,
        "publisher": None,
        "auth_process": None,
    }
    publish_lock = threading.RLock()

    def connect():
        identity = gh.identity()
        login = identity["login"]
        if not state["identity"] or state["identity"]["login"] != login:
            store = Store(
                hashlib.sha256(gh.repository.lower().encode()).hexdigest()[:16]
                + "_"
                + login,
                data_root,
            )
            state.update(store=store, publisher=Publisher(gh, store, login))
        state["identity"] = identity
        return identity

    def resources():
        if not state["identity"]:
            raise ValueError("Connect your GitHub account first.")
        return state["store"], state["publisher"]

    def worker():
        # Publisher locks each job itself; holding publish_lock here would make
        # Publish/Remove/Resume wait for slow GitHub calls.
        while not stop.wait(8):
            store, publisher = state["store"], state["publisher"]
            if publisher:
                for job in store.all("jobs"):
                    if stop.is_set():
                        break
                    publisher.tick(job)

    @asynccontextmanager
    async def lifespan(app):
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        yield
        stop.set()
        process = state.get("auth_process")
        if process and process.poll() is None:
            process.terminate()
        thread.join(timeout=2)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.session_token = token
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"]
    )

    @app.middleware("http")
    async def local_guard(request, call_next):
        if request.url.path.startswith("/api/"):
            if not hmac.compare_digest(
                request.headers.get("x-writer-session", ""), token
            ):
                return JSONResponse(
                    {"detail": "Open the writer from its launch window."},
                    status_code=403,
                )
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse(
                    {"detail": "Only this writer window can make changes."},
                    status_code=403,
                )
            size = request.headers.get("content-length")
            if size and (not size.isdigit() or int(size) > 24 * 1024 * 1024):
                return JSONResponse(
                    {"detail": "Upload is too large or malformed."}, status_code=413
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse({"detail": friendly_error(exc)}, status_code=400)

    @app.exception_handler(GitHubError)
    async def github_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (
            (STATIC / "index.html")
            .read_text(encoding="utf-8")
            .replace("__SESSION__", token)
        )

    @app.get("/api/connection")
    def connection():
        try:
            return {"connected": True, **connect(), "auth": state["auth"]}
        except (GitHubError, FileNotFoundError, subprocess.TimeoutExpired) as exc:
            state["identity"] = None
            return {"connected": False, "message": str(exc), "auth": state["auth"]}

    @app.post("/api/connect")
    def login():
        if state["auth"]["running"]:
            return state["auth"]
        import shutil

        if not shutil.which("gh"):
            raise ValueError(
                "Install GitHub CLI first: https://cli.github.com/ . Then close and relaunch the writer."
            )
        state["auth"] = {
            "running": True,
            "message": "Starting GitHub browser sign-in…",
            "code": "",
        }

        def authenticate():
            try:
                # Keep the device code visible in the writer; credentials stay with gh.
                proc = subprocess.Popen(
                    [
                        "gh",
                        "auth",
                        "login",
                        "--hostname",
                        "github.com",
                        "--web",
                        "--git-protocol",
                        "https",
                        "--skip-ssh-key",
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                )
                state["auth_process"] = proc
                timer = threading.Timer(
                    300, lambda: proc.terminate() if proc.poll() is None else None
                )
                timer.daemon = True
                timer.start()
                proc.stdin.write("\n")
                proc.stdin.close()
                for line in proc.stdout:
                    code = device_code(line)
                    if code:
                        state["auth"]["code"] = code
                        state["auth"]["message"] = (
                            "A GitHub page opens in your browser. Enter the code"
                            " below there, then choose Authorize."
                        )
                proc.wait(timeout=305)
                timer.cancel()
                state["auth"]["code"] = ""
                state["auth"]["message"] = (
                    "Sign-in finished. Checking your connection…"
                    if proc.returncode == 0
                    else "Sign-in did not finish. Click Connect to GitHub to try again."
                )
            except Exception:
                state["auth"]["code"] = ""
                state["auth"]["message"] = (
                    "Sign-in did not finish. Click Connect to GitHub to try again."
                )
            finally:
                state["auth"]["running"] = False

        threading.Thread(target=authenticate, daemon=True).start()
        return state["auth"]

    @app.get("/api/articles")
    def articles():
        resources()
        tree = gh.tree(gh.head())
        folders = {}
        for path, sha in tree.items():
            match = re.fullmatch(re.escape(ROOT) + r"/([^/]+)/index.md", path)
            if match and match[1] != "events":
                folders[match[1]] = sha

        def read(folder):
            # Context: One malformed article must not hide every other article.
            # What it does: Report a broken article as a flagged list entry.
            # Purpose: Writers can keep working while a maintainer fixes it.
            try:
                article = parse_article(gh.blob(folders[folder]))
                if article.article_id != folder:
                    raise ValueError("Article identifier does not match its folder.")
                image_sha = tree.get(f"{ROOT}/{article.article_id}/image.webp")
                return {**article.model_dump(exclude={"delta"}), "image_sha": image_sha}
            except (ValueError, KeyError, UnicodeDecodeError, GitHubError) as exc:
                if isinstance(exc, TransientGitHubError):
                    raise
                return {
                    "article_id": folder,
                    "broken": True,
                    "date": "",
                    "message": "This article needs a maintainer to fix its format.",
                }

        with ThreadPoolExecutor(max_workers=8) as pool:
            result = list(pool.map(read, sorted(folders)))
        return sorted(result, key=lambda item: item["date"], reverse=True)

    @app.get("/api/articles/{article_id}")
    def open_article(article_id: str):
        store, _ = resources()
        allowed_paths(article_id)
        hashes, files = gh.files(article_id)
        md = files.get(f"{ROOT}/{article_id}/index.md")
        if not md:
            raise ValueError("This article is no longer published. Refresh the list.")
        article = parse_article(md)
        key = article_id
        existing = store.get("drafts", key)
        if existing:
            return existing
        draft = {
            "id": key,
            "article": article.model_dump(),
            "baseline": hashes,
            "image": base64.b64encode(
                files[f"{ROOT}/{article_id}/image.webp"]
            ).decode(),
            "updated": now(),
        }
        store.save("drafts", key, draft)
        return draft

    @app.get("/api/images/{sha}")
    def image(sha: str):
        resources()
        if not re.fullmatch("[a-f0-9]{40}", sha):
            raise ValueError("Invalid image.")
        return Response(gh.blob(sha), media_type="image/webp")

    @app.get("/api/drafts")
    def drafts():
        store, _ = resources()
        return store.all("drafts")

    @app.post("/api/drafts/new")
    def new_draft():
        store, _ = resources()
        key = uuid.uuid4().hex
        draft = {
            "id": key,
            "article": {
                "article_id": "",
                "title": "",
                "description": "",
                "image_alt": "",
                "tags": [],
                "date": now(),
                "delta": {"ops": [{"insert": "\n"}]},
            },
            "baseline": {},
            "image": "",
            "updated": now(),
        }
        return store.save("drafts", key, draft)

    @app.put("/api/drafts/{key}")
    def save_draft(key: str, payload: dict):
        store, _ = resources()
        article = payload.get("article", {})
        if not isinstance(article, dict) or len(json.dumps(article)) > 600000:
            raise ValueError("Draft is too large.")

        def change(previous):
            assert_draft_idle(store, key)
            previous["article"].update(
                {
                    k: article[k]
                    for k in ("title", "description", "image_alt", "tags", "delta")
                    if k in article
                }
            )
            previous["updated"] = now()

        return store.update("drafts", key, change)

    @app.put("/api/drafts/{key}/image")
    async def upload_image(key: str, request: Request):
        store, _ = resources()
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("Choose an image smaller than 15 MB.")
        from starlette.concurrency import run_in_threadpool

        image = await run_in_threadpool(process_image, bytes(data))
        encoded = base64.b64encode(image).decode()

        def change(draft):
            assert_draft_idle(store, key)
            draft["image"] = encoded
            draft["updated"] = now()

        store.update("drafts", key, change)
        return {"image": encoded}

    @app.delete("/api/drafts/{key}")
    def discard(key: str):
        store, _ = resources()
        with store.lock:
            assert_draft_idle(store, key)
            store.delete("drafts", key)
        return {"ok": True}

    @app.post("/api/preview")
    def preview(payload: dict):
        article = payload["article"]
        return {"html": render_body(article["delta"])}

    @app.post("/api/publish/{key}")
    def publish(key: str):
        with publish_lock:
            identity = connect()
            if not identity["can_publish"]:
                raise ValueError(
                    "Ask a MEETWEEN repository administrator to invite your GitHub account as a writer."
                )
            store, publisher = resources()
            with store.lock:
                draft = store.get("drafts", key)
                if not draft:
                    # A repeated click after successful publication returns its existing job.
                    job = next(
                        (
                            j
                            for j in reversed(store.all("jobs"))
                            if j.get("draft_id") == key
                        ),
                        None,
                    )
                    if job:
                        return public_job(job)
                    raise ValueError("Draft not found.")
                data = draft["article"]
                if not data["article_id"]:
                    data["article_id"] = new_id(data["title"])
                    data["date"] = now()
                    store.save("drafts", key, draft)
                article = Article(**data)
                if not draft["image"]:
                    raise ValueError("Choose the article image before publishing.")
                files = encode_files(
                    article_files(article, base64.b64decode(draft["image"]))
                )
                job = publisher.start(
                    article.article_id,
                    files,
                    draft["baseline"],
                    "edit" if draft["baseline"] else "publish",
                    key,
                )
                return public_job(job)

    @app.post("/api/remove/{key}")
    def remove(key: str):
        with publish_lock:
            if not connect()["can_publish"]:
                raise ValueError("You need repository write access.")
            store, publisher = resources()
            with store.lock:
                draft = store.get("drafts", key)
                if not draft or not draft["baseline"]:
                    raise ValueError("Open the published article before removing it.")
                paths = allowed_paths(draft["article"]["article_id"])
                if set(draft["baseline"]) != paths:
                    raise ValueError(
                        "Unexpected article files. Ask a maintainer for help."
                    )
                # Preserve the actual published content, not unsaved edits, for
                # restoration. It is stored with the new job in one write so the
                # background worker never sees the job without it.
                restore_files = encode_files(
                    {p: gh.blob(sha) for p, sha in draft["baseline"].items()}
                )
                job = publisher.start(
                    draft["article"]["article_id"],
                    dict.fromkeys(paths),
                    draft["baseline"],
                    "remove",
                    key,
                    extra={"restore_files": restore_files},
                )
                return public_job(job)

    @app.get("/api/jobs")
    def jobs():
        store, _ = resources()
        return [public_job(j) for j in reversed(store.all("jobs"))]

    @app.post("/api/jobs/{key}/resume")
    def resume(key: str):
        with publish_lock:
            connect()
            _, publisher = resources()
            return public_job(publisher.resume(key))

    @app.post("/api/jobs/{key}/restore")
    def restore(key: str):
        with publish_lock:
            if not connect()["can_publish"]:
                raise ValueError("You need repository write access.")
            store, publisher = resources()
            job = store.get("jobs", key)
            if not job or job["action"] != "remove" or job["status"] != "live":
                raise ValueError("Only completed removals can be restored.")
            return public_job(
                publisher.start(job["article_id"], job["restore_files"], {}, "restore")
            )

    app.mount("/assets", StaticFiles(directory=STATIC), name="assets")
    return app


def public_job(job):
    return {
        k: v for k, v in job.items() if k not in ("files", "baseline", "restore_files")
    }


def assert_draft_idle(store, key):
    if any(
        job.get("draft_id") == key and job["status"] not in ("live", "failed")
        for job in store.all("jobs")
    ):
        raise ValueError(
            "Wait for this publication to finish before changing its draft."
        )
