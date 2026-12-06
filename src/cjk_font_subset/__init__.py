"""cjk-font-subset — trim CJK/Korean web fonts to the glyphs a project actually uses.

The package ships one entry point, :func:`cjk_font_subset.cli.main`, which the
``cjk-subset`` console script calls. The subsetting itself is done by fontTools; this
package decides *which* characters to keep.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
