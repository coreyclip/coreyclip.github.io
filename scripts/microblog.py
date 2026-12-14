#!/usr/bin/env python3
"""Publish micro posts from one Obsidian note to this Jekyll site.

Each H1 in the note is a post. Lines directly under the H1 carry its state:

    # Title
    status:: published          (absent = new; "update" = replace the text)
    post:: 2026-12-15-Title.md  (written by this script; ties the H1 to its file)
    date:: 2026-12-15           (optional, only read for new posts)

The script writes posts to _posts/, copies images to images/micro/, then
writes status/post lines back into the note. It never commits, pushes or
deletes. Standard library only. Design:
~/Obsidian/projects/Personal Sites/2026-12-14 Microblog Script - Design.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

VAULT = Path.home() / "Obsidian"
DEFAULT_NOTE = VAULT / "projects" / "Personal Sites" / "Microblog.md"
REPO = Path(__file__).resolve().parent.parent
IMAGE_DIR = Path("images") / "micro"
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif"}
BIG_IMAGE = 5 * 1024 * 1024
SKIP_DIRS = {".obsidian", ".git", ".trash", "Archives", "node_modules"}

H1 = re.compile(r"^# (\S.*?)\s*$")
META = re.compile(r"^(status|post|date)::[ \t]*(.*?)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
EMBED = re.compile(r"!\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(<?([^)>\s]+)>?\)")
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:#([^\]|]*))?(?:\|([^\]]*))?\]\]")
LONE_URL = re.compile(r"^\s*(https?://\S+?)\s*$")
YOUTUBE = re.compile(
    r"^\s*<?(?:https?://)?(?:www\.|m\.)?"
    r"(?:youtube\.com/(?:watch\?(?:\S*&)?v=|shorts/|embed/)|youtu\.be/)"
    r"([A-Za-z0-9_-]{11})\S*?>?\s*$"
)


@dataclass
class Section:
    title: str
    h1_index: int  # index of the H1 line in the note's lines
    meta: dict = field(default_factory=dict)
    meta_indexes: dict = field(default_factory=dict)  # key -> line index
    body_lines: list = field(default_factory=list)

    @property
    def last_meta_index(self) -> int:
        return max(self.meta_indexes.values(), default=self.h1_index)


class Problem(Exception):
    """A post that can't be published; reported and skipped."""


# ---------------------------------------------------------------- parsing

def parse_note(lines: list[str]) -> list[Section]:
    """Split note lines into H1 sections, ignoring headings in code fences
    and in YAML front matter."""
    sections: list[Section] = []
    i, n = 0, len(lines)
    if n and lines[0].rstrip("\r\n") == "---":
        j = 1
        while j < n and lines[j].rstrip("\r\n") != "---":
            j += 1
        i = j + 1
    in_fence = False
    current: Section | None = None
    in_meta = False
    while i < n:
        raw = lines[i].rstrip("\r\n")
        if FENCE.match(raw):
            in_fence = not in_fence
        heading = None if in_fence else H1.match(raw)
        if heading:
            current = Section(title=heading.group(1), h1_index=i)
            sections.append(current)
            in_meta = True
        elif current is not None:
            meta = META.match(raw) if in_meta and not in_fence else None
            if meta:
                current.meta[meta.group(1)] = meta.group(2)
                current.meta_indexes[meta.group(1)] = i
            else:
                in_meta = False
                current.body_lines.append(raw)
        i += 1
    return sections


def body_text(section: Section) -> str:
    lines = list(section.body_lines)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


# ---------------------------------------------------------------- naming

def slugify(title: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", title)
    return "-".join(words)


def existing_slugs(posts_dir: Path) -> set[str]:
    slugs = set()
    for p in posts_dir.glob("*.md"):
        m = re.match(r"\d{4}-\d{2}-\d{2}-(.+)\.md$", p.name)
        if m:
            slugs.add(m.group(1).lower())
    return slugs


def unique_slug(base: str, taken: set[str], date: str) -> str:
    if not base:
        k = 1
        while f"post-{date}-{k}".lower() in taken:
            k += 1
        return f"post-{date}-{k}"
    slug, k = base, 2
    while slug.lower() in taken:
        slug = f"{base}-{k}"
        k += 1
    return slug


# ---------------------------------------------------------------- images

class ImageFinder:
    def __init__(self, vault: Path, note_dir: Path):
        self.vault = vault
        self.note_dir = note_dir
        self._index: dict[str, list[Path]] | None = None

    def _build(self) -> dict[str, list[Path]]:
        index: dict[str, list[Path]] = {}
        for root, dirs, files in os.walk(self.vault):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                index.setdefault(f, []).append(Path(root) / f)
        return index

    def by_name(self, name: str, warnings: list[str]) -> Path:
        name = name.strip()
        direct = self.vault / name
        if "/" in name and direct.is_file():
            return direct
        if self._index is None:
            self._index = self._build()
        hits = self._index.get(Path(name).name, [])
        if not hits:
            raise Problem(f"image not found in the vault: {name}")
        if len(hits) > 1:
            near = [h for h in hits if self.note_dir in h.parents]
            chosen = near[0] if near else sorted(hits)[0]
            warnings.append(f"{name}: {len(hits)} files with that name, used {chosen}")
            return chosen
        return hits[0]

    def by_path(self, ref: str, warnings: list[str]) -> Path:
        for base in (self.note_dir, self.vault):
            p = (base / ref).resolve()
            if p.is_file():
                return p
        return self.by_name(ref, warnings)


def place_image(src: Path, repo: Path, planned: dict[str, Path], warnings: list[str]) -> str:
    """Pick the repo path for an image; returns its site URL. Copying
    happens later, so a dry run touches nothing."""
    if src.suffix.lower() not in IMAGE_EXTS:
        raise Problem(f"not an image (only images are copied): {src.name}")
    if src.stat().st_size > BIG_IMAGE:
        warnings.append(f"{src.name} is {src.stat().st_size // 1024 // 1024} MB; consider shrinking it")
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    stem, ext = src.stem, src.suffix.lower()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-") or "image"
    k = 1
    while True:
        candidate = f"{name}{ext}" if k == 1 else f"{name}-{k}{ext}"
        dest = repo / IMAGE_DIR / candidate
        if candidate in planned:
            if planned[candidate].resolve() == src.resolve():
                break
        elif dest.exists():
            if hashlib.sha256(dest.read_bytes()).hexdigest() == digest:
                break
        else:
            planned[candidate] = src
            break
        k += 1
    return "/" + (IMAGE_DIR / candidate).as_posix()


# ---------------------------------------------------------------- body

def convert_body(text: str, finder: ImageFinder, repo: Path, planned: dict[str, Path],
                 warnings: list[str]) -> str:
    """Obsidian markdown -> Jekyll markdown. Corey's words are left as
    written; only embeds, wikilinks and lone YouTube links change. Any line
    with {{ or {% is wrapped in {% raw %} on that line alone, so stray Liquid
    can't break the build and no raw block spans the excerpt's blank line."""
    if "endraw" in text:
        raise Problem("the text contains 'endraw', which can't be escaped safely")
    out: list[tuple[str, str]] = []  # ("text"|"liquid", line)
    in_fence = False
    for line in text.split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
            out.append(("text", line))
            continue
        if in_fence:
            out.append(("text", line))
            continue
        yt = YOUTUBE.match(line)
        if yt:
            out.append(("liquid", f'{{% include youtube.html id="{yt.group(1)}" %}}'))
            continue

        lone = LONE_URL.match(line)
        if lone:
            # Kramdown doesn't autolink bare URLs; <url> makes it clickable.
            out.append(("text", f"<{lone.group(1)}>"))
            continue

        def embed(m: re.Match) -> str:
            src = finder.by_name(m.group(1), warnings)
            return f"![]({place_image(src, repo, planned, warnings)})"

        def md_image(m: re.Match) -> str:
            ref = m.group(2)
            if re.match(r"^[a-z]+:", ref) or ref.startswith("/"):
                return m.group(0)
            src = finder.by_path(ref.replace("%20", " "), warnings)
            return f"![{m.group(1)}]({place_image(src, repo, planned, warnings)})"

        def wikilink(m: re.Match) -> str:
            shown = m.group(3) or m.group(1).strip()
            warnings.append(f"vault link [[{m.group(1)}]] became plain text '{shown}'")
            return shown

        line = EMBED.sub(embed, line)
        line = MD_IMAGE.sub(md_image, line)
        line = WIKILINK.sub(wikilink, line)
        out.append(("text", line))

    result = []
    for kind, line in out:
        if kind == "text" and ("{{" in line or "{%" in line):
            line = "{% raw %}" + line + "{% endraw %}"
        result.append(line)
    return "\n".join(result) + "\n"


def front_matter(title: str, when: dt.datetime) -> str:
    return (
        "---\n"
        "layout: post\n"
        f"title: {json.dumps(title, ensure_ascii=False)}\n"
        # Wall-clock time where Corey wrote it, labelled +0000, with the site
        # set to UTC: the shown date is always his local date (LA or Taipei),
        # and `future: true` keeps any post from being held back.
        f"date: {when.strftime('%Y-%m-%d %H:%M:%S')} +0000\n"
        "published: true\n"
        "short: true\n"
        "---\n"
    )


def split_front_matter(text: str) -> tuple[str, str]:
    if not text.startswith("---\n"):
        raise Problem("existing post has no front matter")
    end = text.index("\n---\n", 4) + 5
    return text[:end], text[end:]


def title_of(post: Path) -> str | None:
    try:
        fm, _ = split_front_matter(post.read_text(encoding="utf-8"))
    except (Problem, ValueError):
        return None
    m = re.search(r"^title:\s*(.+)$", fm, re.M)
    if not m:
        return None
    raw = m.group(1).strip()
    try:
        return json.loads(raw) if raw.startswith('"') else raw
    except json.JSONDecodeError:
        return raw


# ---------------------------------------------------------------- run

@dataclass
class Plan:
    writes: dict = field(default_factory=dict)       # Path -> text
    images: dict = field(default_factory=dict)       # name -> source Path
    note_edits: dict = field(default_factory=dict)   # section -> (status, post filename)
    report: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def plan_run(note: Path, repo: Path, vault: Path, now: dt.datetime) -> tuple[Plan, list[str], list[Section]]:
    text = note.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    sections = parse_note(lines)
    posts_dir = repo / "_posts"
    taken = existing_slugs(posts_dir)
    finder = ImageFinder(vault, note.parent)
    plan = Plan()

    for sec in sections:
        status = sec.meta.get("status", "").lower()
        if status == "published":
            continue
        warn: list[str] = []
        try:
            body = body_text(sec)
            if not body:
                raise Problem("no text under the heading yet")
            if status == "update":
                fname = sec.meta.get("post")
                if not fname:
                    raise Problem("status:: update but no post:: line, so the post can't be found")
                target = posts_dir / fname
                if not target.is_file():
                    raise Problem(f"post file not found: _posts/{fname}")
                fm, _ = split_front_matter(target.read_text(encoding="utf-8"))
                converted = convert_body(body, finder, repo, plan.images, warn)
                stamp = f"post updated on: {now.strftime('%Y-%m-%d')}\n\n"
                plan.writes[target] = fm + "\n" + stamp + converted
                plan.note_edits[id(sec)] = ("published", fname)
                plan.report.append(f"update  _posts/{fname}  ({sec.title})")
            elif status == "":
                when = now
                if sec.meta.get("date"):
                    try:
                        d = dt.date.fromisoformat(sec.meta["date"])
                    except ValueError:
                        raise Problem(f"date:: {sec.meta['date']} is not YYYY-MM-DD")
                    when = now.replace(year=d.year, month=d.month, day=d.day)
                day = when.strftime("%Y-%m-%d")
                converted = convert_body(body, finder, repo, plan.images, warn)
                # A crash after writing a post but before marking the note
                # must not create a duplicate on the next run: adopt it.
                adopted = None
                for p in sorted(posts_dir.glob(f"{day}-*.md")):
                    if title_of(p) == sec.title and "short: true" in p.read_text(encoding="utf-8"):
                        adopted = p
                        break
                if adopted:
                    fname = adopted.name
                    fm, _ = split_front_matter(adopted.read_text(encoding="utf-8"))
                    plan.writes[adopted] = fm + "\n" + converted
                    plan.report.append(f"new     _posts/{fname}  ({sec.title}; file already there, reused)")
                else:
                    slug = unique_slug(slugify(sec.title), taken, day)
                    taken.add(slug.lower())
                    fname = f"{day}-{slug}.md"
                    plan.writes[posts_dir / fname] = front_matter(sec.title, when) + "\n" + converted
                    plan.report.append(f"new     _posts/{fname}  ({sec.title})")
                plan.note_edits[id(sec)] = ("published", fname)
            else:
                raise Problem(f"unknown status:: {status}")
        except Problem as e:
            plan.report.append(f"skip    {sec.title}: {e}")
        plan.warnings += [f"{sec.title}: {w}" for w in warn]
    return plan, lines, sections


def edit_note(lines: list[str], sections: list[Section], edits: dict) -> str:
    """Set status:: and post:: under each edited H1. Every other line is
    left byte-for-byte as it was."""
    nl = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    out = list(lines)
    inserts: list[tuple[int, list[str]]] = []
    for sec in sections:
        if id(sec) not in edits:
            continue
        status, fname = edits[id(sec)]
        new = []
        for key, value in (("status", status), ("post", fname)):
            if key in sec.meta_indexes:
                i = sec.meta_indexes[key]
                end = "\r\n" if out[i].endswith("\r\n") else ("\n" if out[i].endswith("\n") else "")
                out[i] = f"{key}:: {value}{end}"
            else:
                new.append(f"{key}:: {value}{nl}")
        if new:
            inserts.append((sec.last_meta_index + 1, new))
    for at, new in sorted(inserts, reverse=True):
        if at > 0 and not out[at - 1].endswith(("\n", "\r")):
            out[at - 1] += nl
        out[at:at] = new
    return "".join(out)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".microblog-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"git {' '.join(args)} failed")
    return r.stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Publish micro posts from an Obsidian note to coreyclip.github.io.")
    ap.add_argument("--note", type=Path, default=DEFAULT_NOTE, help="the Obsidian note (default: %(default)s)")
    ap.add_argument("--repo", type=Path, default=REPO, help="the site repo (default: %(default)s)")
    ap.add_argument("--vault", type=Path, default=VAULT, help="vault root, for finding images (default: %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    ap.add_argument("--now", help=argparse.SUPPRESS)  # ISO datetime with offset, for tests
    args = ap.parse_args(argv)

    if not args.note.is_file():
        print(f"note not found: {args.note}", file=sys.stderr)
        return 2
    now = dt.datetime.fromisoformat(args.now) if args.now else dt.datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()

    if not args.dry_run:
        dirty = git(args.repo, "status", "--porcelain", "--", "_posts", IMAGE_DIR.as_posix())
        if dirty.strip():
            print("Uncommitted changes under _posts/ or images/micro/. Commit or stash them first,\n"
                  "so this run's changes are easy to review on their own:\n" + dirty, file=sys.stderr)
            return 3

    before = args.note.read_bytes()
    plan, lines, sections = plan_run(args.note, args.repo, args.vault, now)

    print("Dry run, nothing written.\n" if args.dry_run else "", end="")
    for line in plan.report or ["nothing to publish"]:
        print(line)
    for name, src in plan.images.items():
        print(f"image   {IMAGE_DIR.as_posix()}/{name}  <- {src}")
    for w in plan.warnings:
        print(f"warning {w}")

    if args.dry_run or not plan.note_edits:
        return 0

    # Posts and images first, then the note: a crash in between is
    # recovered on the next run (the post file is adopted, not duplicated).
    for name, src in plan.images.items():
        dest = args.repo / IMAGE_DIR / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    for path, text in plan.writes.items():
        atomic_write(path, text)

    if args.note.read_bytes() != before:
        print("\nThe note changed while this ran (Obsidian or a sync?). Posts were written but the\n"
              "note was not marked. Commit the new post files, then run again: they are reused,\n"
              "not duplicated.",
              file=sys.stderr)
        return 4
    atomic_write(args.note, edit_note(lines, sections, plan.note_edits))
    print(f"\nMarked {len(plan.note_edits)} post(s) in {args.note.name}.")
    try:
        print("\ngit status:\n" + git(args.repo, "status", "--short"))
    except RuntimeError:
        pass
    print("Review the diff, then commit and push to master when you're ready to go live.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
