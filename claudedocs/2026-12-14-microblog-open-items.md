# Open items: microblog script (branch `feature/microblog`)

Design: `~/Obsidian/projects/Personal Sites/2026-12-14 Microblog Script - Design.md`.
Source note: `~/Obsidian/projects/Personal Sites/Microblog.md`.

## 1. Needs manual verification
- [ ] **The home page has never been rendered.** Jekyll isn't installed on this machine, so the
  `index.html` change (full text + date for `short: true` posts) and the `.post--short` styles in
  `style.scss` were not built. Check with `jekyll serve`, or on the live site right after the first
  push. If skipped: a Liquid error would fail the GitHub Pages build and nothing new would deploy
  (the old site stays up, but silently stale).
  Specific risk to look for: a multi-paragraph micro post whose text contains `{{` or `{%`. The script
  wraps each such line in its own `{% raw %}…{% endraw %}`, so no raw block crosses the blank line
  where Jekyll cuts the excerpt; confirm the build accepts it.
- [ ] **First real run.** The script's 22 unit tests use temp fixtures only; it has only been run
  against the real note in `--dry-run` (empty note). Write one test post with an image and a YouTube
  link, run it, and read the generated file before pushing. If skipped: a surprise in real vault
  content shows up on the live site.
- [ ] **Early-morning posts.** Posts carry an explicit `+0800` time in front matter so GitHub Pages
  (which builds in UTC) doesn't treat a Taipei-morning post as future-dated and hide it. `_config.yml` now also sets `timezone: Asia/Taipei`, so dates display in Taipei time; check an
  existing post's date didn't shift by a day. Untested on the real build. If skipped: a post written before 08:00 Taipei might not appear until later.

## 2. Decisions deliberately not made
- [ ] **Video files** are not copied (links/YouTube only), per the design. Revisit if short self-hosted
  clips become common.
- [ ] **Deleting a post** is manual: remove the file from `_posts/` and the H1 from the note.

## 3. Corey's steps
- [ ] Review the branch, merge `feature/microblog` into `master`, push. Pushing makes it live.

## 4. Known and accepted
- Text containing the word `endraw` can't be wrapped safely, so that post is skipped with a message.
- Image lookup by file name skips `Archives/`; an image stored only there won't be found.
