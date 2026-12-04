# MEETWEEN website

This repository builds the public [MEETWEEN website](https://www.meetween.eu/) with Hugo. GitHub Actions builds changes to `main`, and GitHub Pages hosts the generated website.

## For writers: start here

**Easiest:** open [Claude](https://claude.ai), attach [docs/writer-assistant.md](docs/writer-assistant.md) (or paste its contents), and write "Please guide me through the MEETWEEN Writer." Claude then walks you through every step below.

Use the local writer to create and manage **Updates** articles. It opens in your browser and keeps drafts on your computer. You do not need to edit code or manage branches.

**You do not need to install Python, uv or GitHub CLI yourself.** The launcher checks for the tools, downloads missing ones and prepares the writer automatically. The first launch needs an internet connection and may take a few minutes.

1. Ask Thomas for a GitHub invitation and accept it using your own account.
2. Install **Git** if needed; the [beginner guide](docs/writers.md#first-time-setup) gives macOS and Windows instructions.
3. Open Terminal (macOS) or PowerShell (Windows) and clone the repository:

```sh
git clone https://github.com/Meetween/meetween.github.io.git
```

4. Launch directly from the same terminal. There is no need to change folders:

**macOS:**

```sh
bash meetween.github.io/scripts/start-writer.sh
```

**Windows (PowerShell):**

```powershell
& ".\meetween.github.io\Start Writer.bat"
```

5. Keep the terminal open. When the editor opens, click **Connect to GitHub** and follow the browser sign-in.

For later sessions, run only the launcher command from the folder where you cloned the repository. The launcher updates the writer automatically. You can also open **Start Writer.command** (macOS) or **Start Writer.bat** (Windows) inside the repository folder.

The [beginner guide](docs/writers.md) explains how to open a terminal, find your cloned folder, update the application, sign in and recover from errors. No administrator password is needed by the writer launcher; installing Git or using a managed work computer may require IT help.

## Who this repository is for

- **Writers:** [setup, writing, editing, removal and recovery](docs/writers.md).
- **Maintainers:** [architecture, checks, repository policy and release testing](docs/writer-development.md).
- **Website developers:** the existing npm/Hugo toolchain builds the public website. Use Hugo extended 0.123.0 and Node.js 20, then `npm ci` and `npm run dev` or `npm run build`.

## Main workflows

- **Write articles:** open **Start Writer.command** (macOS) or **Start Writer.bat** (Windows); no additional hosting or database.
- **Validate content:** `uv run meetween-validate`.
- **Test the writer:** `uv sync --locked --group dev`, then `uv run pytest`.
- **Deploy:** merge a checked change into `main`; the existing GitHub Actions workflow deploys to GitHub Pages. Feature branches do not automatically deploy.

## Documentation map

- [Writer guide](docs/writers.md)
- [Writer development and release checklist](docs/writer-development.md)
- [Original Hugoplate template documentation](docs/hugoplate-template.md)

The writer publishes through each person's own GitHub account. Submitted article files are public in this repository; unfinished local drafts are not uploaded until publication is confirmed.
