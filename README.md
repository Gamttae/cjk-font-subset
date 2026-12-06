# cjk-font-subset

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](pyproject.toml)

A small CLI that scans your project for the characters it actually uses and trims a CJK
(or any) web font down to just those glyphs — so the font you ship is kilobytes instead of
megabytes.

```console
$ cjk-subset NotoSansKR.ttf src/ public/ --flavor woff2 -o dist/app.woff2
cjk-font-subset 0.1.0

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

```console
pip install cjk-font-subset

# .woff2 output additionally needs brotli
pip install "cjk-font-subset[woff2]"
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
```

The default output path is `<font>.subset.<ext>` next to the input font.

## Options

| Option | Meaning |
| --- | --- |
| `FONT` | Input font: `.ttf`, `.otf`, `.woff` or `.woff2`. |
| `PATHS...` | Files and directories to scan. A file given directly is always read; directories are walked recursively. |
| `-o, --output FILE` | Output path. Default: `<font>.subset.<ext>`. |
| `--ext EXTS` | Comma-separated source extensions to scan. Default: `.html .htm .js .jsx .ts .tsx .json .md .css .txt`. |
| `--ascii` / `--no-ascii` | Keep printable ASCII U+0020–U+007E. On by default. |
| `--ksx1001` | Keep all 2,350 KS X 1001 Hangul syllables — the common Korean set, so untranslated or user-entered Korean still renders. |
| `--extra TEXT` | Extra characters to keep, e.g. `--extra '★©'`. Repeatable. |
| `--flavor {keep,woff2,woff,ttf,otf}` | Output format. `keep` (default) follows the output name, or the input format. |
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
   glyph in the source font is not something subsetting can fix.

The subset keeps the font's OpenType features, name records, variable axes and hinting, so
stylistic sets and weight axes still work in the output.

## Good to know

- **Dynamic text is not scanned.** Player names, chat, or text loaded from a server can
  contain characters your sources never mention. For Korean, `--ksx1001` covers the
  common syllable set; otherwise add characters with `--extra`.
- **Already-subset fonts are not improved.** Running it twice on the same inputs is a
  no-op, not a smaller file.
- **Variable fonts** are subset along their axes, not instanced. Use a tool like
  `fonttools varLib.instancer` first if you want a single weight.
- `.woff2` output needs `brotli`; `.woff` and `.ttf`/`.otf` do not.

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
