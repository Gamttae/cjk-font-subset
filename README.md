# cjk-font-subset

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)

A small CLI that scans your project for the characters it actually uses and trims a CJK
(or any) web font down to just those glyphs — so the font you ship is kilobytes instead of
megabytes.

```console
$ cjk-subset NotoSansKR.ttf src/ public/ --flavor woff2 -o dist/app.woff2
cjk-font-subset 0.1.1

Scanning
  files         2 read (326 bytes)
  characters    123 unique
                from sources 66 | ASCII +57

Subsetting NotoSansKR.ttf
  glyphs        24,964 -> 490
  size          10,414,588 bytes (9.93 MB) -> 51,392 bytes (50.2 KB)
  saved         10,363,196 bytes (99.5%)
  coverage      all 123 requested characters are in the font
  verified      output contains all 123 subset characters

Wrote dist/app.woff2
```

## Why

A full Korean or CJK font is 5–20 MB. A font file is also the single heaviest asset in a
web build — heavier than most games' whole asset folder. Shipping the whole thing for a
menu screen that uses 80 characters is a bad trade, and browser font loading makes the
first screen wait for it.

Big build pipelines solve this with font services. A small game, an offline build, or a
CI job that must not depend on a third-party API just needs to do it locally — that is
what this tool is for. Point it at your sources, get a font with the glyphs you use.

## Install

The package is not on PyPI yet, so install it from the repository:

```console
pip install git+https://github.com/Gamttae/cjk-font-subset.git

# .woff2 output additionally needs brotli
pip install "cjk-font-subset[woff2] @ git+https://github.com/Gamttae/cjk-font-subset.git"
```

For an isolated CLI:

```console
pipx install git+https://github.com/Gamttae/cjk-font-subset.git
```

From a checkout:

```console
git clone https://github.com/Gamttae/cjk-font-subset
cd cjk-font-subset
pip install -e ".[woff2]"
```

Requires Python 3.9+ and [fontTools](https://github.com/fonttools/fonttools) (installed
automatically).

## Quick start

```console
# Subset to the characters used in your sources, same format as the input
cjk-subset MyFont.ttf src/

# Emit a compressed web font
cjk-subset MyFont.ttf src/ public/ --flavor woff2 -o dist/font.woff2

# Korean UI text, plus every KS X 1001 syllable so text you never scanned still renders
cjk-subset NotoSansKR.otf src/ --ksx1001 -o dist/font.otf

# No sources at all: keep printable ASCII plus all common Hangul syllables
cjk-subset MyFont.ttf --ksx1001 --extra "★©" -o MyFont.subset.ttf

# Fail the build if a character you use is not in the font, and write the @font-face CSS
cjk-subset NotoSansKR.ttf src/ -o dist/font.woff2 --flavor woff2 --strict --css dist/font.css
```

The default output path is `<font>.subset.<ext>` next to the input font.

## Options

| Option | Meaning |
| --- | --- |
| `FONT` | Input font: `.ttf`, `.otf`, `.woff` or `.woff2`. |
| `PATHS...` | Files and directories to scan. A file given directly is always read; directories are walked recursively. |
| `-o, --output FILE` | Output path. Default: `<font>.subset.<ext>`. |
| `--ext EXTS` | Comma-separated source extensions to scan. Default: `.html .htm .js .jsx .ts .tsx .vue .svelte .py .lua .json .md .css .txt`. |
| `--ascii` / `--no-ascii` | Keep printable ASCII U+0020–U+007E. On by default. |
| `--ksx1001` | Keep all 2,350 KS X 1001 Hangul syllables — the common Korean set, so untranslated or user-entered Korean still renders. Read the tofu note below before relying on it for arbitrary Korean. |
| `--extra TEXT` | Extra characters to keep, e.g. `--extra '★©'`. Repeatable. |
| `--flavor {keep,woff2,woff,ttf,otf}` | Output format. `keep` (default) follows the output name, or the input format. |
| `--strict` | Exit with code `3` when any requested character is missing from the font (the font is still written). For CI: a missing glyph becomes a failed build instead of a warning. |
| `--css [FILE]` | Emit an `@font-face` rule for the output font, including a `unicode-range` of the characters it contains. Without `FILE` it prints to stdout; with `FILE` it writes the stylesheet. |
| `--skip DIR` | Extra directory names to skip. Repeatable. |
| `--dry-run` | Report the characters and stop before writing anything. |
| `-q, --quiet` | Only print errors. |

`node_modules`, `.git`, `dist` and `build` are always skipped.

## How characters are chosen

1. Every scanned file is read as UTF-8 (BOM-tolerant), then CP949/EUC-KR, then UTF-8 with
   replacement characters so one bad byte never costs you the rest of the file.
2. Control and format characters are dropped; everything else is collected into one set.
3. `--ascii`, `--ksx1001` and `--extra` add their characters on top.
4. Characters the font does not have are reported, not treated as an error — a missing
   glyph in the source font is not something subsetting can fix. Add `--strict` to make
   such a gap fail the run instead.

The subset keeps the font's OpenType features, name records, variable axes and hinting, so
stylistic sets and weight axes still work in the output.

## Good to know

- **Dynamic text is not scanned.** Player names, chat, or text loaded from a server can
  contain characters your sources never mention. For Korean, `--ksx1001` covers the
  2,350 KS X 1001 syllables, not the full 11,172-syllable block — see the tofu section
  below; otherwise add characters with `--extra`.
- **Already-subset fonts are not improved.** Running it twice on the same inputs is a
  no-op, not a smaller file.
- **Variable fonts** are subset along their axes, not instanced. Use a tool like
  `fonttools varLib.instancer` first if you want a single weight.
- `.woff2` output needs `brotli`; `.woff` and `.ttf`/`.otf` do not.

## KS X 1001 is not all of Hangul (the tofu risk)

Hangul is a combinatorial script: 19 initials x 21 vowels x 28 finals = **11,172
modern syllables** (U+AC00-U+D7A3). KS X 1001 / EUC-KR (완성형) encodes only the
**2,350 syllables** a 1990s character set treated as common.

`--ksx1001` keeps exactly those 2,350 syllables, so:

- Common UI, menu and chat Korean is covered.
- A rare syllable is **not**. Names, place names, literary words and fantasy or
esports naming regularly use syllables outside the 2,350, and they render as
tofu (□) with the subset font even though the original font contained them.
- A modern Korean IME can produce any of the 11,172 syllables, so text a user
types (a nickname, a save-file name) is the usual place this shows up.

Choose one of these:

1. **Scan the real sources** (the default). That covers exactly the strings you
   ship, including every syllable in your UI and story text.
2. **Add known extras** with `--extra TEXT` — a list of player names, a word
   list, a generated string.
3. **Keep the whole syllable block** from a font that has it. Write the range to
   a text file and pass the file as a source; a file given directly is always
   read whatever its extension:

   ```console
   python -c 'import sys; sys.stdout.write("".join(chr(c) for c in range(0xAC00, 0xD7A4)))' > hangul.txt
   cjk-subset NotoSansKR.ttf src/ hangul.txt -o dist/font.woff2 --flavor woff2
   ```

   It costs more bytes than 2,350 syllables but removes the tofu risk; how much
   depends on the font, so compare the reported size.

Either way the tool never drops a character silently: characters missing from
the font are listed in the report, and `--strict` turns them into a failed
build.

## Wiring the subset into a page

`--css` emits an `@font-face` rule for the font that was just written:

```css
@font-face {
  font-family: "font";
  src: url("font.woff2") format("woff2");
  font-display: swap;
  unicode-range: U+0020-007E, U+00A1, U+AC00-AC01, ...;
}
```

The family defaults to the output file's stem (`-o dist/app.woff2` ->
`font-family: "app"`), so rename the file or edit that one line if you already
have a family name. `unicode-range` lists the characters the subset actually
contains (missing ones are left out), which lets a browser skip downloading the
font for text outside it. With no `FILE`, `--css` prints the rule to stdout after
the report; `--quiet` drops the report so the output is valid CSS on its own:

```console
cjk-subset NotoSansKR.ttf src/ -o dist/app.woff2 --flavor woff2 --css dist/app.css
cjk-subset MyFont.ttf --ksx1001 -o dist/app.woff2 --flavor woff2 --css --quiet > app.css
```

## Development

```console
git clone https://github.com/Gamttae/cjk-font-subset
cd cjk-font-subset
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"

python -m unittest discover -s tests -v
# or
pytest
```

Tests build their own small TrueType font with `fontTools`, so they need no font files and
no network. The `.woff2` round-trip test is skipped when `brotli` is not installed.

## License

MIT — see [LICENSE](LICENSE).
