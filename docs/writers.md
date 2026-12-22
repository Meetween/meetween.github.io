# Writing MEETWEEN Updates

> **Prefer step-by-step help?** Give [writer-assistant.md](writer-assistant.md) to Claude (claude.ai) and ask it to guide you. It walks you through setup, writing and publishing one step at a time.

## Purpose

**Context:** Updates is the website's collection of articles. The public website is hosted by GitHub Pages.

**What it does:** This local application lets you write articles in a browser. Publishing sends the selected article to GitHub, where an automated job builds and deploys the website (GitHub Actions).

**Purpose:** You can manage articles without editing website code, working with branches, or running a separate hosting service.

## First-time setup

### 1. Install Git and clone the website repository

Ask Thomas or another MEETWEEN repository administrator to invite **your own GitHub account** with permission to publish. If you do not have an account, create one at [github.com/signup](https://github.com/signup), give the administrator your username, and accept their invitation. Do not share accounts or tokens.

**Git** downloads a working copy of the website's files to your computer (cloning). It also lets your technical contact help you update the application later. Install it once:

- **macOS:** press **Command+Space**, type **Terminal**, and press Return. Type `git --version` and press Return. If macOS offers to install its Command Line Tools, choose **Install**, wait for completion, then run `git --version` again. If it already prints a version, Git is ready. Managed work computers may require IT assistance.
- **Windows:** install Git from [git-scm.com/download/win](https://git-scm.com/download/win), keeping the installer's default options. Close any old terminal windows. Open the Start menu, type **PowerShell**, and open it. Type `git --version` and press Enter; a version number confirms installation.

In that terminal, run:

```sh
git clone https://github.com/Meetween/meetween.github.io.git
```

This creates a folder named `meetween.github.io` in the terminal's current location. Keep this terminal open for the next command. You do not need to type `cd` or move to the new folder.

If the folder already exists, do not delete it or clone over it. Open the existing folder and use its launcher, or ask your technical contact for help. They will supply the correct branch if testing an unreleased version; ordinary writers use the released default branch.

### 2. Open the launcher for your computer

From the same terminal used for cloning, run the command for your computer:

**macOS:**

```sh
bash meetween.github.io/scripts/start-writer.sh
```

**Windows (PowerShell):**

```powershell
& ".\meetween.github.io\Start Writer.bat"
```

The launcher finds the repository folder automatically. You may instead open the `meetween.github.io` folder in Finder/File Explorer and double-click **Start Writer.command** (macOS) or **Start Writer.bat** (Windows).

On Windows, the batch launcher runs the included PowerShell setup for this process only; it does not change the machine's saved execution policy. If your organisation blocks scripts, ask IT to approve the launcher rather than changing system policy.

The launcher reuses tools already available on your computer. For missing tools, it downloads verified releases of **uv** (which prepares Python) and **GitHub CLI** (which handles sign-in). It installs them in your own user folder, without administrator access. uv then downloads Python and the writer's required packages automatically. You do not need Homebrew, Git, Node.js, a Python installation or individual library installation commands.

The first launch needs internet access to GitHub and Python package/download services. It may take several minutes; leave the window open while download messages appear. Later launches reuse the installed tools and environment. The launcher does not upgrade tools you already installed.

When setup finishes, the writer opens in your web browser. If it does not, copy the `http://127.0.0.1:…` address printed in the terminal into your browser's address bar. This address runs on your computer; it is not the public website.

Keep the terminal/console window open while writing. To stop the application, return to that window and press **Control+C**. Saved drafts remain on your computer.

### macOS Terminal alternative

If double-clicking does not work:

1. Press **Command+Space**, type **Terminal**, and press Return.
2. Type `cd` followed by one space. Do not press Return yet.
3. Drag the **cloned `meetween.github.io` folder** from Finder into the Terminal window. Its location appears automatically, including any spaces in the folder name.
4. Press Return. You have now told Terminal to work in that folder.
5. Copy this command, paste it into Terminal, and press Return:

```sh
bash scripts/start-writer.sh
```

Use the same steps for later writing sessions if you prefer Terminal.

### Windows terminal alternative

If you prefer a command or need to report an error:

1. Open the cloned `meetween.github.io` folder in File Explorer.
2. Click the address bar, type `cmd`, and press Enter. A command window opens in the correct folder.
3. Type the following and press Enter:

```bat
"Start Writer.bat"
```

### 3. Connect your GitHub account

In the writer, click **Connect to GitHub**. A GitHub page opens in your browser, and the writer shows a one-time code in large letters (for example `7405-4800`). The code is already copied, so you can paste it into the GitHub page. Choose **Continue**, then **Authorize github**, and return to the writer. Use the same account that received the repository invitation, and sign in to github.com in that browser first if asked. When connected, your GitHub username appears at the top of the editor.

If automatic sign-in does not finish, ask your technical contact for help and send the message displayed by the writer. You do not need to generate, copy or share an access token.

Credentials must be stored in your operating system's credential store. The writer checks this automatically. If it reports a credential-store issue, ask your technical contact to enable macOS Keychain or Windows Credential Manager and reconnect. Do not select insecure/plaintext storage.

### Next time

Open the same cloned folder and double-click **Start Writer.command** (macOS) or **Start Writer.bat** (Windows). You do not need to reinstall the tools or create a new account. Reconnect only if GitHub asks you to.

### Updating the application

Updates are automatic. Each time you start the writer, the launcher checks for a newer version and installs it ("Checking for writer updates…"). If you are offline, it continues with the version already on your computer.

The automatic update is skipped if files in the folder were changed on this computer. If you see "automatic update skipped", send the message to your technical contact; do not delete or reset files.

### If setup fails

- **Download/network error:** check your internet connection and run the same launcher again. Incomplete tool downloads are not installed.
- **The console window says setup failed:** keep it open and copy the error message to your technical contact. The launchers leave failure messages visible.
- **No permission or organisation restriction:** contact IT. The launcher should not ask for an administrator password or require global security changes.
- **Files or launcher missing:** confirm that you cloned the version your technical contact supplied and are looking inside `meetween.github.io`.
- **A writer is already running:** use its existing browser window, or stop its terminal with Control+C before opening another copy.

## Practise in TEST mode

To try the writer without affecting the real website, open **Start Writer (TEST).command** (macOS) or **Start Writer (TEST).bat** (Windows), or add `--test` to the launcher command. An orange **TEST MODE** bar appears, and articles are published to the test site (`https://www.meetween.eu/meetween-staging/`) instead of www.meetween.eu. TEST mode needs a separate invitation to the `Meetween/meetween-staging` repository. Use placeholder text and images only: the test site is public and is reset from time to time. TEST drafts and history are kept apart from real ones.

## Write and preview

Choose **New article**, then fill in:

1. **Title:** the article heading.
2. **Main image:** one JPEG, PNG or WebP under 15 MB. Export iPhone HEIC photos as JPEG first. The application resizes the image and removes camera metadata.
3. **Image description:** a brief description for people using software that reads pages aloud.
4. **Preview text:** the short introduction shown on the Updates card.
5. **Tags:** optional topics, separated by commas.
6. **Article text:** use the toolbar for section headings, bold, italic, links and lists. To add a **YouTube video**, paste its link, or the code from YouTube's **Share → Embed**, on a line by itself: the website shows a video player there (the preview shows a link instead). Other embedded content, additional images and raw HTML are not supported.

Changes are automatically saved on this computer. **Save draft** saves immediately. Wait for “Saved on this computer” before closing the application. Local drafts are not shared between computers or writers and are not backed up to GitHub.

**Preview** displays the card and article content. This is a local preview, not an exact rendering of every Hugo style. The full website build is checked before publication.

## Publish

Click **Publish article** and read the confirmation. After you confirm, the article text and image are uploaded to the **public** GitHub repository. An article submitted for checking is public on its publication branch even before it appears on the website. Only keep material suitable for public release in a publication request.

The application automatically creates a separate proposed change (a pull request), waits for validation, and merges it when allowed. You do not need to use GitHub's interface for normal publication.

Keep the application running until **Live** appears. You can close it earlier: its progress is saved, but it will not advance publication again until you reopen it and connect the same account.

The status distinguishes checking, deploying and live. “Deploying” means the article has been accepted into the website source, but the public site has not yet been confirmed updated. **Open live website** appears after successful deployment.

## Edit, remove and restore

In **Manage articles**, open a published article to edit it. This creates a local draft. If you already have a draft of that article, it opens instead so your changes are preserved. To start again from the latest published article, discard the local draft, refresh the list and reopen the published article.

A new article's web address is made from its title when you first publish it, for example `https://www.meetween.eu/updates/my-article-title/`. If that address is already used, `-2` (or `-3`, …) is added. Editing a title later keeps the existing address and original publication date, so shared links keep working. Publishing changes follows the same checks as a new article.

**Discard local draft** removes only unsent changes. **Remove published article** removes the article from the website after confirmation and deployment. Removed articles remain readable in the public GitHub history, so never publish anything that must stay private. In **Publication history**, a completed removal has a **Restore article** button. Its original published files are saved on the computer that performed the removal. GitHub history also retains the files; a maintainer can restore them if local application data is lost.

## When something goes wrong

- **No write access:** ask the repository administrator to invite the account shown in the app.
- **Another writer changed this article:** your draft is preserved. Ask your technical contact to help compare it with the published version. Never force an overwrite.
- **Website validation failed:** the article is not live. Open the linked GitHub request for details; ask a maintainer to diagnose it. Resume after the problem is resolved.
- **Deployment failed:** the article may already be merged. Do not create a second copy. Ask a maintainer to rerun the deployment, then use **Resume** in publication history.
- **Lost connection or closed app:** reconnect using the same GitHub account. Publication history retains the request and resumes unfinished work. Failed requests require **Resume**.
- **Expired sign-in:** reconnect to GitHub. No article content needs to be re-entered.

New published articles must be written after this feature is deployed to `main`; the application cannot publish before its validation workflow exists there.
