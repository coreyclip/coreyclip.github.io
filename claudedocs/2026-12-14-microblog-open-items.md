# Open items: microblog script (branch `feature/microblog`)

Design: `~/Obsidian/projects/Personal Sites/2026-12-14 Microblog Script - Design.md`.
Source note: `~/Obsidian/projects/Personal Sites/Microblog.md`.

## 1. Needs manual verification

✅ 2026-12-14: merged and pushed (c5a9fce). The Pages build passed; the live home page shows "Natto, Mizu, Tamago" in full with its date (December 14, 2026) and the YouTube embed; an older post still shows its original date (January 24, 2025). Not yet exercised live: a multi-paragraph post containing `{{` or `{%`, and images.

- [x] **The home page has never been rendered.** Jekyll isn't installed on this machine, so the
  `index.html` change (full text + date for `short: true` posts) and the `.post--short` styles in
  `style.scss` were not built. Check with `jekyll serve`, or on the live site right after the first
  push. If skipped: a Liquid error would fail the GitHub Pages build and nothing new would deploy
  (the old site stays up, but silently stale).
  Specific risk to look for: a multi-paragraph micro post whose text contains `{{` or `{%`. The script
  wraps each such line in its own `{% raw %}…{% endraw %}`, so no raw block crosses the blank line
  where Jekyll cuts the excerpt; confirm the build accepts it.
- [x] **First real run.** The script's 25 unit tests use temp fixtures only; it has only been run
  against the real note in `--dry-run` (empty note). Write one test post with an image and a YouTube
  link, run it, and read the generated file before pushing. If skipped: a surprise in real vault
  content shows up on the live site.
- [x] **Post dates.** Corey writes from both LA and Taipei. The script stores his local wall-clock
  time labelled `+0000`, and `_config.yml` sets `timezone: UTC` and `future: true`, so the date
  shown is always the date where he wrote it and no post is held back as future-dated. Check the
  first live post's date, and that an existing post's date didn't shift. If skipped: dates could be
  off by a day.

## 2. Decisions deliberately not made
- [ ] **Video files** are not copied (links/YouTube only), per the design. Revisit if short self-hosted
  clips become common.
- [ ] **Deleting a post** is manual: remove the file from `_posts/` and the H1 from the note.

## 3. Corey's steps
- [x] Review the branch, merge `feature/microblog` into `master`, push. Pushing makes it live.

## 4. Known and accepted
- Text containing the word `endraw` can't be wrapped safely, so that post is skipped with a message.
- Image lookup by file name skips `Archives/`; an image stored only there won't be found.
