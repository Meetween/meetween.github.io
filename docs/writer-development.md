# Writer implementation and verification

## Context, operation and purpose

**Context:** The repository remains a Hugo site. Writers need a constrained content interface without a hosted application or database.

**What it does:** A Python package serves bundled Quill 2.0.3 assets on a loopback address. It converts supported text fragments and formatting (Quill Delta) into escaped Markdown, processes one image, and constructs GitHub commits through the signed-in user's GitHub CLI. GitHub builds and deploys the resulting static pages.

**Purpose:** Content publication stays separate from local development files. No application endpoint runs Git commands against the user's checkout, switches its branch or stages local changes.

## Layout and interfaces

The package lives in `src/meetween_writer`. Content conversion is shared by the editor and validation CLI. The local service uses a random session header and same-origin enforcement, with no public binding or hosted endpoints. It does not accept a repository URL from the browser.

An article bundle contains `index.md` and `image.webp`. Its YAML metadata includes `article_id`, title, description, image description, tags, a timezone-aware publication date, `image: image.webp`, `draft: false`, and `writer_delta`. The body must match conversion of that Delta. Treat the writer as the source of article text; hand-editing generated Markdown alone is deliberately rejected.

**Videos.** A body line containing only a YouTube link, or YouTube's `<iframe>` embed code, converts to `{{< writer-video id="…" >}}` (`content.youtube_id` extracts and checks the 11-character id; nothing else from the line is kept). This is the only template command an article may contain: typed `{{`/`}}` is still rejected, and `layouts/shortcodes/writer-video.html` re-checks the id. The shortcode uses the theme's lazy `youtube-lite` player with `nocookie` (youtube-nocookie.com), so YouTube loads only when a reader presses play. The editor preview shows a link instead of a player.

Local records are JSON files written atomically through `platformdirs` under the user data directory, namespaced by repository and GitHub login. `drafts` retain article content, the original remote file identifiers and the processed image; `jobs` retain submitted files, branch/request/commit identifiers, status and removal restoration files. No credentials are stored in these records. Images and drafts may be large: do not log their payloads.

The local `/api/` routes cover connection, drafts, images, preview, published articles and publication jobs. Every request requires the launch session secret. They are internal to the bundled client, not a general public API. Creating publication jobs freezes submitted file data; subsequent publication steps use that snapshot.

## Development

```sh
uv sync --locked --group dev
uv run pytest
uv run meetween-validate
node --check src/meetween_writer/static/writer.js
uv run meetween-writer
```

Node.js is needed only for website development and optional JavaScript checks, not by writers. The vendored Quill files come from the npm `quill@2.0.3` distribution; its license is beside the assets. Re-vendor explicitly when upgrading and test content round trips. Runtime assets never load from a CDN.

Use Hugo **extended 0.123.0**, Node.js 20 and the locked npm dependencies for the production build. The existing Hugo theme uses APIs that newer Hugo releases have changed. `npm run build` must run with the pinned Hugo on PATH. Avoid changing the theme or build toolchain as part of content publication.

## Publication checks and repository policy

`writer-validation.yml` runs tests, article validation and a production Hugo build for pull requests to `main`, without deploying. The application waits only for this workflow before merging. `writer-windows.yml` runs the first-launch setup (under Windows PowerShell 5.1, as `Start Writer.bat` does) and the writer tests on Windows; it is triggered only by pull requests that change the writer, launchers or dependencies, so article publications never wait for it. Requests with a `writer/` source branch additionally permit only one article bundle's files. A text-only edit is allowed; unchanged images need not appear in a Git diff. Local application checks also verify the submitted files' contents before merging.

Publication creates atomic tree/commit objects and a branch from current `main`. It checks the original article file identifiers to prevent overwriting another writer. If unrelated main changes arrive, it merges current main into the publication branch without force-pushing and waits for fresh checks. Merging pins the submitted head SHA and respects GitHub's rules. Deployment tracking accepts a successful deployment of the merge commit or a later descendant that includes it. A failed deployment never reports Live.

**Administrator prerequisite for strict concurrent-publication guarantees:** protect `main` with required pull requests, require `writer-validation`, require the branch to be up to date before merging, and disable force pushes/deletion. Do not bypass reviews or rules in the application. The app checks the base immediately before merging, but GitHub's merge API conditions only on the head SHA; strict up-to-date checks close the remaining race if main changes between that check and merge. These repository settings require an administrator and are not changed by this implementation. If an organisation requires human review, the automatic merge will stop until its requirements are met.

GitHub CLI's browser sign-in can have permissions broader than this repository. Each writer uses their own account with repository write access; do not distribute a shared token. The app rejects CLI plaintext/environment credential sources and checks the active account before advancing jobs.

Normal publishing uses the writer's user credential, so GitHub workflow events are triggered normally. Do not replace it with a workflow's `GITHUB_TOKEN` without revisiting event-trigger restrictions.

## End-to-end release checklist

Use a disposable repository containing this implementation and workflows, with Actions enabled and GitHub Pages configured to deploy from Actions:

```sh
uv run meetween-writer --repository YOUR-ACCOUNT/WRITER-TEST --site-url https://YOUR-ACCOUNT.github.io/WRITER-TEST
```

Verify the exact test target in the connection banner before publishing. The repository override isolates local state and remote requests. Test with a non-administrator writer account and the same branch protections intended for production.

1. On macOS and Windows, obtain a clean ZIP, install uv/gh, sign in, create a draft, close and reopen, upload an image and preview it.
2. Publish; observe validation, merge, deployment and Live. Check that a repeated click does not create another publication.
3. Edit text without changing the image, then edit title and image. Verify stable address, original date and metadata.
4. Remove and restore the article through publication history.
5. Simulate conflicting writers, unrelated main changes, blocked merges, disconnected networking, app shutdown during checking and a failed deployment. Resolve and resume without duplicate articles.
6. Check the website at desktop, tablet and phone widths, including pagination, empty state, archive, redirect and keyboard focus.

Production acceptance requires completing this checklist. Local automated tests use fake GitHub responses and a disposable local Git repository; they intentionally do not create remote branches, pull requests or deployments.

## Documentation convention

Keep the root README an orientation page, with writer launch first. Explain unfamiliar components through Context / What it does / Purpose and introduce terminology after its meaning, following the personal AGENTS.md instructions. Detailed writer steps live in `docs/writers.md`; maintainer workflows live here.

## First-run launchers

Writers open the root macOS `.command` or Windows `.bat` launcher. Both run the setup script for that platform, which bootstraps the pinned uv version from `scripts/uv-version` if uv is missing. Downloads are verified against official release SHA-256 checksums. Existing tools are reused. The launchers execute `uv run --locked --no-dev meetween-setup` from the repository root; Python and dependencies are resolved by uv.

`meetween_writer.bootstrap` installs a pinned official GitHub CLI executable only when gh is missing from PATH, without extracting arbitrary archive paths or changing machine-wide settings. It prepends the user-owned binary folder to the child process PATH so browser sign-in can find gh. macOS defaults to the user's Library cache; Windows uses LocalAppData. `MEETWEEN_WRITER_TOOL_DIR` overrides this folder for isolated setup tests. No writer needs to edit it.

The Windows batch file uses a process-scoped PowerShell execution-policy override to run the shipped script. It does not change the saved policy. Corporate policy can still block it; instructions direct writers to IT rather than teaching global policy changes. Re-check both platforms' clean-machine onboarding before rollout. The launchers prepare software, not GitHub accounts or collaborator invitations, and they do not publish anything merely by starting.

## Launcher updates

Both launchers run `git pull --ff-only origin main` before starting, then restart themselves if anything changed. They skip the update (and say so) when the folder is not a Git clone, the checkout is not on `main`, tracked files have local changes, or the network is unavailable. Maintainers working on another branch are therefore never updated behind their back. The bash launchers keep all logic inside a function or block that is fully read before execution, and `Start Writer.bat` wraps its commands in one parenthesised block, so an update that rewrites a launcher while it runs is safe. `.gitattributes` keeps `.bat` files in CRLF and shell launchers in LF.

## Staging (test site) and the change process

**Two repositories, one codebase.** `Meetween/meetween.github.io` is the live site (www.meetween.eu). `Meetween/meetween-staging` is a public test copy served at `https://www.meetween.eu/meetween-staging/` (because the organization's Pages domain is www.meetween.eu) until a `staging` CNAME to `meetween.github.io` exists at the DNS provider (Hover); then set its Pages custom domain to `staging.meetween.eu`. Its Pages settings must use **GitHub Actions** as the source and **Enforce HTTPS** (otherwise the build's base URL is `http://` and browsers block the styles on the https site). Writers and testers use placeholder content only; staging content is disposable.

**How staging differs.** `hugo.yml` copies `config-staging.toml` to `config/production/hugo.toml` when it runs outside the production repository. The build stays a _production_ build (PurgeCSS, fingerprinting and minification identical to the live site, which a Hugo `staging` environment would not give with this theme), with these overrides: `params.staging = true` (TEST SITE bar and `noindex` from `layouts/partials/basic-seo.html`, `Disallow: /` from `layouts/robots.txt`) and an empty `google_tag_manager` (no analytics). Never commit a `config/production/` directory: it would apply to the live site.

**Writer TEST mode.** `--test` (or the `Start Writer (TEST)` launchers) targets the staging repository; the site address comes from the staging repository's Pages settings, so a later custom domain needs no release. Local drafts, jobs and the launch lock are separate per repository. Testers need write access to the staging repository (direct invitation; writers are outside collaborators, not organization members, so they gain no access to other Meetween repositories).

**Change process for code, design and configuration:**

1. Work on a branch.
2. `scripts/deploy-staging.sh <branch>` force-pushes that commit to staging `main` (your own SSH/HTTPS sign-in; pushing workflow files needs SSH or a token with the `workflow` scope). It resets staging, including test articles.
3. Check the test site and, where relevant, the Writer in TEST mode.
4. Open a pull request to production `main`; `writer-validation` must pass (and `writer-windows` runs when writer files change). Merge.

**Protection of production `main` (ruleset).** Changes require a pull request (no approvals, so the Writer can merge its own article requests) and a passing `writer-validation` check on an up-to-date branch; force pushes and deletion are blocked. Organization owners and repository admins can bypass in an emergency; GitHub records every bypass. Staging has no rules: it is a sandbox that `deploy-staging.sh` overwrites.
