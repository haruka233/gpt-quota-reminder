from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def quota_color(remaining: float | None, reset_elapsed: bool = False) -> str:
    if remaining is None:
        return "#64748b"  # slate
    if reset_elapsed:
        return "#34d399"  # emerald
    if remaining >= 70:
        return "#34d399"  # emerald
    if remaining >= 30:
        return "#fbbf24"  # amber
    if remaining > 10:
        return "#fb923c"  # orange
    return "#f87171"  # red


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\msyhbd.ttc",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_badge_image(
    remaining: float | None,
    size: int = 128,
    reset_elapsed: bool = False,
    muted: bool = False,
) -> Image.Image:
    """Render a crisp circular quota gauge badge."""
    scale = 2
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.05)
    draw.ellipse((pad, pad, s - pad, s - pad), fill=(24, 27, 34, 255))

    ring_width = max(8, int(s * 0.11))
    ring_pad = pad + ring_width // 2 + 2
    bbox = (ring_pad, ring_pad, s - ring_pad, s - ring_pad)

    pct = 100.0 if (reset_elapsed and remaining is not None) else (remaining or 0.0)
    is_exhausted = (not muted) and (remaining is not None) and (not reset_elapsed) and (pct <= 0.5)
    track_color = (127, 29, 29, 255) if is_exhausted else (55, 65, 81, 255)
    # Background track
    draw.arc(bbox, start=0, end=360, fill=track_color, width=ring_width)

    color = "#64748b" if muted else quota_color(remaining, reset_elapsed=reset_elapsed)
    if remaining is not None and pct > 0:
        sweep = max(8.0, min(360.0, 360.0 * (pct / 100.0)))
        draw.arc(bbox, start=-90, end=-90 + sweep, fill=color, width=ring_width)

    if remaining is None:
        text = "?"
        font_size = int(s * 0.44)
    elif reset_elapsed:
        text = "R"
        font_size = int(s * 0.40)
    elif int(round(pct)) >= 100:
        text = "100"
        font_size = int(s * 0.28)
    else:
        text = str(int(round(pct)))
        font_size = int(s * 0.40 if len(text) <= 2 else s * 0.30)

    font = _load_font(font_size)
    tb = draw.textbbox((0, 0), text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = (s - tw) / 2 - tb[0]
    ty = (s - th) / 2 - tb[1]
    text_color = "#9ca3af" if muted else ("#f87171" if is_exhausted else "#f3f4f6")
    draw.text((tx, ty), text, fill=text_color, font=font)

    if muted:
        r = int(s * 0.14)
        cx, cy = s - pad - r, s - pad - r
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill="#f59e0b", outline=(24, 27, 34, 255), width=4)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def save_icon_ico(
    out_path: Path,
    remaining: float | None,
    reset_elapsed: bool = False,
    muted: bool = False,
) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base = render_badge_image(remaining, size=128, reset_elapsed=reset_elapsed, muted=muted)
    base.save(out_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    return out_path


def ensure_app_icon(assets_dir: Path) -> Path:
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    ico = assets_dir / "app.ico"
    png = assets_dir / "app.png"
    img = render_badge_image(78, size=128, reset_elapsed=False, muted=False)
    img.save(png, format="PNG")
    img.save(ico, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128)])
    return ico
