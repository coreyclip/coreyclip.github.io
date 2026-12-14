"""Tests for scripts/microblog.py. Run: python3 -m unittest discover -s tests"""
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "microblog.py"
spec = importlib.util.spec_from_file_location("microblog", SCRIPT)
mb = importlib.util.module_from_spec(spec)
sys.modules["microblog"] = mb
spec.loader.exec_module(mb)

NOW = "2026-12-15T07:30:00+08:00"  # before 08:00 Taipei = previous day in UTC
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489")


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.vault = root / "vault"
        self.repo = root / "repo"
        (self.vault / "projects" / "Sites").mkdir(parents=True)
        (self.vault / "attachments").mkdir()
        (self.vault / "attachments" / "market.jpg").write_bytes(PNG)
        (self.repo / "_posts").mkdir(parents=True)
        (self.repo / "_posts" / "2025-01-24-My-Obsidian.md").write_text(
            "---\nlayout: post\ntitle: My Obsidian\ntags: technical\n---\nold\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        self.note = self.vault / "projects" / "Sites" / "Microblog.md"

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")

    def run_script(self, *extra, now=NOW):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = mb.main(["--note", str(self.note), "--repo", str(self.repo),
                            "--vault", str(self.vault), "--now", now, *extra])
        return code, out.getvalue(), err.getvalue()

    def posts(self):
        return sorted(p.name for p in (self.repo / "_posts").glob("*.md"))

    def read_post(self, name):
        return (self.repo / "_posts" / name).read_text()


class TestNewPosts(Fixture):
    def test_new_post_written_and_note_marked(self):
        self.note.write_text("# A link worth reading\nhttps://example.com\nWhy it's good.\n")
        code, out, _ = self.run_script()
        self.assertEqual(code, 0, out)
        name = "2026-12-15-A-link-worth-reading.md"
        self.assertIn(name, self.posts())
        post = self.read_post(name)
        self.assertIn('title: "A link worth reading"', post)
        self.assertIn("date: 2026-12-15 07:30:00 +0000", post)
        self.assertIn("short: true", post)
        self.assertNotIn("tags", post)
        self.assertTrue(post.endswith("---\n\n<https://example.com>\nWhy it's good.\n"), post)
        self.assertEqual(self.note.read_text(),
                         "# A link worth reading\nstatus:: published\npost:: " + name +
                         "\nhttps://example.com\nWhy it's good.\n")

    def test_second_run_changes_nothing(self):
        self.note.write_text("# One\ntext\n")
        self.run_script()
        self.commit()
        note_before = self.note.read_bytes()
        posts_before = self.posts()
        code, out, _ = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn("nothing to publish", out)
        self.assertEqual(self.note.read_bytes(), note_before)
        self.assertEqual(self.posts(), posts_before)

    def test_dry_run_writes_nothing(self):
        self.note.write_text("# One\n![[market.jpg]]\n")
        before = self.note.read_bytes()
        code, out, _ = self.run_script("--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("new     _posts/2026-12-15-One.md", out)
        self.assertEqual(self.note.read_bytes(), before)
        self.assertEqual(self.posts(), ["2025-01-24-My-Obsidian.md"])
        self.assertFalse((self.repo / "images").exists())

    def test_crash_before_marking_note_reuses_post(self):
        self.note.write_text("# One\ntext\n")
        # Simulate: post written, note never marked.
        plan, lines, sections = mb.plan_run(self.note, self.repo, self.vault,
                                            mb.dt.datetime.fromisoformat(NOW))
        for path, text in plan.writes.items():
            path.write_text(text)
        self.commit()
        code, out, _ = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn("reused", out)
        self.assertEqual(self.posts(), ["2025-01-24-My-Obsidian.md", "2026-12-15-One.md"])

    def test_slug_collision_and_non_latin_title(self):
        self.note.write_text("# My Obsidian\nnew take\n\n# 台北的雨\n今天下雨\n")
        self.run_script()
        self.assertIn("2026-12-15-My-Obsidian-2.md", self.posts())
        self.assertIn("2026-12-15-post-2026-12-15-1.md", self.posts())
        self.assertIn('title: "台北的雨"', self.read_post("2026-12-15-post-2026-12-15-1.md"))

    def test_title_with_yaml_special_characters(self):
        self.note.write_text('# [Draft]: "quotes" & colons\ntext\n')
        self.run_script()
        name = [p for p in self.posts() if p.startswith("2026-12-15")][0]
        self.assertIn('title: "[Draft]: \\"quotes\\" & colons"', self.read_post(name))

    def test_date_is_local_wall_clock_in_any_timezone(self):
        # Written in LA in the evening: the shown date must be the LA date,
        # whichever timezone the site builds in.
        self.note.write_text("# LA\ntext\n")
        self.run_script(now="2026-12-14T20:15:00-08:00")
        self.assertIn("date: 2026-12-14 20:15:00 +0000", self.read_post("2026-12-14-LA.md"))

    def test_date_override(self):
        self.note.write_text("# Old one\ndate:: 2026-12-01\ntext\n")
        self.run_script()
        self.assertIn("2026-12-01-Old-one.md", self.posts())
        self.assertIn("date:: 2026-12-01\nstatus:: published\npost:: 2026-12-01-Old-one.md\n",
                      self.note.read_text())

    def test_empty_post_skipped(self):
        self.note.write_text("# Not written yet\n\n# Written\ntext\n")
        code, out, _ = self.run_script()
        self.assertIn("skip    Not written yet", out)
        self.assertTrue(self.note.read_text().startswith("# Not written yet\n\n# Written\nstatus::"))

    def test_refuses_when_posts_dirty(self):
        (self.repo / "_posts" / "2026-01-01-x.md").write_text("x")
        self.note.write_text("# One\ntext\n")
        code, _, err = self.run_script()
        self.assertEqual(code, 3)
        self.assertIn("Uncommitted", err)


class TestParsing(Fixture):
    def test_headings_in_code_fences_and_tags_ignored(self):
        self.note.write_text(
            "---\ntitle: x\n---\n# Real\n```markdown\n# not a post\n```\n#tag not a heading\n")
        self.run_script()
        new = [p for p in self.posts() if p.startswith("2026")]
        self.assertEqual(new, ["2026-12-15-Real.md"])
        self.assertIn("# not a post", self.read_post(new[0]))

    def test_note_bytes_outside_meta_untouched(self):
        original = "intro line\n\n# One\n\n  text with  spaces  \n\n# Two\nstatus:: published\npost:: x.md\nkeep\n"
        self.note.write_text(original)
        self.run_script()
        self.assertEqual(self.note.read_text(), original.replace(
            "# One\n", "# One\nstatus:: published\npost:: 2026-12-15-One.md\n"))


class TestUpdates(Fixture):
    def test_update_keeps_date_and_adds_line(self):
        self.note.write_text("# One\noriginal\n")
        self.run_script()
        self.commit()
        text = self.note.read_text().replace("status:: published", "status:: update").replace(
            "original", "corrected")
        self.note.write_text(text)
        code, out, _ = self.run_script(now="2026-12-20T10:00:00+08:00")
        self.assertEqual(code, 0, out)
        post = self.read_post("2026-12-15-One.md")
        self.assertIn("date: 2026-12-15 07:30:00 +0000", post)
        self.assertIn("post updated on: 2026-12-20\n\ncorrected", post)
        self.assertNotIn("original", post)
        self.assertIn("status:: published", self.note.read_text())

    def test_update_after_retitle_keeps_same_file(self):
        self.note.write_text("# One\noriginal\n")
        self.run_script()
        self.commit()
        text = self.note.read_text().replace("# One", "# One, renamed").replace(
            "status:: published", "status:: update")
        self.note.write_text(text)
        self.run_script()
        self.assertEqual([p for p in self.posts() if p.startswith("2026")], ["2026-12-15-One.md"])

    def test_update_without_post_line_skipped(self):
        self.note.write_text("# One\nstatus:: update\ntext\n")
        code, out, _ = self.run_script()
        self.assertIn("no post:: line", out)
        self.assertIn("status:: update", self.note.read_text())


class TestConversions(Fixture):
    def test_image_embed_copied(self):
        self.note.write_text("# Market\n![[market.jpg|300]]\nNice.\n")
        self.run_script()
        self.assertEqual((self.repo / "images" / "micro" / "market.jpg").read_bytes(), PNG)
        self.assertIn("![](/images/micro/market.jpg)", self.read_post("2026-12-15-Market.md"))

    def test_markdown_image_relative_path(self):
        self.note.write_text("# Market\n![a stall](../../attachments/market.jpg)\n")
        self.run_script()
        self.assertIn("![a stall](/images/micro/market.jpg)", self.read_post("2026-12-15-Market.md"))

    def test_missing_image_skips_post(self):
        self.note.write_text("# Market\n![[nope.jpg]]\n")
        code, out, _ = self.run_script()
        self.assertIn("image not found", out)
        self.assertNotIn("status::", self.note.read_text())

    def test_youtube_line_becomes_include_outside_raw(self):
        self.note.write_text("# Song\nListen:\nhttps://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10\nend\n")
        self.run_script()
        post = self.read_post("2026-12-15-Song.md")
        self.assertIn('Listen:\n{% include youtube.html id="dQw4w9WgXcQ" %}\nend', post)

    def test_lone_url_becomes_autolink(self):
        self.note.write_text("# Link\nhttps://example.com/a?b=c \nWhy.\n")
        self.run_script()
        self.assertIn("<https://example.com/a?b=c>\nWhy.", self.read_post("2026-12-15-Link.md"))

    def test_inline_youtube_link_left_alone(self):
        self.note.write_text("# Song\nsee https://youtu.be/dQw4w9WgXcQ here\n")
        self.run_script()
        self.assertNotIn("include youtube", self.read_post("2026-12-15-Song.md"))

    def test_wikilinks_become_plain_text(self):
        self.note.write_text("# Note\nSee [[Some Note|this note]] and [[Other#Part]].\n")
        code, out, _ = self.run_script()
        self.assertIn("See this note and Other.", self.read_post("2026-12-15-Note.md"))
        self.assertIn("warning", out)

    def test_liquid_in_text_is_wrapped(self):
        self.note.write_text("# Templating\nUse {{date}} and {% if x %}.\n")
        self.run_script()
        self.assertIn("{% raw %}Use {{date}} and {% if x %}.{% endraw %}",
                      self.read_post("2026-12-15-Templating.md"))

    def test_no_raw_block_spans_paragraphs(self):
        # Jekyll cuts excerpts at the first blank line; an unclosed raw tag
        # there can fail the build. Every raw must close on its own line.
        self.note.write_text("# Two paras\nFirst {{ a }}.\n\nSecond {% b %}.\n")
        self.run_script()
        for line in self.read_post("2026-12-15-Two-paras.md").splitlines():
            self.assertEqual(line.count("{% raw %}"), line.count("{% endraw %}"), line)

    def test_code_fence_contents_not_converted(self):
        self.note.write_text("# Code\n```\n![[market.jpg]]\n```\n")
        self.run_script()
        self.assertIn("```\n![[market.jpg]]\n```", self.read_post("2026-12-15-Code.md"))
        self.assertFalse((self.repo / "images" / "micro").exists())


if __name__ == "__main__":
    unittest.main()
