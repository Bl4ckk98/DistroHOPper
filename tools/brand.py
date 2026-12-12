"""Draw the DistroHOPper logo files from the mark and the Overpass typeface.

    python3 tools/brand.py

Writes the application icon (src/distrohopper/data/distrohopper.svg) and the
wordmarks used in the README (docs/assets). The wordmark text is converted to
outlines, so it looks the same where Overpass is not installed. Needs the
development extras: fonttools and uharfbuzz.

The mark: a road guide sign (the program's identity) with a hop from one
platform to another, the move from one distribution to the next.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONT = ROOT / "src/distrohopper/gui/fonts/Overpass-Bold.ttf"
SIGN = "#0D6B47"


def mark(x: float = 0, y: float = 0, size: float = 64) -> str:
    """The mark as SVG elements, drawn on a 64 unit grid and scaled to ``size``."""
    s = size / 64
    return (
        f'<g transform="translate({x:g} {y:g}) scale({s:g})">'
        f'<rect width="64" height="64" rx="14" fill="{SIGN}"/>'
        '<rect x="4.75" y="4.75" width="54.5" height="54.5" rx="10.25" fill="none" stroke="#fff" stroke-width="2.5"/>'
        '<rect x="11" y="44" width="14" height="5" rx="2.5" fill="#fff"/>'
        '<rect x="39" y="44" width="14" height="5" rx="2.5" fill="#fff"/>'
        '<path d="M18 39C20 10 44 10 46 38" fill="none" stroke="#fff" stroke-width="4" stroke-linecap="round"/>'
        '<path d="M41.3 32.8 46 38 49.9 32.2" fill="none" stroke="#fff" stroke-width="4" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        "</g>"
    )


def text_path(text: str, size: float) -> tuple[str, float, float, float]:
    """(path data, width, ascender, descender) of ``text`` set in Overpass Bold at ``size`` pixels."""
    import uharfbuzz as hb
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont

    data = FONT.read_bytes()
    font = TTFont(FONT)
    upem = font["head"].unitsPerEm
    scale = size / upem
    hb_font = hb.Font(hb.Face(data))
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hb_font, buf, {"kern": True, "liga": True})
    glyphs = font.getGlyphSet()
    order = font.getGlyphOrder()
    pen = SVGPathPen(glyphs)
    x = 0.0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        name = order[info.codepoint]
        transform = TransformPen(pen, (scale, 0, 0, -scale, (x + pos.x_offset) * scale, -pos.y_offset * scale))
        glyphs[name].draw(transform)
        x += pos.x_advance
    hhea = font["hhea"]
    return pen.getCommands(), x * scale, hhea.ascent * scale, -hhea.descent * scale


def wordmark(ink: str) -> str:
    size = 44
    path, width, _ascent, _descent = text_path("DistroHOPper", size)
    icon, gap, pad = 72, 20, 4
    cap = 0.7 * size  # Overpass cap height
    base = pad + icon / 2 + cap / 2
    w = pad * 2 + icon + gap + width
    h = icon + pad * 2
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" width="{w:.0f}" height="{h:.0f}" '
        'role="img" aria-label="DistroHOPper">'
        f"{mark(pad, pad, icon)}"
        f'<path transform="translate({pad + icon + gap:.2f} {base:.2f})" fill="{ink}" d="{path}"/>'
        "</svg>\n"
    )


def main() -> None:
    icon = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="DistroHOPper">{mark()}</svg>\n'
    (ROOT / "src/distrohopper/data/distrohopper.svg").write_text(icon, encoding="utf-8")
    assets = ROOT / "docs/assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "distrohopper-icon.svg").write_text(icon, encoding="utf-8")
    (assets / "distrohopper-wordmark.svg").write_text(wordmark("#1B2420"), encoding="utf-8")
    (assets / "distrohopper-wordmark-dark.svg").write_text(wordmark("#E3EAE6"), encoding="utf-8")
    print("written: src/distrohopper/data/distrohopper.svg, docs/assets/distrohopper-*.svg")


if __name__ == "__main__":
    main()
