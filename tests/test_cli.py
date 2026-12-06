"""Tests for the cjk-subset CLI.

Run with either of::

    python -m unittest discover -s tests -v
    python -m pytest tests -q
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cjk_font_subset import cli
from cjk_font_subset._ksx1001 import KSX1001_SET, KSX1001_SYLLABLES

try:  # fontTools is a real dependency, but the character tests should run without it
    import fontTools  # noqa: F401

    HAVE_FONTTOOLS = True
except ImportError:  # pragma: no cover
    HAVE_FONTTOOLS = False

try:
    import brotli  # noqa: F401

    HAVE_BROTLI = True
except ImportError:  # pragma: no cover
    HAVE_BROTLI = False


def build_test_font(path: Path, characters: str) -> Path:
    """Write a small but valid TrueType font containing one glyph per character."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    glyph_names = [".notdef"] + [f"uni{ord(char):04X}" for char in characters]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(glyph_names)
    builder.setupCharacterMap({ord(char): f"uni{ord(char):04X}" for char in characters})

    glyphs = {}
    for name in glyph_names:
        pen = TTGlyphPen(None)
        pen.moveTo((60, 0))
        pen.lineTo((60, 700))
        pen.lineTo((560, 700))
        pen.lineTo((560, 0))
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 60) for name in glyph_names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable(
        {
            "familyName": "Test Sans",
            "styleName": "Regular",
            "psName": "TestSans-Regular",
            "fullName": "Test Sans Regular",
            "version": "Version 1.000",
            "uniqueFontIdentifier": "TestSans-Regular-1.000",
        }
    )
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    builder.save(str(path))
    return path


def make_site(root: Path) -> None:
    """A tiny fake web project with the files (and traps) the scanner should handle."""
    (root / "src").mkdir(parents=True)
    (root / "node_modules" / "left-pad").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "build").mkdir()

    (root / "index.html").write_text(
        "<html><body><h1>안녕하세요</h1><p>Font subsetting!</p></body></html>", encoding="utf-8"
    )
    (root / "src" / "app.ts").write_text("export const title = '게임 시작';\n", encoding="utf-8")
    (root / "src" / "notes.md").write_text("# Notes\n콘솔 게임\n", encoding="utf-8")
    # Source extensions a game project may use instead of JS/TS.
    (root / "src" / "level.py").write_text("TITLE = '보스전'\n", encoding="utf-8")
    (root / "src" / "hud.lua").write_text('label = "체력"\n', encoding="utf-8")
    (root / "src" / "Menu.vue").write_text("<template>설정</template>\n", encoding="utf-8")
    (root / "src" / "Score.svelte").write_text("<p>점수</p>\n", encoding="utf-8")
    # Should be skipped by the default directory filter.
    (root / "node_modules" / "left-pad" / "index.js").write_text("module.exports = 'ZZZ';\n")
    (root / ".git" / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
    (root / "build" / "bundle.js").write_text("var qqq = 1;\n")
    # Not one of the default extensions (Ruby is not a web/game source here).
    (root / "tool.rb").write_text("QUIET = 1\n", encoding="utf-8")


class KSX1001Tests(unittest.TestCase):
    def test_table_size_and_scope(self) -> None:
        self.assertEqual(len(KSX1001_SYLLABLES), 2350)
        self.assertEqual(len(KSX1001_SET), 2350)
        self.assertTrue(all("\uac00" <= char <= "\ud7a3" for char in KSX1001_SYLLABLES))

    def test_common_and_rare_syllables(self) -> None:
        for common in "가나다라한글테스트":
            self.assertIn(common, KSX1001_SET)
        # U+D7A3 힣 is not in Wansung, so a KS X 1001 subset is not the whole Hangul block.
        self.assertNotIn("\ud7a3", KSX1001_SET)


class CharacterCollectionTests(unittest.TestCase):
    def test_chars_from_text_drops_control_characters(self) -> None:
        chars = cli.chars_from_text("a b\n\tc\x00")
        self.assertEqual(chars, {"a", " ", "b", "c"})

    def test_normalize_extensions(self) -> None:
        self.assertEqual(cli.normalize_extensions(None), cli.DEFAULT_EXTENSIONS)
        self.assertEqual(cli.normalize_extensions([".py,PY, .lua"]), (".py", ".lua"))
        self.assertEqual(cli.normalize_extensions(["html"]), (".html",))

    def test_default_extensions_cover_script_and_component_sources(self) -> None:
        for suffix in (".py", ".lua", ".vue", ".svelte"):
            self.assertIn(suffix, cli.DEFAULT_EXTENSIONS)

    def test_scan_skips_dependency_and_build_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_site(root)
            files = list(
                cli.iter_source_files([root], cli.DEFAULT_EXTENSIONS, cli.DEFAULT_SKIP_DIRS)
            )
            names = {path.name for path in files}
            self.assertIn("index.html", names)
            self.assertIn("app.ts", names)
            self.assertIn("level.py", names)
            self.assertIn("hud.lua", names)
            self.assertIn("Menu.vue", names)
            self.assertIn("Score.svelte", names)
            self.assertNotIn("index.js", names)  # node_modules
            self.assertNotIn("config", names)  # .git
            self.assertNotIn("bundle.js", names)  # build
            self.assertNotIn("tool.rb", names)  # extension filter

            text, _ = cli.read_text(root / "index.html")
            self.assertIn("안녕하세요", text)

    def test_explicit_file_is_scanned_whatever_its_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.random"
            path.write_text("한글", encoding="utf-8")
            self.assertEqual(
                list(cli.iter_source_files([path], cli.DEFAULT_EXTENSIONS, cli.DEFAULT_SKIP_DIRS)),
                [path],
            )

    def test_missing_path_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            list(
                cli.iter_source_files(
                    ["does/not/exist"], cli.DEFAULT_EXTENSIONS, cli.DEFAULT_SKIP_DIRS
                )
            )

    def test_charset_sources_ascii_ksx1001_and_extra(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_site(root)
            files = list(
                cli.iter_source_files([root], cli.DEFAULT_EXTENSIONS, cli.DEFAULT_SKIP_DIRS)
            )

            plain = cli.build_charset(files, include_ascii=False)
            self.assertIn("안", plain.chars)
            self.assertNotIn("~", plain.chars)  # printable ASCII was switched off
            self.assertEqual(plain.ascii_added, 0)

            with_ascii = cli.build_charset(files, include_ascii=True)
            self.assertIn("~", with_ascii.chars)
            # Only the ASCII the sources did not already use counts as added.
            self.assertEqual(
                with_ascii.ascii_added, 95 - len(plain.chars & set(cli.ASCII_PRINTABLE))
            )
            self.assertTrue(with_ascii.chars >= plain.chars)

            only_hangul = root / "only" / "only-hangul.html"
            only_hangul.parent.mkdir()
            only_hangul.write_text("한글", encoding="utf-8")
            bare = cli.build_charset([only_hangul], include_ascii=True)
            self.assertEqual(bare.ascii_added, 95)

            with_ksx = cli.build_charset(files, include_ascii=False, include_ksx1001=True)
            self.assertTrue(KSX1001_SET <= with_ksx.chars)

            with_extra = cli.build_charset(files, include_ascii=False, extra_texts=["★☆"])
            self.assertIn("★", with_extra.chars)
            self.assertEqual(with_extra.extra_added, 2)

    def test_undecodable_bytes_do_not_crash_the_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "binary.txt"
            path.write_bytes(b"\xff\xfe\x00\x00 broken \x80 text")
            charset = cli.build_charset([path], include_ascii=False)
            self.assertIn("b", charset.chars)

    def test_cp949_file_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.html"
            path.write_bytes("<p>한글</p>".encode("cp949"))
            text, encoding = cli.read_text(path)
            self.assertEqual(encoding, "cp949")
            self.assertIn("한글", text)


@unittest.skipUnless(HAVE_FONTTOOLS, "fontTools is not installed")
class SubsetTests(unittest.TestCase):
    SOURCE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ안녕하세요게임시작콘솔"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.font_path = build_test_font(self.root / "TestSans.ttf", self.SOURCE_CHARS)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_subset_keeps_requested_characters_and_shrinks(self) -> None:
        from fontTools.ttLib import TTFont

        out = self.root / "out.subset.ttf"
        report = cli.subset_font(self.font_path, "AB안녕", out, flavor="ttf")

        self.assertTrue(out.is_file())
        self.assertEqual(report.missing, [])
        self.assertEqual(report.present, 4)
        self.assertTrue(report.verified)
        self.assertEqual(report.glyphs_after, 5)  # .notdef + 4

        font = TTFont(str(out))
        cmap = font.getBestCmap()
        font.close()
        for char in "AB안녕":
            self.assertIn(ord(char), cmap)
        self.assertNotIn(ord("Z"), cmap)
        self.assertLessEqual(report.bytes_after, report.bytes_before)

    def test_characters_missing_from_the_font_are_reported(self) -> None:
        report = cli.subset_font(self.font_path, "AB힣", self.root / "x.ttf", flavor="ttf")
        self.assertEqual(report.missing, ["힣"])
        self.assertTrue(report.verified)

    def test_nothing_requested_is_an_error(self) -> None:
        with self.assertRaises(cli.FontError):
            cli.subset_font(self.font_path, "힣", self.root / "y.ttf", flavor="ttf")

    def test_unreadable_font_raises_font_error(self) -> None:
        broken = self.root / "broken.ttf"
        broken.write_bytes(b"not a font at all")
        with self.assertRaises(cli.FontError):
            cli.subset_font(broken, "A", self.root / "z.ttf", flavor="ttf")

    @unittest.skipUnless(HAVE_BROTLI, "brotli is not installed")
    def test_woff2_output(self) -> None:
        out = self.root / "out.woff2"
        report = cli.subset_font(self.font_path, "ABC안", out, flavor="woff2")
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_bytes()[:4], b"wOF2")
        self.assertTrue(report.verified)

    def test_default_output_path(self) -> None:
        self.assertEqual(
            cli.default_output_path(Path("fonts/Test.ttf"), "woff2"),
            Path("fonts/Test.subset.woff2"),
        )
        self.assertEqual(
            cli.default_output_path(Path("fonts/Test.otf"), "keep"),
            Path("fonts/Test.subset.otf"),
        )

    def test_keep_flavor_follows_the_container(self) -> None:
        self.assertEqual(cli.resolve_flavor("keep", Path("a.woff2")), "woff2")
        self.assertEqual(cli.resolve_flavor("keep", Path("a.ttf")), None)
        self.assertEqual(cli.resolve_flavor("keep", Path("a.woff2"), Path("b.ttf")), "woff2")
        self.assertEqual(cli.resolve_flavor("keep", Path("a.ttf"), Path("b.woff2")), "woff2")
        self.assertEqual(cli.resolve_flavor("woff2", Path("a.ttf")), "woff2")
        self.assertEqual(cli.resolve_flavor("ttf", Path("a.woff2")), None)

    def test_keep_flavor_writes_the_input_container(self) -> None:
        out = self.root / "kept.subset.ttf"
        cli.subset_font(self.font_path, "AB", out, flavor="keep")
        self.assertEqual(out.read_bytes()[:4], b"\x00\x01\x00\x00")

    @unittest.skipUnless(HAVE_BROTLI, "brotli is not installed")
    def test_keep_flavor_on_a_woff2_stays_woff2(self) -> None:
        first = self.root / "first.woff2"
        cli.subset_font(self.font_path, "ABCD", first, flavor="woff2")
        second = self.root / "second.woff2"
        report = cli.subset_font(first, "ABCD", second, flavor="keep")
        self.assertEqual(second.read_bytes()[:4], b"wOF2")
        self.assertTrue(report.verified)


@unittest.skipUnless(HAVE_FONTTOOLS, "fontTools is not installed")
class CliTests(unittest.TestCase):
    SOURCE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz안녕하세요게임시작콘솔한글"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        make_site(self.root)
        self.font_path = build_test_font(self.root / "TestSans.ttf", self.SOURCE_CHARS)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_end_to_end_default_output(self) -> None:
        code, output, err = self.run_cli(str(self.font_path), str(self.root / "src"))
        self.assertEqual(code, 0, err)
        out = self.root / "TestSans.subset.ttf"
        self.assertTrue(out.is_file())
        self.assertIn("Wrote", output)
        self.assertIn("characters", output)

    def test_flavor_and_output_flags(self) -> None:
        target = self.root / "dist" / "app.ttf"
        code, output, err = self.run_cli(
            str(self.font_path), str(self.root), "--flavor", "ttf", "-o", str(target)
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(target.is_file())
        self.assertIn("app.ttf", output)

    def test_dry_run_writes_nothing(self) -> None:
        code, output, _ = self.run_cli(
            str(self.font_path), str(self.root), "--dry-run", "--ksx1001"
        )
        self.assertEqual(code, 0)
        self.assertIn("dry run", output)
        self.assertEqual(list(self.root.glob("*.subset.*")), [])

    def test_missing_font_is_exit_code_2(self) -> None:
        code, _, err = self.run_cli(str(self.root / "nope.ttf"))
        self.assertEqual(code, 2)
        self.assertIn("no such font file", err)

    def test_no_characters_is_exit_code_2(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        code, _, err = self.run_cli(str(self.font_path), str(empty), "--no-ascii")
        self.assertEqual(code, 2)
        self.assertIn("no characters", err)

    def test_output_may_not_overwrite_the_input(self) -> None:
        code, _, err = self.run_cli(str(self.font_path), "-o", str(self.font_path))
        self.assertEqual(code, 2)
        self.assertIn("output path is the input font", err)

    def test_flavor_and_output_name_must_agree(self) -> None:
        code, _, err = self.run_cli(
            str(self.font_path), "-o", str(self.root / "x.woff2"), "--flavor", "ttf"
        )
        self.assertEqual(code, 2)
        self.assertIn("compressed web format", err)
        self.assertFalse((self.root / "x.woff2").exists())

        code, _, err = self.run_cli(
            str(self.font_path), "-o", str(self.root / "y.ttf"), "--flavor", "woff2"
        )
        self.assertEqual(code, 2)
        self.assertIn("named as a plain font", err)

    def test_ext_flag_scans_new_extensions(self) -> None:
        extra = self.root / "data" / "strings.json"
        extra.parent.mkdir()
        extra.write_text('{"title": "새로운"}', encoding="utf-8")
        code, output, err = self.run_cli(str(self.font_path), str(extra.parent), "--ext", ".json")
        self.assertEqual(code, 0, err)
        self.assertIn("files", output)

    def test_strict_exits_3_when_a_requested_character_is_missing(self) -> None:
        # Only "한" is used, and only 힣 is missing from the font, so the message names it.
        source = self.root / "one" / "one.txt"
        source.parent.mkdir()
        source.write_text("한", encoding="utf-8")
        code, output, err = self.run_cli(
            str(self.font_path), str(source), "--no-ascii", "--extra", "힣", "--strict"
        )
        self.assertEqual(code, 3)
        self.assertIn("--strict", err)
        self.assertIn("힣", err)
        # The font is still written: the report is useful, the exit code is the signal.
        self.assertIn("Wrote", output)

    def test_strict_exits_0_when_every_character_is_present(self) -> None:
        source = self.root / "one" / "one.txt"
        source.parent.mkdir()
        source.write_text("한", encoding="utf-8")
        code, output, err = self.run_cli(
            str(self.font_path), str(source), "--no-ascii", "--extra", "한", "--strict"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Wrote", output)

    def test_css_prints_font_face_with_unicode_range(self) -> None:
        code, output, err = self.run_cli(
            str(self.font_path),
            str(self.root / "src"),
            "-o",
            str(self.root / "app.woff2"),
            "--flavor",
            "woff2",
            "--css",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("@font-face", output)
        self.assertIn('font-family: "app"', output)
        self.assertIn('url("app.woff2") format("woff2")', output)
        self.assertIn("unicode-range: U+", output)

    def test_css_flag_writes_a_stylesheet(self) -> None:
        css_path = self.root / "dist" / "fonts.css"
        code, output, err = self.run_cli(
            str(self.font_path), str(self.root / "src"), "--css", str(css_path)
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(css_path.is_file())
        text = css_path.read_text(encoding="utf-8")
        self.assertIn("@font-face", text)
        self.assertIn('font-family: "TestSans.subset"', text)
        self.assertIn("unicode-range: U+", text)
        self.assertIn(f"Wrote {css_path}", output)

    def test_css_unicode_range_lists_only_present_characters(self) -> None:
        source = self.root / "one" / "one.txt"
        source.parent.mkdir()
        source.write_text("한", encoding="utf-8")
        css_path = self.root / "only.css"
        code, _, err = self.run_cli(
            str(self.font_path),
            str(source),
            "--no-ascii",
            "--extra",
            "힣",
            "--css",
            str(css_path),
        )
        self.assertEqual(code, 0, err)
        # 힣 is requested but not in the font, so it must not be advertised to the browser.
        self.assertNotIn("U+D7A3", css_path.read_text(encoding="utf-8"))


class ReportTests(unittest.TestCase):
    def test_format_bytes(self) -> None:
        self.assertEqual(cli.format_bytes(512), "512 bytes")
        self.assertEqual(cli.format_bytes(2048), "2,048 bytes (2.0 KB)")
        self.assertEqual(cli.format_bytes(3 * 1024 * 1024), "3,145,728 bytes (3.00 MB)")

    def test_char_preview_truncates(self) -> None:
        self.assertEqual(cli.format_char_preview("가나다", limit=5), "가, 나, 다")
        self.assertEqual(cli.format_char_preview("가나다라", limit=2), "가, 나, ... (+2 more)")

    def test_css_unicode_range_compresses_runs(self) -> None:
        self.assertEqual(cli.css_unicode_range("AB가각힣"), "U+0041-0042, U+AC00-AC01, U+D7A3")
        self.assertEqual(cli.css_unicode_range("A"), "U+0041")
        self.assertEqual(cli.css_unicode_range(""), "")


if __name__ == "__main__":
    unittest.main()
