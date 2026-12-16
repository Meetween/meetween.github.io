"""Article conversion shared by the editor and repository validation."""

from __future__ import annotations

import base64
import io
import re
import unicodedata
import warnings
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlparse

import bleach
import yaml
from markdown_it import MarkdownIt
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, field_validator

ROOT = "content/english/updates"
# An article identifier is its web address under /updates/: lowercase words
# joined by hyphens. Older articles carry an eight-character suffix; both forms
# remain valid so published addresses never change.
ID_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_ID_LENGTH = 80
# Addresses already used by the site under /updates/.
RESERVED_IDS = frozenset({"events", "page"})


def valid_article_id(value: str) -> bool:
    return (
        bool(ID_PATTERN.fullmatch(value))
        and len(value) <= MAX_ID_LENGTH
        and value not in RESERVED_IDS
    )


MAX_IMAGE_BYTES = 15 * 1024 * 1024


class Article(BaseModel):
    article_id: str
    title: str = Field(min_length=1, max_length=180)
    description: str = Field(min_length=1, max_length=500)
    image_alt: str = Field(min_length=1, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=10)
    date: str
    delta: dict

    @field_validator("article_id")
    @classmethod
    def valid_id(cls, value):
        if not valid_article_id(value):
            raise ValueError("Invalid article identifier.")
        return value

    @field_validator("title", "description", "image_alt")
    @classmethod
    def plain_text(cls, value):
        value = value.strip()
        if not value or any(c in value for c in ("<", ">", "{{", "}}")):
            raise ValueError("Use plain text, without HTML or template commands.")
        return value

    @field_validator("date")
    @classmethod
    def valid_date(cls, value):
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None:
            raise ValueError("Publication date must include its timezone.")
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values):
        return list(dict.fromkeys(cls.plain_text(t) for t in values if t.strip()))

    @field_validator("delta")
    @classmethod
    def valid_delta(cls, value):
        delta_markdown(value)
        return value


def new_id(title: str, taken=frozenset()) -> str:
    """Context: The identifier becomes the article's public web address.

    What it does: Turn the title into lowercase words joined by hyphens, adding
    -2, -3… only when that address is already used or reserved.
    Purpose: Readable addresses such as /updates/lorem-ipsum/ that stay unique.
    """
    slug = (
        unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")[:65].rstrip("-") or "article"
    candidate, number = slug, 2
    while candidate in taken or candidate in RESERVED_IDS:
        candidate, number = f"{slug}-{number}", number + 1
    return candidate


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def escape_markdown(text: str) -> str:
    if "{{" in text or "}}" in text:
        raise ValueError("Template commands are not supported in articles.")
    return (
        re.sub(r"([\\`*_{}\[\]()#+.!>|~-])", r"\\\1", text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
EMBED_HOSTS = YOUTUBE_HOSTS | {"youtube-nocookie.com", "www.youtube-nocookie.com"}
IFRAME = re.compile(
    r"""<iframe\b[^<>]*?\ssrc=["']([^"'<>\s]+)["'][^<>]*>\s*</iframe>""",
    re.IGNORECASE,
)
# The one template command articles may contain; only delta_markdown writes it.
VIDEO_SHORTCODE = re.compile(r'^\{\{< writer-video id="([A-Za-z0-9_-]{11})" >\}\}$')


def youtube_id(text: str) -> str | None:
    """Context: Writers add a video by pasting a YouTube link, or YouTube's own
    embed code, on a line by itself.

    What it does: Return the 11-character video identifier, or None.
    Purpose: Only the identifier reaches the website; pasted code never does.
    """
    text = text.strip()
    match = IFRAME.fullmatch(text)
    if match:
        text = match[1]
        hosts = EMBED_HOSTS
    else:
        hosts = YOUTUBE_HOSTS | {"youtu.be"}
    if any(c.isspace() for c in text):
        return None
    url = urlparse(text)
    if url.scheme not in ("https", "http") or url.hostname not in hosts:
        return None
    parts = url.path.strip("/").split("/")
    if url.hostname == "youtu.be" and len(parts) == 1:
        candidate = parts[0]
    elif len(parts) == 2 and parts[0] in ("embed", "shorts", "live"):
        candidate = parts[1]
    elif parts == ["watch"] and not match:
        values = [v for k, v in parse_qsl(url.query) if k == "v"]
        candidate = values[0] if len(values) == 1 else ""
    else:
        return None
    return candidate if YOUTUBE_ID.fullmatch(candidate) else None


def video_line(video: str) -> str:
    return f'{{{{< writer-video id="{video}" >}}}}'


def video_url(video: str) -> str:
    return f"https://www.youtube.com/watch?v={video}"


def delta_markdown(delta: dict) -> str:
    """Context: Quill supplies text fragments and their formatting (a Delta).

    What it does: Convert only supported text and formatting to Markdown.
    Purpose: Article files stay readable without allowing embedded code or images.
    """
    ops = delta.get("ops") if isinstance(delta, dict) else None
    if not isinstance(ops, list) or not 1 <= len(ops) <= 10000:
        raise ValueError("The article body is missing or too large.")
    lines, current, raw, total, has_text = [], "", "", 0, False
    for op in ops:
        if (
            not isinstance(op, dict)
            or set(op) - {"insert", "attributes"}
            or not isinstance(op.get("insert"), str)
        ):
            raise ValueError(
                "Only text, links and lists are supported in the article body."
            )
        text, attrs = op["insert"], op.get("attributes", {})
        if not isinstance(attrs, dict) or set(attrs) - {
            "bold",
            "italic",
            "link",
            "header",
            "list",
        }:
            raise ValueError("Unsupported article formatting.")
        if attrs.get("header") not in (None, 2, 3) or attrs.get("list") not in (
            None,
            "bullet",
            "ordered",
        ):
            raise ValueError("Use section headings or ordinary lists.")
        has_text = has_text or bool(text.strip())
        if any(
            name in attrs and not isinstance(attrs[name], bool)
            for name in ("bold", "italic")
        ):
            raise ValueError("Invalid bold or italic formatting.")
        total += len(text)
        if total > 150000:
            raise ValueError("Article body is too long.")
        fragments = text.split("\n")
        for i, fragment in enumerate(fragments):
            spaces = re.fullmatch(r"(\s*)(.*?)(\s*)", fragment, re.DOTALL)
            leading, middle, trailing = spaces.groups()
            rendered = escape_markdown(middle)
            if rendered:
                if attrs.get("bold"):
                    rendered = "**" + rendered + "**"
                if attrs.get("italic"):
                    rendered = "*" + rendered + "*"
                if attrs.get("link"):
                    link = attrs["link"]
                    if (
                        not isinstance(link, str)
                        or urlparse(link).scheme not in ("https", "http", "mailto")
                        or any(c in link for c in "\n\r<>")
                    ):
                        raise ValueError(
                            "Links must start with https://, http:// or mailto:."
                        )
                    rendered = f"[{rendered}](<{link}>)"
            current += leading + rendered + trailing
            raw += fragment
            if i < len(fragments) - 1:
                prefix = "#" * attrs["header"] + " " if attrs.get("header") else ""
                if attrs.get("list"):
                    prefix = "- " if attrs["list"] == "bullet" else "1. "
                video = None if prefix else youtube_id(raw)
                if video:
                    lines.append((video_line(video), False))
                else:
                    # Indentation would start a Markdown code block and trailing
                    # spaces a hard line break; neither is an editor format.
                    lines.append((prefix + current.strip(), bool(attrs.get("list"))))
                current = raw = ""
    if current.strip():
        video = youtube_id(raw)
        lines.append((video_line(video) if video else current.strip(), False))
    if not has_text:
        raise ValueError("Write the article body before publishing.")
    result = ""
    for i, (line, is_list) in enumerate(lines):
        result += line + (
            "\n" if is_list and i + 1 < len(lines) and lines[i + 1][1] else "\n\n"
        )
    return result.strip() + "\n"


def render_body(delta: dict) -> str:
    # The editor preview cannot play videos; show a link where each one goes.
    markdown = "\n".join(
        f"▶ **YouTube video** (plays on the website): [{url}](<{url}>)"
        if (match := VIDEO_SHORTCODE.fullmatch(line)) and (url := video_url(match[1]))
        else line
        for line in delta_markdown(delta).split("\n")
    )
    html = MarkdownIt("commonmark", {"html": False}).render(markdown)
    return bleach.clean(
        html,
        tags={"p", "br", "h2", "h3", "strong", "em", "a", "ul", "ol", "li"},
        attributes={"a": ["href"]},
        protocols={"https", "http", "mailto"},
        strip=True,
    )


def process_image(raw: bytes) -> bytes:
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Choose a JPEG, PNG or WebP image smaller than 15 MB.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(raw)) as source:
                if source.format not in ("JPEG", "PNG", "WEBP"):
                    raise ValueError(
                        "Use a JPEG, PNG or WebP image. Export HEIC photos to JPEG first."
                    )
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((2000, 2000))
                # Create a fresh image so source EXIF and other metadata cannot survive.
                clean = Image.new("RGB", image.size)
                clean.paste(image)
                out = io.BytesIO()
                clean.save(out, format="WEBP", quality=85)
                return out.getvalue()
        except (
            OSError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as exc:
            raise ValueError(
                "This image cannot be opened safely. Choose another image."
            ) from exc


def article_files(article: Article, image: bytes) -> dict[str, bytes]:
    prefix = f"{ROOT}/{article.article_id}"
    meta = article.model_dump(exclude={"delta"})
    meta.update(image="image.webp", writer_delta=article.delta, draft=False)
    text = (
        "---\n"
        + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
        + "---\n"
        + delta_markdown(article.delta)
    )
    return {f"{prefix}/index.md": text.encode(), f"{prefix}/image.webp": image}


def parse_article(raw: bytes) -> Article:
    text = raw.decode()
    metadata, separator, body = text[4:].partition("\n---\n")
    if not text.startswith("---\n") or not separator:
        raise ValueError("Article needs YAML metadata.")
    if len(raw) > 1_000_000:
        raise ValueError("Article file is too large.")
    meta = yaml.safe_load(metadata)
    permitted = {
        "article_id",
        "title",
        "description",
        "image_alt",
        "tags",
        "date",
        "image",
        "writer_delta",
        "draft",
    }
    if not isinstance(meta, dict) or set(meta) != permitted:
        raise ValueError("Article metadata has missing or unsupported fields.")
    article = Article(**{**meta, "delta": meta.get("writer_delta", {})})
    if meta.get("image") != "image.webp" or meta.get("draft") is not False:
        raise ValueError("Article must use its bundled image and be published.")
    if body.strip() != delta_markdown(article.delta).strip():
        raise ValueError(
            "Article text differs from its editor content. Edit it with the writer app."
        )
    return article


def encode_files(files: dict[str, bytes]) -> dict[str, str]:
    return {path: base64.b64encode(data).decode() for path, data in files.items()}
