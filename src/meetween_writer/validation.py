"""Validate article bundles and the boundaries of writer publication requests."""

import argparse
import re
import subprocess
from pathlib import Path

from PIL import Image

from .content import ROOT, parse_article
from .publishing import allowed_paths


def validate_articles(root: Path):
    folder = root / ROOT
    if not folder.exists():
        return
    ids = set()
    for child in folder.iterdir():
        if not child.is_dir() or child.name == "events":
            continue
        files = {p.name for p in child.iterdir()}
        if files != {"index.md", "image.webp"}:
            raise ValueError(f"{child.name}: expected only index.md and image.webp.")
        article = parse_article((child / "index.md").read_bytes())
        if article.article_id != child.name or article.article_id in ids:
            raise ValueError(
                f"{child.name}: article identifier must match its folder and be unique."
            )
        ids.add(article.article_id)
        with Image.open(child / "image.webp") as image:
            image.verify()
        with Image.open(child / "image.webp") as image:
            if image.format != "WEBP" or max(image.size) > 2000 or image.getexif():
                raise ValueError(
                    f"{child.name}: image must be a processed WebP without EXIF metadata."
                )


def validate_diff(root: Path, base: str, head: str):
    if not re.fullmatch(r"[a-f0-9]{40}", base) or not re.fullmatch(
        r"[a-f0-9]{40}", head
    ):
        raise ValueError("Validation needs exact Git commit identifiers.")
    output = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout
    paths = {p.decode() for p in output.split(b"\0") if p}
    if not paths:
        raise ValueError("The publication is empty.")
    ids = {
        p.split("/")[3]
        for p in paths
        if p.startswith(ROOT + "/") and len(p.split("/")) == 5
    }
    if len(ids) != 1 or not paths <= allowed_paths(next(iter(ids))):
        raise ValueError(
            "A writer publication may change only one article and its image."
        )
    # Disallow symlinks/submodules so a bundle cannot point elsewhere in the repository.
    tree = subprocess.run(
        ["git", "ls-tree", "-r", head, "--", *sorted(paths)],
        cwd=root,
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    if any(line.split()[0] != "100644" for line in tree.splitlines()):
        raise ValueError(
            "Articles must contain regular files, without symlinks or executable files."
        )


def main():
    parser = argparse.ArgumentParser(description="Validate MEETWEEN article bundles.")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--writer-base")
    parser.add_argument("--writer-head")
    args = parser.parse_args()
    if args.writer_base or args.writer_head:
        if not args.writer_base or not args.writer_head:
            parser.error("Both writer commit identifiers are required.")
        validate_diff(args.root, args.writer_base, args.writer_head)
    validate_articles(args.root)
    print("MEETWEEN articles validated.")


if __name__ == "__main__":
    main()
