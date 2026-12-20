# Window colours, ttk styles and icons, taken from the extension so both tools
# look the same. Tk has no alpha, so translucent tokens are blended onto the
# fill under them. Rounded shapes and icons are SVG images, which need Tk 8.7 or
# later. Older Tk keeps square shapes and no icons.
import logging
import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from . import EXTENSION_DIR

THEME_PATH = EXTENSION_DIR / "src" / "theme.css"
ICON_DIR = EXTENSION_DIR / "icons" / "lucide"
RING = 3
FRAME_EDGE = RING + 3
RESULTS = {
    "running": ("surface-recessed", "text-primary", "loader-circle"),
    "done": ("tint-success", "text-success-on-tint", "circle-check"),
    "partial": ("tint-warning", "text-warning-on-tint", "triangle-alert"),
    "failed": ("tint-danger", "text-danger-on-tint", "circle-x"),
}

log = logging.getLogger(__name__)


def blend(color: str, under: str) -> str:
    if len(color) == 7:
        return color
    alpha = int(color[7:], 16) / 255
    channels = (round(int(color[i : i + 2], 16) * alpha + int(under[i : i + 2], 16) * (1 - alpha)) for i in (1, 3, 5))
    return "#" + "".join(f"{c:02x}" for c in channels)


def tokens(dark: bool) -> dict[str, str]:
    light, night = [
        dict(re.findall(r"--([\w-]+):\s*(#[0-9a-f]{6,8});", block))
        for block in re.findall(r":root\s*\{([^}]*)\}", THEME_PATH.read_text("utf-8"))
    ][:2]
    return {**light, **night} if dark else light


def colors(dark: bool) -> dict[str, str]:
    raw = tokens(dark)
    return {
        name: blend(value, raw["field-fill" if name.startswith("edge-") else "surface-canvas"])
        for name, value in raw.items()
    }


def apply_styles(root: tk.Tk, dark: bool, em: int) -> tuple[list, dict[str, tk.PhotoImage]]:
    raw, p = tokens(dark), colors(dark)
    base = tkfont.nametofont("TkDefaultFont")
    bold, small = base.copy(), base.copy()
    bold.configure(weight="bold")
    small.configure(size=round(base.actual("size") * 0.875))
    canvas, raised = p["surface-canvas"], p["surface-raised"]
    gap = round(em * 0.375)
    root.configure(background=canvas)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.layout("Ghost.TButton", style.layout("TButton"))
    style.configure(
        ".",
        background=canvas,
        foreground=p["text-primary"],
        focuscolor=p["focus-ring"],
        focussolid=True,
        focusthickness=2,
        bordercolor=p["edge-field"],
        lightcolor=canvas,
        darkcolor=canvas,
        troughcolor=p["control-neutral"],
    )
    style.configure("Heading.TLabel", font=bold)
    style.configure("Secondary.TLabel", foreground=p["text-secondary"])
    style.configure("Seam.TFrame", background=blend(raw["edge-normal"], raised))
    style.configure("RowSecondary.TLabel", background=raised, foreground=blend(raw["text-secondary"], raised))

    for kind, fill in (("Row", raised), ("RowHover", p["surface-raised-hover"])):
        style.configure(f"{kind}.TFrame", background=fill)
        style.configure(f"{kind}.TCheckbutton", background=fill)
        style.map(f"{kind}.TCheckbutton", background=[("active", fill)])
        style.configure(
            f"{kind}Detail.TLabel", background=fill, font=small, foreground=blend(raw["text-secondary"], fill)
        )
    frames = [("Group", raised, blend(raw["edge-medium"], raised))]

    for state, (tint, ink, _) in RESULTS.items():
        kind, fill = state.title(), p[tint]
        frames.append((kind, fill, blend(raw["edge-light"], fill)))
        style.configure(f"{kind}.TLabel", background=fill)
        style.configure(f"{kind}Time.TLabel", background=fill, foreground=blend(raw["text-secondary"], fill))
        style.configure(f"{kind}Status.TLabel", background=fill, foreground=p[ink], font=bold, space=gap)
    for kind, fill, edge in frames:
        style.configure(f"{kind}.TFrame", background=fill, bordercolor=edge, relief="solid", borderwidth=1)
    neutral = [p[f"control-neutral{suffix}"] for suffix in ("", "-hover", "-pressed", "")]
    brand = [p[f"fill-brand{suffix}"] for suffix in ("", "-hover", "-pressed", "-disabled")]
    buttons = {
        "TButton": (neutral, p["text-primary"], blend(raw["text-disabled"], neutral[3]), p["edge-field"]),
        "Primary.TButton": (brand, p["text-on-brand"], blend(raw["text-on-brand-disabled"], brand[3]), ""),
        "Ghost.TButton": ([canvas, p["control-ghost-hover"], neutral[2], canvas], p["text-secondary"], "", ""),
    }

    for name, (fills, text, faded, edge) in buttons.items():
        rest, hover, pressed, disabled = fills
        by_state = [("disabled", disabled), ("pressed", pressed), ("active", hover)]
        style.configure(
            name,
            background=rest,
            foreground=text,
            bordercolor=edge or rest,
            lightcolor=rest,
            darkcolor=rest,
            padding=(em, round(em * 0.625)),
            anchor="center",
            relief="flat",
        )
        style.map(
            name,
            background=by_state,
            lightcolor=by_state,
            darkcolor=by_state,
            foreground=[("disabled", faded)] if faded else [],
            bordercolor=[("disabled", p["edge-raised"])] if edge else by_state,
        )
    style.configure("Ghost.TButton", padding=(0, gap, em // 2, gap), anchor="w", space=gap)
    style.configure(
        "TCheckbutton",
        indicatorbackground=p["field-fill"],
        indicatorforeground=p["text-on-brand"],
        upperbordercolor=p["edge-field"],
        lowerbordercolor=p["edge-field"],
        padding=em // 4,
    )
    style.map(
        "TCheckbutton",
        background=[("active", p["control-ghost-hover"])],
        indicatorbackground=[("selected", p["fill-brand"])],
        upperbordercolor=[("selected", p["fill-brand"])],
        lowerbordercolor=[("selected", p["fill-brand"])],
    )
    style.configure(
        "Horizontal.TProgressbar",
        background=p["fill-brand"],
        bordercolor=p["control-neutral"],
        lightcolor=p["fill-brand"],
        darkcolor=p["fill-brand"],
        thickness=em // 2,
    )

    try:
        images, icons = _image_styles(root, style, p, em, buttons, frames)
    except tk.TclError as e:
        log.debug("Tk cannot draw SVG, keeping square shapes and no icons: %s", e)
        images, icons = [], {}
    return [bold, small, *images], icons


def _image_styles(root, style, p, em, buttons, frames) -> tuple[list, dict[str, tk.PhotoImage]]:
    images = []

    def image(svg: str) -> tk.PhotoImage:
        picture = tk.PhotoImage(master=root, data=svg, format="svg")
        images.append(picture)
        return picture

    def rounded(fill: str, edge: str, radius: int, ring: str = "") -> tk.PhotoImage:
        size = 2 * (RING + radius) + 8
        shape = (
            f'<rect x="{RING + 0.5}" y="{RING + 0.5}" width="{size - 2 * RING - 1}" height="{size - 2 * RING - 1}" '
            f'rx="{radius}" fill="{fill}" stroke="{edge}"/>'
        )

        if ring:
            shape += (
                f'<rect x="1" y="1" width="{size - 2}" height="{size - 2}" rx="{radius + 2}" fill="none" '
                f'stroke="{ring}" stroke-width="2"/>'
            )
        return image(f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}">{shape}</svg>')

    def icon(name: str, color: str) -> tk.PhotoImage:
        size = round(em * 1.14)
        svg = (ICON_DIR / f"{name}.svg").read_text("utf-8")
        return image(svg.replace('"24"', f'"{size}"').replace("currentColor", color))

    def box(fill: str, edge: str, check: str = "") -> tk.PhotoImage:
        mark = (
            f'<path d="M20 6 9 17l-5-5" fill="none" stroke="{check}" stroke-width="3" stroke-linecap="round" '
            'stroke-linejoin="round"/>'
            if check
            else ""
        )
        return image(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{em}" height="{em}" viewBox="0 0 24 24">'
            f'<rect x="1" y="1" width="22" height="22" rx="5" fill="{fill}" stroke="{edge}" stroke-width="2"/>'
            f"{mark}</svg>"
        )

    canvas, ring = p["surface-canvas"], p["focus-ring"]
    radius = round(em * 0.375)
    content = [("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]

    for name in ("TButton", "Primary.TButton"):
        (rest, hover, pressed, disabled), _, _, edge = buttons[name]
        element = f"{name.split('.')[0]}.border"
        style.element_create(
            element,
            "image",
            rounded(rest, edge or rest, radius),
            ("disabled", rounded(disabled, p["edge-raised"] if edge else disabled, radius)),
            ("pressed", "focus", rounded(pressed, edge or pressed, radius, ring)),
            ("pressed", rounded(pressed, edge or pressed, radius)),
            ("active", "focus", rounded(hover, edge or hover, radius, ring)),
            ("active", rounded(hover, edge or hover, radius)),
            ("focus", rounded(rest, edge or rest, radius, ring)),
            border=RING + radius + 1,
            padding=RING + 1,
            sticky="nsew",
        )
        style.layout(name, [(element, {"sticky": "nswe", "children": content})])
        style.configure(name, background=canvas)
        style.map(name, background=[], lightcolor=[], darkcolor=[])

    radius = round(em * 0.5)

    for kind, fill, edge in frames:
        style.element_create(
            f"{kind}.border",
            "image",
            rounded(fill, edge, radius),
            border=RING + radius + 1,
            sticky="nsew",
        )
        style.layout(f"{kind}.TFrame", [(f"{kind}.border", {"sticky": "nswe"})])
        style.configure(f"{kind}.TFrame", background=canvas)

    bar = int(style.lookup("Horizontal.TProgressbar", "thickness"))

    def pill(fill: str) -> tk.PhotoImage:
        return image(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{3 * bar}" height="{bar}">'
            f'<rect width="{3 * bar}" height="{bar}" rx="{bar / 2}" fill="{fill}"/></svg>'
        )

    style.element_create(
        "Bar.trough", "image", pill(p["control-neutral-pressed"]), border=bar // 2, padding=0, sticky="ew"
    )
    style.element_create("Bar.pbar", "image", pill(p["fill-brand"]), border=bar // 2, sticky="nsw")
    pbar = ("Bar.pbar", {"side": "left", "sticky": "ns"})
    style.layout("Horizontal.TProgressbar", [("Bar.trough", {"sticky": "nswe", "children": [pbar]})])
    style.configure("Horizontal.TProgressbar", background=p["surface-recessed"])

    style.element_create(
        "Box.indicator",
        "image",
        box(p["field-fill"], p["edge-field"]),
        ("selected", box(p["fill-brand"], p["fill-brand"], p["text-on-brand"])),
        width=round(em * 1.5),
        sticky="w",
    )
    label = ("Checkbutton.label", {"sticky": "nswe"})
    focus = ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [label]})
    indicator = ("Box.indicator", {"side": "left", "sticky": ""})
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [indicator, focus]})])
    icons = {state: icon(name, p[ink]) for state, (_, ink, name) in RESULTS.items()}
    icons["shut"] = icon("chevron-right", p["text-secondary"])
    icons["open"] = icon("chevron-down", p["text-secondary"])
    return images, icons
