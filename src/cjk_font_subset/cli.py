"""Command-line interface: scan a project for the characters it uses and subset a font to them."""

from __future__ import annotations

import argparse
import os
import sys
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from ._ksx1001 import KSX1001_SET

DEFAULT_EXTENSIONS: tuple[str, ...] = (
    ".html",
    ".htm",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".vue",
    ".svelte",
    ".py",
    ".lua",
    ".json",
    ".md",
    ".css",
    ".txt",
)

DEFAULT_SKIP_DIRS: frozenset[str] = frozenset({"node_modules", ".git", "dist", "build"})

ASCII_PRINTABLE: str = "".join(chr(cp) for cp in range(0x20, 0x7F))

FONT_SUFFIXES: tuple[str, ...] = (".ttf", ".otf", ".woff", ".woff2")

#: Output suffix -> CSS ``format()`` hint for the ``@font-face`` snippet.
CSS_FORMATS: dict[str, str] = {
    ".woff2": "woff2",
    ".woff": "woff",
    ".ttf": "truetype",
    ".otf": "opentype",
}

#: Output flavour name -> (fontTools flavour, output suffix). ``None`` means a plain sfnt.
FLAVORS: dict[str, tuple[str | None, str | None]] = {
    "keep": (None, None),
    "woff2": ("woff2", ".woff2"),
    "woff": ("woff", ".woff"),
    "ttf": (None, ".ttf"),
    "otf": (None, ".otf"),
}

#: Characters that are never worth keeping: control, format, surrogate, private-use and
#: unassigned code points. Line breaks and tabs are dropped too, which the control
#: category already covers.
_DROPPED_CATEGORIES: frozenset[str] = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})


class FontError(Exception):
    """Raised when a font cannot be read, subset or written."""


# --------------------------------------------------------------------------------------
# Character collection
# --------------------------------------------------------------------------------------


@dataclass
class ScanStats:
    """What the scan actually looked at, for the summary."""

    files: int = 0
    bytes_read: int = 0
    encodings: dict[str, int] = field(default_factory=dict)


@dataclass
class Charset:
    """The set of characters to keep and how much each source contributed."""

    chars: set[str]
    from_sources: int
    ascii_added: int
    ksx1001_added: int
    extra_added: int

    def __len__(self) -> int:
        return len(self.chars)


def is_keepable(char: str) -> bool:
    """True for characters that make sense in a font subset."""
    return unicodedata.category(char) not in _DROPPED_CATEGORIES


def chars_from_text(text: str) -> set[str]:
    """Unique, keepable characters used by ``text``."""
    return {char for char in text if is_keepable(char)}


def normalize_extensions(values: Sequence[str] | None) -> tuple[str, ...]:
    """Turn ``--ext .py,py`` / repeated ``--ext`` into a tuple of dotted, lower-case suffixes."""
    if not values:
        return DEFAULT_EXTENSIONS
    extensions: list[str] = []
    for value in values:
        for part in value.split(","):
            part = part.strip().lower()
            if not part:
                continue
            if not part.startswith("."):
                part = "." + part
            if part not in extensions:
                extensions.append(part)
    return tuple(extensions) or DEFAULT_EXTENSIONS


def iter_source_files(
    paths: Iterable[str | os.PathLike[str]],
    extensions: Sequence[str],
    skip_dirs: frozenset[str],
) -> Iterator[Path]:
    """Yield the files to read.

    A path given directly is always read, whatever its extension. A directory is walked
    recursively, keeping only files whose extension is in ``extensions`` and skipping the
    build and dependency directories named in ``skip_dirs``.
    """
    for raw in paths:
        path = Path(raw)
        if path.is_file():
            yield path
        elif path.is_dir():
            for root, dirs, filenames in os.walk(path):
                dirs[:] = sorted(d for d in dirs if d.lower() not in skip_dirs)
                for name in sorted(filenames):
                    if name.lower().endswith(tuple(extensions)):
                        yield Path(root) / name
        else:
            raise FileNotFoundError(f"{path}: no such file or directory")


def read_text(path: Path) -> tuple[str, str]:
    """Read a source file as text, returning ``(text, encoding)``.

    UTF-8 (with or without BOM) is tried first, then CP949/EUC-KR for projects still
    saved in a Korean legacy encoding, then UTF-8 with replacement characters so that a
    single bad byte never loses the rest of a file.
    """
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace"), "utf-8 (lossy)"


def build_charset(
    files: Iterable[Path],
    *,
    include_ascii: bool = True,
    include_ksx1001: bool = False,
    extra_texts: Sequence[str] = (),
    stats: ScanStats | None = None,
) -> Charset:
    """Collect the characters used by ``files`` plus the requested standard sets."""
    stats = stats if stats is not None else ScanStats()
    used: set[str] = set()

    for path in files:
        text, encoding = read_text(path)
        size = path.stat().st_size
        stats.files += 1
        stats.bytes_read += size
        stats.encodings[encoding] = stats.encodings.get(encoding, 0) + 1
        used |= chars_from_text(text)

    from_sources = len(used)

    ascii_added = 0
    if include_ascii:
        before = len(used)
        used.update(ASCII_PRINTABLE)
        ascii_added = len(used) - before

    ksx_added = 0
    if include_ksx1001:
        before = len(used)
        used.update(KSX1001_SET)
        ksx_added = len(used) - before

    extra_added = 0
    for text in extra_texts:
        before = len(used)
        used.update(chars_from_text(text))
        extra_added += len(used) - before

    return Charset(
        chars=used,
        from_sources=from_sources,
        ascii_added=ascii_added,
        ksx1001_added=ksx_added,
        extra_added=extra_added,
    )


# --------------------------------------------------------------------------------------
# Font subsetting
# --------------------------------------------------------------------------------------


@dataclass
class SubsetReport:
    input_path: Path
    output_path: Path
    bytes_before: int
    bytes_after: int
    glyphs_before: int
    glyphs_after: int
    requested: int
    present: int
    missing: list[str]
    verified: bool | None

    @property
    def saved_bytes(self) -> int:
        return self.bytes_before - self.bytes_after

    @property
    def saved_ratio(self) -> float:
        if not self.bytes_before:
            return 0.0
        return self.saved_bytes / self.bytes_before


def _import_fonttools():
    try:
        from fontTools import subset as ftsubset
        from fontTools.ttLib import TTFont
    except ImportError as exc:  # pragma: no cover - only when the dependency is missing
        raise FontError(
            "fontTools is required but not installed. Install it with: pip install fonttools"
        ) from exc
    return ftsubset, TTFont


def default_output_path(font_path: Path, flavor: str) -> Path:
    """``<name>.subset<ext>`` next to the input, with the extension the flavour implies."""
    _, suffix = FLAVORS[flavor]
    suffix = suffix or font_path.suffix
    return font_path.with_name(f"{font_path.stem}.subset{suffix}")


def resolve_flavor(flavor: str, font_path: Path, output_path: Path | None = None) -> str | None:
    """Turn the ``--flavor`` name into the flavour to write.

    ``keep`` means "same container as the file being written": the output extension when
    the caller chose one (``-o app.woff2``), otherwise the input's. Without this, keeping
    a ``.woff2`` font would quietly write an uncompressed ``.ttf`` under a ``.woff2`` name.
    """
    if flavor != "keep":
        return FLAVORS[flavor][0]
    for path in (output_path, font_path):
        if path is None:
            continue
        suffix = path.suffix.lower()
        if suffix == ".woff2":
            return "woff2"
        if suffix == ".woff":
            return "woff"
    return None


def subset_font(
    font_path: Path,
    chars: Iterable[str],
    output_path: Path,
    *,
    flavor: str = "keep",
) -> SubsetReport:
    """Subset ``font_path`` to ``chars`` and write it to ``output_path``.

    Characters the font does not contain are reported rather than treated as an error:
    a missing glyph in the source font is not something subsetting can fix.
    """
    ftsubset, TTFont = _import_fonttools()

    font_flavor = resolve_flavor(flavor, font_path, output_path)
    options = ftsubset.Options()
    options.flavor = font_flavor
    # Keep every OpenType feature (ss01, kern, ...) the original font shipped: Korean
    # fonts often put their nicer forms behind stylistic sets.
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.name_legacy = True
    options.name_languages = ["*"]
    options.drop_tables = []
    options.notdef_outline = True
    options.recalc_bounds = True

    try:
        font = ftsubset.load_font(os.fspath(font_path), options)
    except FileNotFoundError as exc:
        raise FontError(f"{font_path}: no such font file") from exc
    except Exception as exc:  # fontTools raises several unrelated types for bad fonts
        raise FontError(f"{font_path}: cannot read font ({exc})") from exc

    cmap = font.getBestCmap() or {}
    requested = sorted(set(chars))
    present = [char for char in requested if ord(char) in cmap]
    missing = [char for char in requested if ord(char) not in cmap]
    if not present:
        raise FontError(
            f"{font_path}: none of the {len(requested)} requested characters exist in this font"
        )

    glyphs_before = len(font.getGlyphOrder())
    subsetter = ftsubset.Subsetter(options=options)
    subsetter.populate(text="".join(present))
    subsetter.subset(font)
    font.flavor = font_flavor

    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        ftsubset.save_font(font, os.fspath(output_path), options)
    except ImportError as exc:
        raise FontError(_missing_woff2_help(font_flavor, exc)) from exc
    except Exception as exc:
        if font_flavor == "woff2" and "brotli" in str(exc).lower():
            raise FontError(_missing_woff2_help(font_flavor, exc)) from exc
        raise FontError(f"{output_path}: cannot write font ({exc})") from exc
    finally:
        constructed = len(font.getGlyphOrder())
        font.close()

    verified: bool | None
    try:
        check = TTFont(os.fspath(output_path))
        written_cmap = check.getBestCmap() or {}
        verified = all(ord(char) in written_cmap for char in present)
        check.close()
    except Exception:
        verified = None

    return SubsetReport(
        input_path=font_path,
        output_path=output_path,
        bytes_before=font_path.stat().st_size,
        bytes_after=output_path.stat().st_size,
        glyphs_before=glyphs_before,
        glyphs_after=constructed,
        requested=len(requested),
        present=len(present),
        missing=missing,
        verified=verified,
    )


def _missing_woff2_help(flavor: str | None, exc: BaseException) -> str:
    if flavor == "woff2":
        return (
            "writing .woff2 needs the optional brotli dependency. "
            "Install it with: pip install 'cjk-font-subset[woff2]'  "
            f"(or use --flavor woff/ttf) [{exc}]"
        )
    return f"cannot write font: {exc}"


# --------------------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------------------


def format_bytes(count: int) -> str:
    """``1,234,567 bytes (1.18 MB)`` — exact bytes first, a human size after."""
    if count >= 1024 * 1024:
        return f"{count:,} bytes ({count / (1024 * 1024):.2f} MB)"
    if count >= 1024:
        return f"{count:,} bytes ({count / 1024:.1f} KB)"
    return f"{count:,} bytes"


def format_char_preview(chars: Iterable[str], limit: int = 8) -> str:
    items = list(chars)
    shown = ", ".join(items[:limit])
    if len(items) > limit:
        shown += f", ... (+{len(items) - limit} more)"
    return shown


def print_summary(charset: Charset, stats: ScanStats, out=print) -> None:
    out(f"  files         {stats.files:,} read ({format_bytes(stats.bytes_read)})")
    out(f"  characters    {len(charset):,} unique")
    parts = [
        f"from sources {charset.from_sources:,}",
        f"ASCII +{charset.ascii_added:,}",
    ]
    if charset.ksx1001_added:
        parts.append(f"KS X 1001 +{charset.ksx1001_added:,}")
    if charset.extra_added:
        parts.append(f"extra +{charset.extra_added:,}")
    out("                " + " | ".join(parts))


def css_unicode_range(chars: Iterable[str]) -> str:
    """Compress code points into an ``@font-face`` ``unicode-range`` value.

    Consecutive code points collapse into ``U+AC00-AC1F``; single points stay
    ``U+0041``. The value is what tells a browser which characters it may use
    this file for, so a subset font is only downloaded when the page needs it.
    """
    codepoints = sorted({ord(char) for char in chars})
    if not codepoints:
        return ""

    ranges: list[tuple[int, int]] = []
    start = previous = codepoints[0]
    for point in codepoints[1:]:
        if point == previous + 1:
            previous = point
            continue
        ranges.append((start, previous))
        start = previous = point
    ranges.append((start, previous))

    parts: list[str] = []
    for first, last in ranges:
        if first == last:
            parts.append(f"U+{first:04X}")
        else:
            parts.append(f"U+{first:04X}-{last:04X}")
    return ", ".join(parts)


def build_font_face_css(
    output_path: Path,
    chars: Iterable[str],
    *,
    family: str | None = None,
    font_display: str = "swap",
) -> str:
    """Build an ``@font-face`` rule for the font just written.

    ``family`` defaults to the output file's stem, so ``-o dist/app.woff2``
    yields ``font-family: "app"``. The ``unicode-range`` lists the characters the
    subset actually contains, which lets the browser skip the download for text
    outside it.
    """
    family = family or output_path.stem
    suffix = output_path.suffix.lower()
    format_hint = CSS_FORMATS.get(suffix)
    source = f'url("{output_path.name}")'
    if format_hint:
        source += f' format("{format_hint}")'

    lines = [
        "@font-face {",
        f'  font-family: "{family}";',
        f"  src: {source};",
        f"  font-display: {font_display};",
    ]
    unicode_range = css_unicode_range(chars)
    if unicode_range:
        lines.append(f"  unicode-range: {unicode_range};")
    lines.append("}")
    return "\n".join(lines) + "\n"


def print_report(report: SubsetReport, out=print) -> None:
    out(f"  glyphs        {report.glyphs_before:,} -> {report.glyphs_after:,}")
    out(
        f"  size          {format_bytes(report.bytes_before)} -> {format_bytes(report.bytes_after)}"
    )
    out(
        f"  saved         {report.saved_bytes:,} bytes ({report.saved_ratio:.1%})"
        if report.saved_bytes >= 0
        else f"  grew          {abs(report.saved_bytes):,} bytes"
    )
    if report.missing:
        out(
            f"  not in font   {len(report.missing):,} of {report.requested:,} requested: "
            f"{format_char_preview(report.missing)}"
        )
    else:
        out(f"  coverage      all {report.requested:,} requested characters are in the font")
    if report.verified is True:
        out(f"  verified      output contains all {report.present:,} subset characters")
    elif report.verified is False:
        out("  verified      WARNING: output is missing characters that were in the source")


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cjk-subset",
        description=(
            "Trim a CJK/Korean web font down to the glyphs your project actually uses, "
            "so the font you ship stays small."
        ),
        epilog=(
            "examples:\n"
            "  cjk-subset Pretendard-Regular.ttf src/ public/ -o dist/app.woff2 --flavor woff2\n"
            "  cjk-subset NotoSansKR.otf src/ --ksx1001 --extra '★☆'\n"
            "  cjk-subset MyFont.ttf --ksx1001 -o MyFont.subset.ttf --ext .html,.ts\n"
            "  cjk-subset MyFont.ttf src/ --strict --css dist/font.css\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("font", help="input font file (.ttf, .otf, .woff, .woff2)")
    parser.add_argument(
        "paths",
        nargs="*",
        help="files or directories to scan for used characters (default: none, so only "
        "--ascii/--ksx1001/--extra characters are kept)",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="FILE",
        help="output font path (default: <font>.subset.<ext> next to the input)",
    )
    parser.add_argument(
        "--ext",
        action="append",
        metavar="EXTS",
        help="comma-separated source extensions to scan (default: "
        + " ".join(DEFAULT_EXTENSIONS)
        + ")",
    )
    parser.add_argument(
        "--ascii",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="keep printable ASCII U+0020-U+007E (default: on; use --no-ascii to disable)",
    )
    parser.add_argument(
        "--ksx1001",
        action="store_true",
        help="keep all 2,350 KS X 1001 Hangul syllables, so text you never scanned still renders",
    )
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        metavar="TEXT",
        help="extra characters to keep, e.g. --extra '★☆©' (repeatable)",
    )
    parser.add_argument(
        "--flavor",
        choices=tuple(FLAVORS),
        default="keep",
        help="output flavour: keep (same as input), woff2, woff, ttf or otf (default: keep)",
    )
    parser.add_argument(
        "--skip",
        action="append",
        default=[],
        metavar="DIR",
        help="extra directory names to skip while scanning (repeatable)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit non-zero (3) when any requested character is missing from the font",
    )
    parser.add_argument(
        "--css",
        nargs="?",
        const="-",
        metavar="FILE",
        help="emit an @font-face snippet for the output font; omit FILE to print it",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report the characters that would be kept and stop before writing anything",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="only print errors")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out = (lambda *a, **k: None) if args.quiet else print

    font_path = Path(args.font)
    if not font_path.is_file():
        print(f"cjk-subset: error: {font_path}: no such font file", file=sys.stderr)
        return 2
    if font_path.suffix.lower() not in FONT_SUFFIXES:
        print(
            f"cjk-subset: error: {font_path}: unsupported font type "
            f"({', '.join(FONT_SUFFIXES)} are supported)",
            file=sys.stderr,
        )
        return 2

    extensions = normalize_extensions(args.ext)
    skip_dirs = DEFAULT_SKIP_DIRS | {value.strip().lower() for value in args.skip if value.strip()}

    out(f"cjk-font-subset {__version__}")
    out("")

    stats = ScanStats()
    try:
        files = list(iter_source_files(args.paths, extensions, skip_dirs))
    except FileNotFoundError as exc:
        print(f"cjk-subset: error: {exc}", file=sys.stderr)
        return 2

    charset = build_charset(
        files,
        include_ascii=args.ascii,
        include_ksx1001=args.ksx1001,
        extra_texts=args.extra,
        stats=stats,
    )
    out("Scanning")
    print_summary(charset, stats, out=out)

    if not charset.chars:
        print(
            "cjk-subset: error: no characters to keep (nothing was scanned and no "
            "--ascii/--ksx1001/--extra characters were given)",
            file=sys.stderr,
        )
        return 2

    output_path = Path(args.output) if args.output else default_output_path(font_path, args.flavor)
    if output_path.resolve() == font_path.resolve():
        print(
            "cjk-subset: error: the output path is the input font; choose another -o path",
            file=sys.stderr,
        )
        return 2
    if (
        args.flavor != "keep"
        and resolve_flavor(args.flavor, font_path, output_path) is None
        and output_path.suffix.lower() in (".woff", ".woff2")
    ):
        print(
            f"cjk-subset: error: --flavor {args.flavor} writes a plain font, but "
            f"{output_path.name} is a compressed web format; use a matching -o name or "
            f"--flavor {output_path.suffix.lstrip('.').lower()}",
            file=sys.stderr,
        )
        return 2
    resolved_flavor = resolve_flavor(args.flavor, font_path, output_path)
    if resolved_flavor in ("woff", "woff2") and output_path.suffix.lower() in (".ttf", ".otf"):
        print(
            f"cjk-subset: error: --flavor {args.flavor} writes a .{resolved_flavor} font, "
            f"but {output_path.name} is named as a plain font",
            file=sys.stderr,
        )
        return 2

    if args.dry_run:
        out("")
        out(f"Would subset {font_path} -> {output_path} ({args.flavor})")
        out(f"  requested characters: {len(charset):,}")
        out("  dry run: no font written")
        if args.css is not None:
            out("  dry run: no CSS written")
        return 0

    out("")
    out(f"Subsetting {font_path}")
    try:
        report = subset_font(font_path, charset.chars, output_path, flavor=args.flavor)
    except FontError as exc:
        print(f"cjk-subset: error: {exc}", file=sys.stderr)
        return 1

    print_report(report, out=out)
    out("")
    out(f"Wrote {report.output_path}")

    present_chars = set(charset.chars) - set(report.missing)
    if args.css is not None:
        snippet = build_font_face_css(report.output_path, present_chars)
        if args.css == "-":
            print("")
            print(snippet, end="")
        else:
            css_path = Path(args.css)
            css_path.parent.mkdir(parents=True, exist_ok=True)
            css_path.write_text(snippet, encoding="utf-8")
            out(f"Wrote {css_path}")

    if args.strict and report.missing:
        print(
            f"cjk-subset: error: --strict: {len(report.missing):,} of {report.requested:,} "
            f"requested characters are not in {font_path.name}: "
            f"{format_char_preview(report.missing)}",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
