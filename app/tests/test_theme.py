# Window colours read from theme.css meet the WCAG contrast floors in both schemes, with translucent text blended
# onto the fill it sits on.
import pytest

from uofg_schedule_exporter.theme import RESULTS, blend, colors, tokens


def luminance(color):
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_blends_translucent_colours_onto_the_fill_under_them():
    assert blend("#00000080", "#ffffff") == "#7f7f7f"
    assert blend("#123456", "#ffffff") == "#123456"


def test_dark_scheme_reads_its_own_tokens():
    assert luminance(colors(True)["surface-canvas"]) < 0.05 < luminance(colors(False)["surface-canvas"])


@pytest.mark.parametrize("dark", [False, True])
def test_window_text_meets_4_5_to_1_in_both_schemes(dark):
    raw, p = tokens(dark), colors(dark)
    surfaces = ("surface-canvas", "surface-raised", "surface-raised-hover", "control-ghost-hover")
    pairs = [(text, fill) for fill in surfaces for text in ("text-primary", "text-secondary")]
    pairs += [(text, tint) for tint, ink, _ in RESULTS.values() for text in (ink, "text-primary", "text-secondary")]
    pairs += [("text-primary", f"control-neutral{state}") for state in ("", "-hover", "-pressed")]
    pairs += [("text-on-brand", f"fill-brand{state}") for state in ("", "-hover", "-pressed")]

    for text, fill in pairs:
        assert contrast(blend(raw[text], p[fill]), p[fill]) >= 4.5, (text, fill)
    for text, fill in (("text-disabled", "control-neutral"), ("text-on-brand-disabled", "fill-brand-disabled")):
        assert contrast(blend(raw[text], p[fill]), p[fill]) >= 3, (text, fill)
    assert contrast(p["edge-field"], p["surface-canvas"]) >= 3
