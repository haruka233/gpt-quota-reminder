from __future__ import annotations

from functools import lru_cache
from collections import OrderedDict, deque
import time
import material
import os
from runtime_paths import app_directory
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import ImageChops, Image, ImageDraw, ImageFilter, ImageFont


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0

WM_DESTROY = 0x0002
WM_SETCURSOR = 0x0020
WM_MOUSEMOVE = 0x0200
WM_MOUSELEAVE = 0x02A3
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
TME_LEAVE = 0x00000002
IDC_ARROW = 32512
IDC_HAND = 32649

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02

WNDPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("hwndTrack", wintypes.HWND),
        ("dwHoverTime", wintypes.DWORD),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = wintypes.LPARAM
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int
_user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND,
    wintypes.HDC,
    ctypes.POINTER(POINT),
    ctypes.POINTER(SIZE),
    wintypes.HDC,
    ctypes.POINTER(POINT),
    wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION),
    wintypes.DWORD,
]
_user32.UpdateLayeredWindow.restype = wintypes.BOOL
_user32.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
_user32.TrackMouseEvent.restype = wintypes.BOOL
_user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
_user32.GetCursorPos.restype = wintypes.BOOL
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = ctypes.c_short
_user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
_user32.LoadCursorW.restype = wintypes.HANDLE
_user32.SetCursor.argtypes = [wintypes.HANDLE]
_user32.SetCursor.restype = wintypes.HANDLE
_user32.SetCapture.argtypes = [wintypes.HWND]
_user32.SetCapture.restype = wintypes.HWND
_user32.ReleaseCapture.restype = wintypes.BOOL

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFO),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL

_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_registered_classes: set[str] = set()
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_shadow_base_cache: OrderedDict[tuple[object, ...], Image.Image] = OrderedDict()
_SHADOW_CACHE_MAX = 8

FONT_MAP = {
    "ui": [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"],
    "ui_bold": [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\segoeuib.ttf"],
    "num": [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\msyh.ttc"],
    "num_bold": [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\msyhbd.ttc"],
}


def load_font(kind: str, size_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    sz = max(8, int(round(size_px)))
    key = (kind, sz)
    cached = _font_cache.get(key)
    if cached is not None:
        return cached
    for path in FONT_MAP.get(kind, FONT_MAP["ui"]):
        if Path(path).exists():
            try:
                font = ImageFont.truetype(path, size=sz)
                _font_cache[key] = font
                return font
            except OSError:
                continue
    return ImageFont.load_default()


def rgba_to_premultiplied_bgra(img: Image.Image) -> bytes:
    """Convert RGBA Pillow image to top-down premultiplied BGRA bytes for UpdateLayeredWindow."""
    rgba = img.convert("RGBA")
    # Convert to Pillow's premultiplied RGBa mode, then pack channels in B, G, R, a order.
    r, g, b, a = rgba.convert("RGBa").split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


@lru_cache(maxsize=6)
def liquid_surface(size: tuple[int, int], pad: int, radius: int, scale: int,
                   light: bool, strong: bool) -> Image.Image:
    """Cached edge lighting and reflected colour, without sampling the desktop."""
    w, h = size
    box = (pad, pad, w - pad - 1, h - pad - 1)
    mask = Image.new("L", size)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius, fill=255)
    rim = Image.new("L", size)
    ImageDraw.Draw(rim).rounded_rectangle(box, radius, outline=255, width=scale)
    out = Image.new("RGBA", size)
    # Oversized highlights appear only as soft, clipped arcs at opposite edges.
    for x, y, color in ((0.17, -0.42, (255, 255, 255)), (0.86, 1.47, (112, 198, 255))):
        field = Image.new("L", (160, 80))
        cx, cy = int(x * 160), int(y * 80)
        ImageDraw.Draw(field).ellipse((cx - 84, cy - 59, cx + 84, cy + 59), fill=255)
        field = field.filter(ImageFilter.GaussianBlur(16)).resize(size, Image.Resampling.BILINEAR)
        strength = ((0.29 if light else 0.065) if strong else (0.065 if light else 0.03))
        wash = ImageChops.multiply(mask, field.point(lambda a: round(a * strength)))
        edge = ImageChops.multiply(rim, field.point(lambda a: round(a * (0.95 if strong else 0.57))))
        layer = Image.new("RGBA", size, color)
        layer.putalpha(ImageChops.lighter(wash, edge))
        out.alpha_composite(layer)
    inset = pad + scale
    if min(size) > 2 * inset + 2:
        ImageDraw.Draw(out).rounded_rectangle((inset, inset, w-inset-1, h-inset-1),
            max(1, radius-scale), outline=(26, 61, 100, 28) if light else (230, 245, 255, 19),
            width=max(1, scale // 2))
    return out


def draw_shadow_rounded_rect(
    width: int,
    height: int,
    pad: int,
    radius: int,
    fill: tuple[int, int, int, int],
    border: tuple[int, int, int, int],
    shadow_alpha: int = 58,
    shadow_blur: int = 8,
    scale: int = 2,
    min_glass_alpha: int | None = None,
) -> Image.Image:
    """Return a cached 2x-supersampled frosted glass card canvas with soft rounded ambient shadow."""
    cur_mode = material.mode if material.enabled() else "classic"
    is_dark = fill[0] < 120
    if cur_mode == "liquid":
        if is_dark:
            floor = 198 if min_glass_alpha is None else int(min_glass_alpha)
            fill = (*fill[:3], max(floor, fill[3] - 84))
        else:
            floor = 100 if min_glass_alpha is None else int(min_glass_alpha)
            fill = (*fill[:3], max(floor, fill[3] - 110))
    elif cur_mode == "frost":
        if is_dark:
            floor = 206 if min_glass_alpha is None else int(min_glass_alpha)
            fill = (*fill[:3], max(floor, fill[3] - 54))
        else:
            floor = max(132, int(min_glass_alpha or 0))
            fill = (*fill[:3], max(floor, fill[3] - 84))
    key = (width, height, pad, radius, fill, border, shadow_alpha, shadow_blur, scale, cur_mode)
    cached = _shadow_base_cache.get(key)
    if cached is not None:
        _shadow_base_cache.move_to_end(key)
        return cached.copy()

    sw, sh = width * scale, height * scale
    sp = pad * scale
    sr = radius * scale
    base = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    if shadow_alpha > 0 and shadow_blur > 0:
        shadow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        offset_y = max(1, int(2 * scale))
        sd.rounded_rectangle(
            (sp, sp + offset_y, sw - sp - 1, sh - sp - 1 + offset_y),
            radius=sr,
            fill=(15, 23, 42, shadow_alpha),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=shadow_blur * scale))
        if cur_mode != "classic":
            # Punch out the card interior so the ambient shadow never muddies translucent glass
            hole = Image.new("L", (sw, sh), 0)
            ImageDraw.Draw(hole).rounded_rectangle((sp, sp, sw - sp - 1, sh - sp - 1), radius=sr, fill=255)
            shadow.putalpha(ImageChops.subtract(shadow.getchannel("A"), hole))
        base = Image.alpha_composite(base, shadow)

    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.rounded_rectangle(
        (sp, sp, sw - sp - 1, sh - sp - 1),
        radius=sr,
        fill=fill,
        outline=border,
        width=max(1, scale),
    )
    result = Image.alpha_composite(base, layer)
    result.alpha_composite(liquid_surface(result.size, sp, sr, scale, fill[0] > 150, True))
    _shadow_base_cache[key] = result
    while len(_shadow_base_cache) > _SHADOW_CACHE_MAX:
        _shadow_base_cache.popitem(last=False)
    return result.copy()


def shadow_cache_size() -> int:
    return len(_shadow_base_cache)


def draw_text_shadowed(
    draw: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    shadow: tuple[int, int, int, int] | None = None,
    anchor: str = "lm",
    scale: int = 2,
) -> None:
    if shadow is not None and shadow[3] > 0:
        off = max(1, scale // 2)
        draw.text((pos[0], pos[1] + off), text, font=font, fill=shadow, anchor=anchor)
        draw.text((pos[0] + off, pos[1]), text, font=font, fill=shadow, anchor=anchor)
    draw.text(pos, text, font=font, fill=fill, anchor=anchor)


def quota_bar_gradient(
    remaining: float | None,
    reset_elapsed: bool,
    will_exhaust: bool,
    light: bool,
    muted: bool,
    alpha: int = 255,
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Return a theme-aware 3-stop horizontal gradient (start, mid, end) for any quota state."""
    a = max(0, min(255, int(round(alpha))))
    if muted:
        if light:
            return (148, 163, 184, a), (100, 116, 139, a), (71, 85, 105, a)
        return (107, 114, 128, a), (156, 163, 175, a), (203, 213, 225, a)
    if remaining is None:
        return (100, 116, 139, a), (148, 163, 184, a), (100, 116, 139, a)
    if (not reset_elapsed) and will_exhaust and remaining >= 30:
        if light:
            return (5, 150, 105, a), (234, 179, 8, a), (249, 115, 22, a)
        return (16, 185, 129, a), (250, 204, 21, a), (251, 146, 60, a)
    if reset_elapsed or remaining >= 70:
        if light:
            return (13, 148, 136, a), (16, 185, 129, a), (74, 222, 128, a)
        return (20, 184, 166, a), (52, 211, 153, a), (134, 239, 172, a)
    if remaining >= 30:
        if light:
            return (180, 83, 9, a), (245, 158, 11, a), (252, 211, 77, a)
        return (217, 119, 6, a), (251, 191, 36, a), (254, 240, 138, a)
    if remaining > 10:
        if light:
            return (194, 65, 12, a), (234, 88, 12, a), (251, 146, 60, a)
        return (234, 88, 12, a), (251, 146, 60, a), (253, 186, 116, a)
    if light:
        return (185, 28, 28, a), (220, 38, 38, a), (249, 115, 22, a)
    return (239, 68, 68, a), (248, 113, 113, a), (251, 146, 60, a)


def composite_gradient_pill(
    canvas: Image.Image,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    pct: float | None,
    track: tuple[int, int, int, int],
    color_start: tuple[int, int, int, int],
    color_end: tuple[int, int, int, int],
    color_mid: tuple[int, int, int, int] | None = None,
    gloss: bool = True,
) -> None:
    """Alpha-composite a rounded track and smooth 2- or 3-stop gradient pill with soft sheen."""
    h = max(2, y2 - y1)
    rad = h // 2
    ov = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    od.rounded_rectangle((x1, y1, x2, y2), radius=rad, fill=track)
    if pct is not None and pct > 0:
        total = max(1, x2 - x1)
        fw = max(h, int(round(total * max(0.0, min(100.0, float(pct))) / 100.0)))
        fx2 = min(x2, x1 + fw)
        bar_w = max(1, fx2 - x1)
        if color_start == color_end and (color_mid is None or color_mid == color_start):
            od.rounded_rectangle((x1, y1, fx2, y2), radius=rad, fill=color_start)
        elif bar_w <= 2:
            od.rounded_rectangle((x1, y1, fx2, y2), radius=rad, fill=color_start)
        else:
            grad_strip = Image.new("RGBA", (bar_w, 1), (0, 0, 0, 0))
            px = grad_strip.load()
            mid_c = color_mid
            for i in range(bar_w):
                t = i / (bar_w - 1)
                if mid_c is None:
                    c0, c1, u = color_start, color_end, t
                elif t <= 0.5:
                    c0, c1, u = color_start, mid_c, t * 2.0
                else:
                    c0, c1, u = mid_c, color_end, (t - 0.5) * 2.0
                r = int(round(c0[0] + (c1[0] - c0[0]) * u))
                g = int(round(c0[1] + (c1[1] - c0[1]) * u))
                b = int(round(c0[2] + (c1[2] - c0[2]) * u))
                a = int(round(c0[3] + (c1[3] - c0[3]) * u))
                px[i, 0] = (r, g, b, a)
            grad = grad_strip.resize((bar_w, h), Image.Resampling.NEAREST)
            mask = Image.new("L", (bar_w, h), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, bar_w - 1, h - 1), radius=rad, fill=255)
            bar_img = Image.new("RGBA", (bar_w, h), (0, 0, 0, 0))
            bar_img.paste(grad, (0, 0), mask)
            if gloss and h >= 5 and bar_w >= h + 2:
                sheen_h = max(2, int(round(h * 0.36)))
                sheen_alpha = min(60, int(round(max(color_start[3], color_end[3]) * 0.24)))
                if sheen_alpha > 0:
                    sheen = Image.new("RGBA", (bar_w, h), (0, 0, 0, 0))
                    sd = ImageDraw.Draw(sheen)
                    pad_x = max(1, h // 4)
                    sd.rounded_rectangle(
                        (pad_x, 1, max(pad_x, bar_w - pad_x - 1), min(h - 2, sheen_h)),
                        radius=max(1, sheen_h // 2),
                        fill=(255, 255, 255, sheen_alpha),
                    )
                    # Clip specular highlight inside the rounded pill mask.
                    clipped_sheen = Image.new("RGBA", (bar_w, h), (0, 0, 0, 0))
                    clipped_sheen.paste(sheen, (0, 0), mask)
                    bar_img = Image.alpha_composite(bar_img, clipped_sheen)
            bar_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
            bar_layer.paste(bar_img, (x1, y1), bar_img)
            ov = Image.alpha_composite(ov, bar_layer)
    canvas.alpha_composite(ov)


def draw_fluent_icon(
    d: ImageDraw.ImageDraw,
    kind: str,
    cx: int,
    cy: int,
    radius: float,
    color: tuple[int, int, int, int],
    stroke: int = 2,
    active: bool = False,
) -> None:
    """Draw crisp geometric Fluent-style icons sharing uniform optical weight."""
    r = float(radius)
    lw = max(1, int(round(stroke)))
    if kind == "hide":
        d.line((cx - r, cy, cx + r, cy), fill=color, width=lw)
    elif kind == "close":
        cr = r * 0.82
        d.line((cx - cr, cy - cr, cx + cr, cy + cr), fill=color, width=lw)
        d.line((cx - cr, cy + cr, cx + cr, cy - cr), fill=color, width=lw)
    elif kind == "refresh":
        d.arc((cx - r, cy - r, cx + r, cy + r), start=42, end=318, fill=color, width=lw)
        ax = cx + r * 0.72
        ay = cy - r * 0.68
        ah = r * 0.52
        d.polygon([(ax + ah * 0.45, ay + ah * 0.55), (ax - ah * 0.95, ay + ah * 0.12), (ax + ah * 0.25, ay - ah * 0.9)], fill=color)
    elif kind == "compact":
        # Rounded frame with inner mini-pill representing compact toggle
        d.rounded_rectangle((cx - r, cy - r * 0.82, cx + r, cy + r * 0.82), radius=max(2, int(r * 0.34)), outline=color, width=lw)
        bar_h = max(lw, int(round(r * 0.38)))
        d.rounded_rectangle(
            (cx - r * 0.56, cy + r * 0.1, cx + r * 0.56, cy + r * 0.1 + bar_h),
            radius=max(1, bar_h // 2),
            fill=color,
        )
    elif kind == "expand":
        d.rounded_rectangle((cx - r, cy - r * 0.82, cx + r, cy + r * 0.82), radius=max(2, int(r * 0.34)), outline=color, width=lw)
        d.line((cx - r * 0.45, cy - r * 0.18, cx + r * 0.45, cy - r * 0.18), fill=color, width=lw)
        d.line((cx - r * 0.45, cy + r * 0.26, cx + r * 0.2, cy + r * 0.26), fill=color, width=lw)
    elif kind == "pin":
        # Vertical minimalist pushpin (filled head when active/pinned)
        head_y1 = cy - r * 0.95
        head_y2 = cy - r * 0.15
        d.rounded_rectangle(
            (cx - r * 0.58, head_y1, cx + r * 0.58, head_y2),
            radius=max(1, int(r * 0.22)),
            fill=color if active else None,
            outline=color,
            width=lw,
        )
        d.line((cx - r * 0.8, cy + r * 0.18, cx + r * 0.8, cy + r * 0.18), fill=color, width=lw)
        d.line((cx, cy + r * 0.18, cx, cy + r * 0.98), fill=color, width=lw)
    elif kind == "trend_down":
        # Tiny diagonal down-right depletion arrow (↘)
        d.line((cx - r * 0.72, cy - r * 0.62, cx + r * 0.68, cy + r * 0.68), fill=color, width=lw)
        d.line((cx + r * 0.68, cy + r * 0.68, cx - r * 0.05, cy + r * 0.68), fill=color, width=lw)
        d.line((cx + r * 0.68, cy + r * 0.68, cx + r * 0.68, cy - r * 0.05), fill=color, width=lw)


def draw_tiny_caret(
    d: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
) -> None:
    """Crisp downward indicator triangle without relying on Unicode glyphs."""
    d.polygon([(cx - r, cy - r * 0.45), (cx + r, cy - r * 0.45), (cx, cy + r * 0.65)], fill=color)


_BRAND_ICON_DIR = app_directory(__file__) / "assets" / "icons"
_BUNDLED_ICONS = Path(__file__).resolve().parent / "brand_assets"


def _brand_paths(fname):
    yield _BRAND_ICON_DIR / fname
    if fname == "antigravity.png":
        for key in ("LOCALAPPDATA", "ProgramFiles"):
            base = os.environ.get(key)
            if base and Path(base).is_absolute():
                folder = Path(base) / "Programs" if key == "LOCALAPPDATA" else Path(base)
                yield folder / "Antigravity/resources/app.asar.unpacked/icon.ico"
    yield _BUNDLED_ICONS / fname


def _read_brand(fname):
    for path in _brand_paths(fname):
        try:
            with Image.open(path, formats=("PNG", "ICO")) as src:
                if max(src.size) > 2048 or min(src.size) < 8:
                    continue
                im = src.convert("RGBA")
                bbox = im.getbbox()
                if bbox:
                    return im.crop(bbox)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            continue
    return None


_brand_raw_cache: dict[tuple[str, bool], Image.Image | None] = {}
_brand_scaled_cache: OrderedDict[tuple[str, bool, int, int], Image.Image] = OrderedDict()
_BRAND_CACHE_MAX = 32


def _load_brand_raw(brand: str, light: bool) -> Image.Image | None:
    key = (brand, bool(light))
    if key in _brand_raw_cache:
        return _brand_raw_cache[key]
    if brand == "openai":
        fname = "openai_light.png" if light else "openai_dark.png"
    elif brand == "claude":
        fname = "claude_color.png"
    elif brand == "gemini":
        fname = "gemini_color.png"
    elif brand == "antigravity":
        fname = "antigravity.png"
    else:
        _brand_raw_cache[key] = None
        return None
    im = _read_brand(fname)
    if im is None:
        label, color = {"openai": ("O", "#137666"), "gemini": ("G", "#325cdd"),
                        "claude": ("C", "#b34c28"), "antigravity": ("A", "#693dbe")}[brand]
        im = Image.new("RGBA", (96,96))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0,0,95,95),radius=29,fill=color)
        d.text((48,46),label,fill="white",font=load_font("ui_bold",64),anchor="mm")
    _brand_raw_cache[key] = im
    return im


def draw_brand_logo(
    canvas: Image.Image,
    brand: str,
    cx: float,
    cy: float,
    size_px: float,
    light: bool = True,
    alpha: float = 1.0,
) -> bool:
    """Composite cached icon centered at (cx, cy) with single-pass LANCZOS scaling."""
    sz = max(8, int(round(size_px)))
    a_byte = max(0, min(255, int(round(alpha * 255))))
    if a_byte == 0:
        return False
    ckey = (brand, bool(light), sz, a_byte)
    scaled = _brand_scaled_cache.get(ckey)
    if scaled is not None:
        _brand_scaled_cache.move_to_end(ckey)
    else:
        raw = _load_brand_raw(brand, light)
        if raw is None:
            return False
        rw, rh = raw.size
        sc = sz / float(max(1, rw, rh))
        nw, nh = max(1, int(round(rw * sc))), max(1, int(round(rh * sc)))
        scaled = raw.resize((nw, nh), Image.Resampling.LANCZOS)
        if a_byte < 255:
            r, g, b, a_ch = scaled.split()
            a_ch = a_ch.point(lambda p: (p * a_byte) // 255)
            scaled = Image.merge("RGBA", (r, g, b, a_ch))
        _brand_scaled_cache[ckey] = scaled
        while len(_brand_scaled_cache) > _BRAND_CACHE_MAX:
            _brand_scaled_cache.popitem(last=False)
    sw, sh = scaled.size
    canvas.alpha_composite(scaled, (int(round(cx - sw / 2.0)), int(round(cy - sh / 2.0))))
    return True


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def is_mouse_button_down() -> bool:
    return bool((_user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (_user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000))


@dataclass
class HitRect:
    name: str
    x1: int
    y1: int
    x2: int
    y2: int

    def contains(self, x: int, y: int) -> bool:
        return self.x1 <= x <= self.x2 and self.y1 <= y <= self.y2


class LayeredGlassWindow:
    """Pure Win32 WS_EX_LAYERED window hosted on the main GUI thread (zero extra threads)."""

    def __init__(
        self,
        class_name: str,
        title: str,
        topmost: bool = True,
        no_activate: bool = True,
        on_left_press: Callable[[int, int, int, int], None] | None = None,
        on_left_move: Callable[[int, int, int, int], None] | None = None,
        on_left_release: Callable[[int, int, int, int], None] | None = None,
        on_double_click: Callable[[int, int], None] | None = None,
        on_right_click: Callable[[int, int], None] | None = None,
        on_hover: Callable[[int | None, int | None], None] | None = None,
        cursor_hit_test: Callable[[int, int], bool] | None = None,
    ) -> None:
        self._class_name = class_name
        self._title = title
        self._topmost = bool(topmost)
        self._no_activate = bool(no_activate)
        self._on_left_press = on_left_press
        self._on_left_move = on_left_move
        self._on_left_release = on_left_release
        self._on_double_click = on_double_click
        self._on_right_click = on_right_click
        self._on_hover = on_hover
        self._cursor_hit_test = cursor_hit_test
        self._events: deque[tuple[Any, ...]] = deque(maxlen=256)

        self._x = 0
        self._y = 0
        self._w = 1
        self._h = 1
        self._visible = False
        self._tracking_leave = False
        self._dragging = False
        self._cursor_hand = False
        self._hcursor_arrow = _user32.LoadCursorW(None, ctypes.c_wchar_p(IDC_ARROW))
        self._hcursor_hand = _user32.LoadCursorW(None, ctypes.c_wchar_p(IDC_HAND))
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        self.hwnd: int = 0
        self._create_window()
        self._blur_hwnd = 0
        self._blur_failed = False
        self._material_key = self._base = self._rim = self._spot = None
        self._composed = None
        self._slide = None
        self._last_spot = None
        self._accent = self.animating = False
        self._open_anim = False
        self._open_dur = 0.22
        self._open_lift = 10
        self._hiding = False
        self._hide_start = 0.0
        self._hide_dur = 0.11
        self._hide_from_alpha = 255
        self._cur_alpha = 255
        self._follow_target_x: int | None = None
        self._follow_cur_x: float | None = None
        self._follow_active = False
        self._show_rim = True
        self._pad, self._radius = 0, 10
        self._strip = class_name == "GPTQuotaTaskbarGlassWnd"
        self._is_card = class_name == "GPTQuotaGlassCardWnd"
        self._is_tooltip = (not self._strip) and (not self._is_card)
        material.windows.add(self)

    def _create_window(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        if self._class_name not in _registered_classes:
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.style = 0x0008  # CS_DBLCLKS
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.hCursor = _user32.LoadCursorW(None, ctypes.c_wchar_p(32512))  # IDC_ARROW
            wc.lpszClassName = self._class_name
            _user32.RegisterClassExW(ctypes.byref(wc))
            _registered_classes.add(self._class_name)

        ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW
        if self._topmost:
            ex_style |= WS_EX_TOPMOST
        if self._no_activate:
            ex_style |= WS_EX_NOACTIVATE

        hwnd = _user32.CreateWindowExW(
            ex_style,
            self._class_name,
            self._title,
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            hinst,
            None,
        )
        self.hwnd = int(hwnd) if hwnd else 0

    def render(self, image: Image.Image, x: int, y: int, pad=0, radius=10, show_rim: bool = True) -> None:
        key = (image.size, pad, radius, material.mode)
        self._show_rim = bool(show_rim)
        if key != self._material_key:
            self._pad, self._radius = pad, radius
            self._slide = self._rim = None
            self.animating = False
            self._material_key = key
            self._accent = bool(self.hwnd and material.mode != "classic" and material.enabled())
            self._release_blur()
        self._base = image
        self._x, self._y = x, y
        self._paint()
        if self._visible:
            self._sync_blur()

    def _system_anim_enabled(self) -> bool:
        flag = ctypes.c_int()
        return bool(_user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0) and flag.value)

    def _compose_frame(self, fade: float = 0.0) -> Image.Image:
        frame = self._base
        if self._accent and material.mode in ("frost", "liquid"):
            frame = self._base.copy()
            if material.mode == "liquid":
                if self._rim is not None and fade > 0:
                    rim = self._rim.copy()
                    rim.putalpha(rim.getchannel("A").point(lambda a: round(a * fade)))
                    frame.alpha_composite(rim)
                if self._show_rim:
                    is_light_base = True
                    try:
                        cx, cy = frame.size[0] // 2, frame.size[1] // 2
                        px = self._base.getpixel((cx, cy))
                        if len(px) >= 4 and px[3] > 20:
                            is_light_base = (0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]) > 140
                    except Exception:
                        pass
                    frame.alpha_composite(material.liquid_sheen(frame.size, self._pad, self._radius, light=is_light_base))
                    frame.alpha_composite(material.bevel(frame.size, self._pad, self._radius))
                if self._slide and fade > 0:
                    a, b = self._slide
                    x1, x2 = (round(t + (s - t) * fade**3) for s, t in ((a.x1, b.x1), (a.x2, b.x2)))
                    glow = Image.new("RGBA", (x2 - x1 + 1, b.y2 - b.y1 + 1))
                    ImageDraw.Draw(glow).rounded_rectangle(
                        (0, 1, x2 - x1, b.y2 - b.y1 - 1),
                        6,
                        fill=(147, 204, 255, round(75 * fade)),
                        outline=(255, 255, 255, round(202 * fade)),
                    )
                    frame.alpha_composite(glow, (x1, b.y1))
                if self._spot and self._show_rim:
                    material.gleam(frame, self._pad, self._radius, self._spot)
            elif self._show_rim:
                frame.alpha_composite(material.frosted_rim(frame.size, self._pad, self._radius))
        self._composed = frame
        return frame

    def _paint(self, fade=0.0, lift=0, alpha_byte=255):
        frame = self._compose_frame(fade=fade)
        target_y = self._y
        self._cur_alpha = int(max(0, min(255, alpha_byte)))
        self._upload(frame, self._x, target_y + lift, alpha_byte=self._cur_alpha)
        self._y = target_y

    def _update_anim_flag(self) -> None:
        self.animating = bool(self._open_anim or self._hiding or self._slide is not None or self._follow_active)

    def set_follow_target_x(self, target_x: int, immediate: bool = False) -> None:
        tx = int(target_x)
        if immediate or not self._visible or not self._system_anim_enabled():
            self._follow_target_x = tx
            self._follow_cur_x = float(tx)
            self._follow_active = False
            self._x = tx
            if self.hwnd and self._visible:
                _user32.SetWindowPos(self.hwnd, 0, tx, self._y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | 0x0004)
                self._sync_blur()
            self._update_anim_flag()
            return
        if self._follow_cur_x is None:
            self._follow_cur_x = float(self._x)
        self._follow_target_x = tx
        self._follow_active = abs(tx - self._follow_cur_x) >= 0.6
        self._update_anim_flag()

    def slide(self, a, b):
        if self._visible and self._accent and material.mode == "liquid" and a and b and a != b and self._system_anim_enabled():
            self._slide = (a, b)
            self._rim = None
            self._open_anim = False
            self._start = time.monotonic()
            self._update_anim_flag()

    def animate(self, now):
        if self._hiding:
            t = min(1.0, max(0.0, (now - self._hide_start) / self._hide_dur))
            ease = 1.0 - (1.0 - t) ** 2
            alpha = round(self._hide_from_alpha * (1.0 - ease))
            lift = round(5 * ease)
            if self._composed is not None:
                self._cur_alpha = alpha
                target_y = self._y
                self._upload(self._composed, self._x, target_y + lift, alpha_byte=alpha)
                self._y = target_y
            if t >= 1.0:
                self._hiding = False
                self._visible = False
                self._follow_active = False
                self._open_anim = False
                self._slide = self._rim = self._spot = self._last_spot = None
                if self.hwnd:
                    _user32.ShowWindow(self.hwnd, SW_HIDE)
            self._update_anim_flag()
            return

        # Smooth horizontal follow easing (pure SetWindowPos once fade-in completes)
        moved_x = False
        if self._follow_active and self._follow_target_x is not None and self._follow_cur_x is not None:
            diff = self._follow_target_x - self._follow_cur_x
            if abs(diff) < 0.6:
                self._follow_cur_x = float(self._follow_target_x)
                self._follow_active = False
            else:
                self._follow_cur_x += diff * 0.28
            nx = int(round(self._follow_cur_x))
            if nx != self._x:
                self._x = nx
                moved_x = True

        if self._slide is not None:
            t = min(1.0, max(0.0, (now - self._start) / 0.36))
            self._paint(1.0 - t, 0, 255)
            if t >= 1.0:
                self._slide = None
        elif self._open_anim:
            t = min(1.0, max(0.0, (now - self._start) / self._open_dur))
            ease = 1.0 - (1.0 - t) ** 3
            alpha = round(255 * ease)
            lift = round(self._open_lift * (1.0 - ease))
            if self._rim is not None:
                self._paint(1.0 - t * t, lift, alpha)
            elif self._composed is not None:
                self._cur_alpha = alpha
                target_y = self._y
                self._upload(self._composed, self._x, target_y + lift, alpha_byte=alpha)
                self._y = target_y
            else:
                self._paint(1.0 - t * t, lift, alpha)
            if t >= 1.0:
                self._open_anim = False
                self._rim = None
                self._cur_alpha = 255
                self._sync_blur()
        elif moved_x and self.hwnd:
            _user32.SetWindowPos(self.hwnd, 0, self._x, self._y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | 0x0004)
            self._sync_blur()

        self._update_anim_flag()

    def _release_blur(self):
        if getattr(self, "_blur_hwnd", 0):
            _user32.DestroyWindow(self._blur_hwnd)
        self._blur_hwnd = 0
        self._blur_failed = False

    def _sync_blur(self):
        if not self.hwnd or not self._visible or self._hiding or not self._accent:
            self._release_blur()
            return
        if self._open_anim or self._base is None:
            return
        inset, w, h = material.blur_bounds(self._base.size, self._pad, self._radius)
        if min(w,h) < 4 or self._blur_failed:
            return
        x, y = self._x + inset, self._y + inset
        if not self._blur_hwnd:
            # Click-through, non-activating tool window directly below the UI.
            styles = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | 0x20
            self._blur_hwnd = _user32.CreateWindowExW(
                styles, "Static", "", WS_POPUP, x,y,w,h,None,None,None,None)
            if not self._blur_hwnd:
                self._blur_failed = True
                return
            ok = self._upload(Image.new("RGBA",(w,h),(0,0,0,1)), x, y, surface=self._blur_hwnd)
            if not ok or not material.native(self._blur_hwnd,(w,h),0,0,True):
                self._release_blur()
                self._blur_failed = True
                return
        if not _user32.SetWindowPos(self._blur_hwnd, self.hwnd, x,y,w,h,
                                     SWP_NOACTIVATE | SWP_SHOWWINDOW):
            self._release_blur()

    def _upload(self, image: Image.Image, x: int, y: int, alpha_byte: int = 255, *, surface=None):
        if not self.hwnd:
            return
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        w, h = rgba.size
        if surface is None:
            self._x, self._y, self._w, self._h = int(x), int(y), int(w), int(h)
        raw = rgba_to_premultiplied_bgra(rgba)

        screen_dc = _user32.GetDC(None)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits_ptr = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        old_obj = None
        try:
            if hbmp and bits_ptr.value:
                ctypes.memmove(bits_ptr.value, raw, len(raw))
                old_obj = _gdi32.SelectObject(mem_dc, hbmp)
                pt_dst = POINT(int(x), int(y))
                sz = SIZE(w, h)
                pt_src = POINT(0, 0)
                blend = BLENDFUNCTION(AC_SRC_OVER, 0, int(max(0, min(255, alpha_byte))), AC_SRC_ALPHA)
                return _user32.UpdateLayeredWindow(
                    surface or self.hwnd,
                    screen_dc,
                    ctypes.byref(pt_dst),
                    ctypes.byref(sz),
                    mem_dc,
                    ctypes.byref(pt_src),
                    0,
                    ctypes.byref(blend),
                    ULW_ALPHA,
                )
        finally:
            if old_obj:
                _gdi32.SelectObject(mem_dc, old_obj)
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            _gdi32.DeleteDC(mem_dc)
            _user32.ReleaseDC(None, screen_dc)

    def move(self, x: int, y: int) -> None:
        if self.animating:
            self._open_anim = self._hiding = self._follow_active = False
            self._slide = self._rim = None
            self._update_anim_flag()
            self._paint()
        self._x, self._y = int(x), int(y)
        self._follow_cur_x = float(self._x)
        self._follow_target_x = self._x
        if self.hwnd:
            _user32.SetWindowPos(self.hwnd, 0, self._x, self._y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE | 0x0004)  # SWP_NOZORDER
            self._sync_blur()

    def set_visible(self, visible: bool, topmost: bool | None = None, fade_out: bool = False) -> None:
        if not visible:
            self._release_blur()
            self._open_anim = self._follow_active = False
            self._slide = self._rim = None
            if fade_out and self._visible and self._composed is not None and self._system_anim_enabled():
                self._hiding = True
                self._hide_start = time.monotonic()
                self._hide_from_alpha = self._cur_alpha if self._cur_alpha > 0 else 255
                self._update_anim_flag()
                return
            self._hiding = False
            self._spot = self._last_spot = None
            self._update_anim_flag()
        else:
            was_hiding = self._hiding
            self._hiding = False
            if (not self._visible or was_hiding) and self._base is not None:
                # Never freeze the desktop behind a visible card. Use a brief
                # refraction only on first opening, never recapture a fading window.
                self._rim = None
                if not self._strip and self._system_anim_enabled():
                    if (self._accent and material.mode == "liquid" and not self._visible
                            and (self._is_card or self._base.height - 2*self._pad >= 72)):
                        self._rim = material.opening_rim(self._x, self._y, self._base.size, self._pad, self._radius)
                    self._open_dur = 0.18 if self._is_tooltip else 0.22
                    self._open_lift = 8 if self._is_tooltip else 10
                    self._start = time.monotonic()
                    self._open_anim = True
                    self._paint(1.0 if self._rim is not None else 0.0, self._open_lift, 16)
                else:
                    self._open_anim = False
                    self._paint(1.0, 0, 255)
                self._follow_cur_x = float(self._x)
                self._follow_target_x = self._x
                self._update_anim_flag()
        self._visible = bool(visible)
        if not self.hwnd:
            return
        if topmost is not None:
            self._topmost = bool(topmost)
        if self._visible:
            z = HWND_TOPMOST if self._topmost else HWND_NOTOPMOST
            _user32.SetWindowPos(self.hwnd, z, self._x, self._y, self._w, self._h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
            _user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self._sync_blur()
        else:
            _user32.ShowWindow(self.hwnd, SW_HIDE)

    def set_topmost(self, topmost: bool) -> None:
        self._topmost = bool(topmost)
        if self.hwnd and self._visible:
            z = HWND_TOPMOST if self._topmost else HWND_NOTOPMOST
            _user32.SetWindowPos(self.hwnd, z, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self._sync_blur()

    def keep_on_top(self) -> None:
        if self.hwnd and self._visible and self._topmost:
            _user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self._sync_blur()

    @property
    def visible(self) -> bool:
        return self._visible

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self._x, self._y, self._w, self._h

    def destroy(self) -> None:
        self._release_blur()
        if self.hwnd:
            try:
                _user32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = 0
            # Class callbacks are bound to this instance. Avoid a dangling callback on recreation.
            if _user32.UnregisterClassW(ctypes.c_wchar_p(self._class_name),ctypes.c_void_p(_kernel32.GetModuleHandleW(None))):
                _registered_classes.discard(self._class_name)
            material.windows.discard(self)

    def _local_xy(self, lparam: int) -> tuple[int, int]:
        lx = ctypes.c_short(lparam & 0xFFFF).value
        ly = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        return int(lx), int(ly)

    def set_cursor_hand(self, use_hand: bool) -> None:
        self._cursor_hand = bool(use_hand)
        cur = self._hcursor_hand if self._cursor_hand else self._hcursor_arrow
        if cur:
            _user32.SetCursor(cur)

    def _enqueue_event(self, ev: tuple[Any, ...]) -> None:
        # Coalesce consecutive high-frequency move/hover events while preserving strict order.
        if ev[0] in ("move", "hover") and self._events and self._events[-1][0] == ev[0]:
            self._events[-1] = ev
        else:
            self._events.append(ev)

    def drain_events(self) -> int:
        """Process queued Win32 input events strictly inside the Tk mainloop context."""
        handled = 0
        while self._events:
            ev = self._events.popleft()
            kind = ev[0]
            handled += 1
            if kind == "hover" and self._on_hover:
                self._on_hover(ev[1], ev[2])
                if getattr(self, "_accent", False) and material.mode == "liquid" and self._visible:
                    self._spot = None if ev[1] is None else (ev[1]//4*4,ev[2]//4*4)
            elif kind == "press" and self._on_left_press:
                self._on_left_press(ev[1], ev[2], ev[3], ev[4])
            elif kind == "move" and self._on_left_move:
                self._on_left_move(ev[1], ev[2], ev[3], ev[4])
            elif kind == "release" and self._on_left_release:
                self._on_left_release(ev[1], ev[2], ev[3], ev[4])
            elif kind == "dblclick" and self._on_double_click:
                self._on_double_click(ev[1], ev[2])
            elif kind == "rclick" and self._on_right_click:
                self._on_right_click(ev[1], ev[2])
        if getattr(self, "_accent", False) and self._spot != self._last_spot and self._visible:
            self._last_spot = self._spot
            if not self.animating:
                self._paint()
        return handled

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        # Never call Tkinter/Pillow/IO directly from a ctypes WNDPROC callback:
        # doing so while Tk mainloop has released the GIL triggers PyEval_RestoreThread fatals.
        try:
            if msg == WM_SETCURSOR:
                cur = self._hcursor_hand if self._cursor_hand else self._hcursor_arrow
                if cur:
                    _user32.SetCursor(cur)
                    return 1
            if msg == WM_MOUSEMOVE:
                lx, ly = self._local_xy(lparam)
                if not self._tracking_leave:
                    tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                    _user32.TrackMouseEvent(ctypes.byref(tme))
                    self._tracking_leave = True
                if self._dragging and self._on_left_move:
                    sx, sy = get_cursor_pos()
                    self._enqueue_event(("move", lx, ly, sx, sy))
                else:
                    if self._cursor_hit_test is not None:
                        self.set_cursor_hand(bool(self._cursor_hit_test(lx, ly)))
                    if self._on_hover:
                        self._enqueue_event(("hover", lx, ly))
                return 0
            if msg == WM_MOUSELEAVE:
                self._tracking_leave = False
                if not self._dragging:
                    if self._cursor_hit_test is not None:
                        self.set_cursor_hand(False)
                    if self._on_hover:
                        self._enqueue_event(("hover", None, None))
                return 0
            if msg == WM_LBUTTONDOWN:
                lx, ly = self._local_xy(lparam)
                sx, sy = get_cursor_pos()
                self._dragging = True
                _user32.SetCapture(hwnd)
                if self._on_left_press:
                    self._enqueue_event(("press", lx, ly, sx, sy))
                return 0
            if msg == WM_LBUTTONUP:
                lx, ly = self._local_xy(lparam)
                sx, sy = get_cursor_pos()
                was_drag = self._dragging
                self._dragging = False
                _user32.ReleaseCapture()
                if was_drag and self._on_left_release:
                    self._enqueue_event(("release", lx, ly, sx, sy))
                return 0
            if msg == WM_LBUTTONDBLCLK:
                lx, ly = self._local_xy(lparam)
                if self._on_double_click:
                    self._enqueue_event(("dblclick", lx, ly))
                return 0
            if msg == WM_RBUTTONUP:
                sx, sy = get_cursor_pos()
                if self._on_right_click:
                    self._enqueue_event(("rclick", sx, sy))
                return 0
            if msg == WM_DESTROY:
                return 0
        except Exception:
            return 0
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))


class GlassTooltip:
    """Tiny translucent frosted hover tooltip for layered UI elements."""

    def __init__(self, class_name: str = "GPTQuotaTooltipWnd") -> None:
        self._glass = LayeredGlassWindow(
            class_name=class_name,
            title="GPTQuotaTooltip",
            topmost=True,
            no_activate=True,
        )
        self._last_sig: tuple[object, ...] | None = None
        self._tip_w: int = 0
        self._clamp_bounds: tuple[int, int] | None = None

    def _compute_target_x(
        self,
        anchor_x: int,
        anchor_w: int,
        w: int,
        pad: int,
        center_on_anchor: bool,
        cursor_sx: int | None,
    ) -> int:
        if cursor_sx is not None and not center_on_anchor:
            x = int(cursor_sx) - w // 2
        elif center_on_anchor:
            x = anchor_x + (anchor_w - w) // 2
        else:
            x = anchor_x + anchor_w - w + pad
        if self._clamp_bounds is not None:
            min_x, max_x = self._clamp_bounds
            x = max(min_x, min(max_x, x))
        return x

    def follow_cursor(self, cursor_sx: int | None) -> None:
        if cursor_sx is None or not self._glass.visible or self._tip_w <= 0:
            return
        tx = int(cursor_sx) - self._tip_w // 2
        if self._clamp_bounds is not None:
            min_x, max_x = self._clamp_bounds
            tx = max(min_x, min(max_x, tx))
        self._glass.set_follow_target_x(tx, immediate=False)

    def _position_and_show(
        self,
        out: Image.Image,
        w: int,
        h: int,
        pad: int,
        anchor_x: int,
        anchor_y: int,
        anchor_w: int,
        scale: float,
        anchor_h: int = 38,
        center_on_anchor: bool = False,
        cursor_sx: int | None = None,
    ) -> None:
        self._tip_w = w
        self._clamp_bounds = None
        y = anchor_y - h + pad - int(round(6 * scale))
        try:
            from monitors import find_monitor_for_rect, list_monitors

            mons = list_monitors()
            mon = find_monitor_for_rect(anchor_x, anchor_y, anchor_w, anchor_h, mons)
            if mon is not None:
                if y < mon.top + 4:
                    y = anchor_y + anchor_h - pad + int(round(6 * scale))
                self._clamp_bounds = (mon.left + 4, max(mon.left + 4, mon.right - w - 4))
                y = max(mon.top + 4, min(mon.bottom - h - 4, y))
        except Exception:
            pass
        x = self._compute_target_x(anchor_x, anchor_w, w, pad, center_on_anchor, cursor_sx)
        was_visible = self._glass.visible
        if was_visible and not self._glass._hiding:
            self._glass.render(out, self._glass._x, y, pad, round((8 if pad == round(6 * scale) else 10) * scale))
            self._glass.set_follow_target_x(x, immediate=False)
        else:
            self._glass.render(out, x, y, pad, round((8 if pad == round(6 * scale) else 10) * scale))
        self._glass.set_visible(True, topmost=True)

    def show_card(
        self,
        title: str,
        badge: str,
        hint: str,
        rows: list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]],
        anchor_x: int,
        anchor_y: int,
        anchor_w: int,
        light: bool = True,
        scale: float = 1.0,
        cursor_sx: int | None = None,
    ) -> None:
        """Render a compact multi-line Fluent frosted tooltip card."""
        sig = ("card", title, badge, hint, tuple(rows), anchor_x, anchor_y, anchor_w, light, round(scale, 2), material.mode)
        if sig == self._last_sig and self._glass.visible and not self._glass._hiding:
            self.follow_cursor(cursor_sx)
            return
        self._last_sig = sig

        ss = 2
        pad = int(round(8 * scale))
        pad_x = int(round(12 * scale))
        pad_y = int(round(10 * scale))
        f_title = load_font("ui_bold", int(round(11.2 * scale * ss)))
        f_badge = load_font("ui_bold", int(round(8.5 * scale * ss)))
        f_hint = load_font("ui", int(round(9.8 * scale * ss)))
        f_lbl = load_font("ui", int(round(10.4 * scale * ss)))
        f_pct = load_font("ui_bold", int(round(10.6 * scale * ss)))

        tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        head_w = td.textbbox((0, 0), title, font=f_title)[2]
        badge_w = 0
        if badge:
            bb = td.textbbox((0, 0), badge, font=f_badge)
            badge_w = (bb[2] - bb[0]) + int(round(10 * scale * ss)) + int(round(6 * scale * ss))
        hint_w = td.textbbox((0, 0), hint, font=f_hint)[2] if hint else 0
        min_head = head_w + badge_w + int(round(20 * scale * ss)) + hint_w

        dot_slot = int(round(12 * scale * ss))
        lbl_col_w = int(round(22 * scale * ss))
        pct_col_w = int(round(52 * scale * ss))
        max_row_w = 0
        for _dot_c, lbl, pct_s, detail_s, _dc in rows:
            dw = td.textbbox((0, 0), detail_s, font=f_lbl)[2] if detail_s else 0
            rw = dot_slot + lbl_col_w + pct_col_w + int(round(8 * scale * ss)) + dw
            if rw > max_row_w:
                max_row_w = rw

        inner_w = max(int(round(240 * scale)), int(round(max(min_head, max_row_w) / ss)))
        row_h = int(round(20 * scale))
        head_h = int(round(20 * scale))
        div_gap = int(round(9 * scale)) if rows else 0
        inner_h = head_h + (div_gap + len(rows) * row_h if rows else 0)
        w = inner_w + pad_x * 2 + pad * 2
        h = inner_h + pad_y * 2 + pad * 2

        is_liq = (material.mode == "liquid" and material.enabled())
        fill = (248, 250, 255, 216 if is_liq else 232) if light else (18, 22, 32, 236)
        border = (255, 255, 255, 245 if is_liq else 242) if light else (255, 255, 255, 126 if is_liq else 54)
        fg = (10, 15, 28, 255) if (light and is_liq) else ((15, 23, 42, 255) if light else (248, 250, 252, 255))
        muted_fg = (30, 41, 59, 255) if (light and is_liq) else ((71, 85, 105, 235) if light else ((226, 232, 240, 255) if is_liq else (148, 163, 184, 230)))
        badge_bg = (59, 130, 246, 48 if is_liq else 30) if light else (96, 165, 250, 56 if is_liq else 48)
        badge_fg = (30, 64, 175, 255) if (light and is_liq) else ((29, 78, 216, 255) if light else ((186, 230, 253, 255) if is_liq else (147, 197, 253, 255)))
        div_c = (15, 23, 42, 26 if is_liq else 22) if light else (255, 255, 255, 38 if is_liq else 30)

        img = draw_shadow_rounded_rect(
            w,
            h,
            pad=pad,
            radius=int(round(10 * scale)),
            fill=fill,
            border=border,
            shadow_alpha=46 if light else 96,
            shadow_blur=5,
            scale=ss,
            min_glass_alpha=(116 if light else 188) if is_liq else (154 if light else 186) if material.mode == "frost" else 216,
        )
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)

        left = (pad + pad_x) * ss
        right = (w - pad - pad_x) * ss
        hcy = (pad + pad_y + head_h // 2) * ss
        tb = od.textbbox((left, hcy), title, font=f_title, anchor="lm")
        if badge:
            bx1 = tb[2] + int(round(6 * scale * ss))
            bb = od.textbbox((0, 0), badge, font=f_badge)
            bw = (bb[2] - bb[0]) + int(round(10 * scale * ss))
            bh = int(round(13.5 * scale * ss))
            od.rounded_rectangle((bx1, hcy - bh // 2, bx1 + bw, hcy + bh // 2), radius=int(round(4 * scale * ss)), fill=badge_bg)
        if rows:
            dy = (pad + pad_y + head_h + div_gap // 2) * ss
            od.line((left, dy, right, dy), fill=div_c, width=max(1, ss // 2))

        img = Image.alpha_composite(img, ov)
        d = ImageDraw.Draw(img)
        tip_tshadow = ((255, 255, 255, 205) if light else (0, 0, 0, 205)) if is_liq else None

        def _tt(pos: tuple[float, float], s: str, font: object, color: tuple[int, int, int, int], anchor: str = "lm") -> None:
            if tip_tshadow is not None:
                draw_text_shadowed(d, pos, s, font, color, tip_tshadow, anchor=anchor, scale=ss)  # type: ignore[arg-type]
            else:
                d.text(pos, s, font=font, fill=color, anchor=anchor)  # type: ignore[arg-type]

        _tt((left, hcy), title, f_title, fg, "lm")
        if badge:
            bx1 = tb[2] + int(round(6 * scale * ss))
            bb = d.textbbox((0, 0), badge, font=f_badge)
            bw = (bb[2] - bb[0]) + int(round(10 * scale * ss))
            _tt((bx1 + bw // 2, hcy), badge, f_badge, badge_fg, "mm")
        if hint:
            _tt((right, hcy), hint, f_hint, muted_fg, "rm")

        dr = int(round(3.1 * scale * ss))
        for idx, (dot_c, lbl, pct_s, detail_s, detail_c) in enumerate(rows):
            rcy = (pad + pad_y + head_h + div_gap + idx * row_h + row_h // 2) * ss
            dcx = left + dr
            d.ellipse((dcx - dr, rcy - dr, dcx + dr, rcy + dr), fill=dot_c)
            xl = left + dot_slot
            xp = xl + lbl_col_w
            xd = xp + pct_col_w + int(round(8 * scale * ss))
            _tt((xl, rcy), lbl, f_lbl, muted_fg, "lm")
            _tt((xp, rcy), pct_s, f_pct, fg, "lm")
            if detail_s:
                _tt((xd, rcy), detail_s, f_lbl, detail_c or muted_fg, "lm")

        out = img.resize((w, h), Image.Resampling.LANCZOS)
        self._position_and_show(out, w, h, pad, anchor_x, anchor_y, anchor_w, scale, cursor_sx=cursor_sx)

    def show_multi_card(
        self,
        sections: list[
            tuple[
                str,
                str,
                list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]],
            ]
        ],
        hint: str,
        anchor_x: int,
        anchor_y: int,
        anchor_w: int,
        light: bool = True,
        scale: float = 1.0,
        cursor_sx: int | None = None,
        model_hint: str = "",
    ) -> None:
        """Render a compact multi-section Fluent frosted tooltip card (e.g. GPT + Antigravity)."""
        if not sections:
            self.hide()
            return
        sig_sections = tuple((st, sb, tuple(sr)) for st, sb, sr in sections)
        sig = ("multi_card", sig_sections, hint, model_hint, anchor_x, anchor_y, anchor_w, light, round(scale, 2), material.mode)
        if sig == self._last_sig and self._glass.visible and not self._glass._hiding:
            self.follow_cursor(cursor_sx)
            return
        self._last_sig = sig

        ss = 2
        pad = int(round(8 * scale))
        pad_x = int(round(12 * scale))
        pad_y = int(round(10 * scale))
        f_title = load_font("ui_bold", int(round(11.0 * scale * ss)))
        f_badge = load_font("ui_bold", int(round(8.3 * scale * ss)))
        f_hint = load_font("ui", int(round(9.5 * scale * ss)))
        f_lbl = load_font("ui", int(round(10.2 * scale * ss)))
        f_pct = load_font("ui_bold", int(round(10.4 * scale * ss)))

        tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        dot_slot = int(round(12 * scale * ss))
        lbl_col_w = int(round(26 * scale * ss))
        icon_slot_ss = int(round(17 * scale * ss))
        max_head_w = 0
        for idx, (s_title, s_badge, s_rows) in enumerate(sections):
            low_t = s_title.lower()
            has_icon = ("chatgpt" in low_t) or ("codex" in low_t) or ("antigravity" in low_t)
            tw = td.textbbox((0, 0), s_title, font=f_title)[2] + (icon_slot_ss if has_icon else 0)
            bw = 0
            if s_badge:
                bb = td.textbbox((0, 0), s_badge, font=f_badge)
                bw = (bb[2] - bb[0]) + int(round(10 * scale * ss)) + int(round(6 * scale * ss))
            header_hint = hint if idx == 0 else model_hint if idx == 1 else ""
            hw = tw + bw + (int(round(22 * scale * ss)) + td.textbbox((0, 0), header_hint, font=f_hint)[2] if header_hint else 0)
            if hw > max_head_w:
                max_head_w = hw
            for _dot_c, lbl, _pct_s, _detail_s, _dc in s_rows:
                lw = td.textbbox((0, 0), lbl, font=f_lbl)[2] + int(round(8 * scale * ss))
                if lw > lbl_col_w:
                    lbl_col_w = lw

        pct_col_w = int(round(52 * scale * ss))
        max_row_w = 0
        for _st, _sb, s_rows in sections:
            for _dot_c, _lbl, pct_s, _detail_s, _dc in s_rows:
                pw = td.textbbox((0, 0), pct_s, font=f_pct)[2] + int(round(8 * scale * ss))
                if pw > pct_col_w:
                    pct_col_w = pw
        for _st, _sb, s_rows in sections:
            for _dot_c, _lbl, _pct_s, detail_s, _dc in s_rows:
                dw = td.textbbox((0, 0), detail_s, font=f_lbl)[2] if detail_s else 0
                rw = dot_slot + lbl_col_w + pct_col_w + int(round(14 * scale * ss)) + dw
                if rw > max_row_w:
                    max_row_w = rw

        is_liq = (material.mode == "liquid" and material.enabled())
        inner_w = max(int(round(268 * scale)), int(round(max(max_head_w, max_row_w) / ss)))
        row_h = int(round(19 * scale))
        head_h = int(round(19 * scale))
        div_gap = int(round(8 * scale))
        sec_gap = int(round((10 if is_liq else 7) * scale))
        sec_pad_y = int(round(4 * scale)) if is_liq else 0
        inner_h = 0
        for idx, (_st, _sb, s_rows) in enumerate(sections):
            if idx > 0:
                inner_h += sec_gap + (0 if is_liq else int(round(7 * scale)))
            inner_h += head_h + (div_gap + len(s_rows) * row_h if s_rows else 0) + sec_pad_y * 2

        w = inner_w + pad_x * 2 + pad * 2
        h = inner_h + pad_y * 2 + pad * 2

        fill = (248, 250, 255, 216 if is_liq else 234) if light else (18, 22, 32, 236)
        border = (255, 255, 255, 245 if is_liq else 242) if light else (255, 255, 255, 126 if is_liq else 54)
        fg = (10, 15, 28, 255) if (light and is_liq) else ((15, 23, 42, 255) if light else (248, 250, 252, 255))
        muted_fg = (30, 41, 59, 255) if (light and is_liq) else ((71, 85, 105, 235) if light else ((226, 232, 240, 255) if is_liq else (148, 163, 184, 230)))
        badge_bg = (59, 130, 246, 48 if is_liq else 30) if light else (96, 165, 250, 56 if is_liq else 48)
        badge_fg = (30, 64, 175, 255) if (light and is_liq) else ((29, 78, 216, 255) if light else ((186, 230, 253, 255) if is_liq else (147, 197, 253, 255)))
        div_c = (15, 23, 42, 26 if is_liq else 22) if light else (255, 255, 255, 38 if is_liq else 30)
        sec_div_c = (15, 23, 42, 32) if light else (255, 255, 255, 44)

        img = draw_shadow_rounded_rect(
            w,
            h,
            pad=pad,
            radius=int(round(12 * scale)) if is_liq else int(round(10 * scale)),
            fill=fill,
            border=border,
            shadow_alpha=46 if light else 96,
            shadow_blur=5,
            scale=ss,
            min_glass_alpha=(116 if light else 188) if is_liq else (154 if light else 186) if material.mode == "frost" else 216,
        )
        ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)

        left = (pad + pad_x) * ss
        right = (w - pad - pad_x) * ss
        cy_px = pad + pad_y
        tile_in_pad = int(round(6 * scale))

        sec_layouts: list[tuple[int, int, str, str, list[tuple[tuple[int, int, int, int], str, str, str, tuple[int, int, int, int] | None]]]] = []
        tip_logos: list[tuple[str, float, float, float]] = []
        for idx, (s_title, s_badge, s_rows) in enumerate(sections):
            if idx > 0:
                if not is_liq:
                    sdy = (cy_px + sec_gap // 2) * ss
                    od.line((left, sdy, right, sdy), fill=sec_div_c, width=max(1, ss // 2))
                    cy_px += sec_gap + int(round(7 * scale))
                else:
                    cy_px += sec_gap
            sec_h = head_h + (div_gap + len(s_rows) * row_h if s_rows else 0) + sec_pad_y * 2
            if is_liq:
                tx1 = (pad + pad_x - tile_in_pad) * ss
                tx2 = (w - pad - pad_x + tile_in_pad) * ss
                ty1 = cy_px * ss
                ty2 = (cy_px + sec_h) * ss
                tr = int(round(8 * scale * ss))
                od.rounded_rectangle(
                    (tx1, ty1, tx2, ty2),
                    radius=tr,
                    fill=(255, 255, 255, 104 if light else 28),
                    outline=(255, 255, 255, 220 if light else 82),
                    width=max(1, ss // 2),
                )
                ov.alpha_composite(
                    material.glass_tile_bevel(tx2 - tx1, ty2 - ty1, tr, light=light, hovered=False),
                    (tx1, ty1),
                )
            cy_body = cy_px + sec_pad_y
            hcy = (cy_body + head_h // 2) * ss
            low_t = s_title.lower()
            tx = left + (icon_slot_ss if (("chatgpt" in low_t) or ("codex" in low_t) or ("antigravity" in low_t)) else 0)
            tb = od.textbbox((tx, hcy), s_title, font=f_title, anchor="lm")
            if ("chatgpt" in low_t) or ("codex" in low_t):
                tip_logos.append(("openai", pad + pad_x + 6.0 * scale, cy_body + head_h / 2.0, 12.5 * scale))
            elif "antigravity" in low_t:
                tip_logos.append(("antigravity", pad + pad_x + 6.0 * scale, cy_body + head_h / 2.0, 12.5 * scale))
            if s_badge:
                bx1 = tb[2] + int(round(6 * scale * ss))
                bb = od.textbbox((0, 0), s_badge, font=f_badge)
                bw = (bb[2] - bb[0]) + int(round(10 * scale * ss))
                bh = int(round(13.2 * scale * ss))
                od.rounded_rectangle((bx1, hcy - bh // 2, bx1 + bw, hcy + bh // 2), radius=int(round(4 * scale * ss)), fill=badge_bg)
            if s_rows:
                dy = (cy_body + head_h + div_gap // 2) * ss
                od.line((left, dy, right, dy), fill=div_c, width=max(1, ss // 2))
            sec_layouts.append((cy_body, hcy, s_title, s_badge, s_rows))
            cy_px += sec_h

        img = Image.alpha_composite(img, ov)
        d = ImageDraw.Draw(img)
        tip_tshadow = ((255, 255, 255, 205) if light else (0, 0, 0, 205)) if is_liq else None

        def _mt(pos: tuple[float, float], s: str, font: object, color: tuple[int, int, int, int], anchor: str = "lm") -> None:
            if tip_tshadow is not None:
                draw_text_shadowed(d, pos, s, font, color, tip_tshadow, anchor=anchor, scale=ss)  # type: ignore[arg-type]
            else:
                d.text(pos, s, font=font, fill=color, anchor=anchor)  # type: ignore[arg-type]

        dr = int(round(3.1 * scale * ss))
        for idx, (base_cy, hcy, s_title, s_badge, s_rows) in enumerate(sec_layouts):
            low_t = s_title.lower()
            tx = left + (icon_slot_ss if (("chatgpt" in low_t) or ("codex" in low_t) or ("antigravity" in low_t)) else 0)
            tb = d.textbbox((tx, hcy), s_title, font=f_title, anchor="lm")
            _mt((tx, hcy), s_title, f_title, fg, "lm")
            if s_badge:
                bx1 = tb[2] + int(round(6 * scale * ss))
                bb = d.textbbox((0, 0), s_badge, font=f_badge)
                bw = (bb[2] - bb[0]) + int(round(10 * scale * ss))
                _mt((bx1 + bw // 2, hcy), s_badge, f_badge, badge_fg, "mm")
            header_hint = hint if idx == 0 else model_hint if idx == 1 else ""
            if header_hint:
                _mt((right, hcy), header_hint, f_hint, muted_fg, "rm")
            for r_idx, (dot_c, lbl, pct_s, detail_s, detail_c) in enumerate(s_rows):
                rcy = (base_cy + head_h + div_gap + r_idx * row_h + row_h // 2) * ss
                dcx = left + dr
                d.ellipse((dcx - dr, rcy - dr, dcx + dr, rcy + dr), fill=dot_c)
                xl = left + dot_slot
                xp = xl + lbl_col_w
                xd = xp + pct_col_w + int(round(8 * scale * ss))
                _mt((xl, rcy), lbl, f_lbl, muted_fg, "lm")
                _mt((xp, rcy), pct_s, f_pct, fg, "lm")
                if detail_s:
                    _mt((xd, rcy), detail_s, f_lbl, detail_c or muted_fg, "lm")

        out = img.resize((w, h), Image.Resampling.LANCZOS)
        for brand, lx, ly, lsz in tip_logos:
            draw_brand_logo(out, brand, lx, ly, lsz, light=light, alpha=1.0)
        self._position_and_show(out, w, h, pad, anchor_x, anchor_y, anchor_w, scale, cursor_sx=cursor_sx)

    def show(
        self,
        text: str,
        anchor_x: int,
        anchor_y: int,
        anchor_w: int,
        light: bool = True,
        scale: float = 1.0,
        anchor_h: int = 38,
        center_on_anchor: bool = False,
    ) -> None:
        if not text:
            self.hide()
            return
        sig = (text, anchor_x, anchor_y, anchor_w, anchor_h, center_on_anchor, light, round(scale, 2), material.mode)
        if sig == self._last_sig and self._glass.visible and not self._glass._hiding:
            return
        self._last_sig = sig

        ss = 2
        pad = int(round(6 * scale))
        font = load_font("ui", int(round(10.5 * scale * ss)))
        tmp = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
        td = ImageDraw.Draw(tmp)
        bb = td.textbbox((0, 0), text, font=font)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        w = max(72, int(round(tw / ss)) + int(round(24 * scale)) + pad * 2)
        h = max(28, int(round(th / ss)) + int(round(13 * scale)) + pad * 2)

        is_liq = (material.mode == "liquid" and material.enabled())
        fill = (248, 250, 255, 224 if is_liq else 234) if light else (18, 22, 32, 236)
        border = (255, 255, 255, 245 if is_liq else 242) if light else (255, 255, 255, 132 if is_liq else 56)
        fg = (15, 23, 42, 255) if light else (248, 250, 252, 255)
        img = draw_shadow_rounded_rect(
            w,
            h,
            pad=pad,
            radius=int(round(8 * scale)),
            fill=fill,
            border=border,
            shadow_alpha=44 if light else 92,
            shadow_blur=4,
            scale=ss,
            min_glass_alpha=(146 if light else 188) if is_liq else (154 if light else 186) if material.mode == "frost" else 216,
        )
        d = ImageDraw.Draw(img)
        tshadow = (255, 255, 255, 180) if light else (0, 0, 0, 185)
        draw_text_shadowed(d, ((w * ss) // 2, (h * ss) // 2), text, font, fg, tshadow, anchor="mm", scale=ss)
        out = img.resize((w, h), Image.Resampling.LANCZOS)
        self._position_and_show(
            out,
            w,
            h,
            pad,
            anchor_x,
            anchor_y,
            anchor_w,
            scale,
            anchor_h=anchor_h,
            center_on_anchor=center_on_anchor,
        )

    def hide(self, fade_out: bool = False) -> None:
        self._last_sig = None
        if self._glass.visible:
            self._glass.set_visible(False, fade_out=fade_out)

    def destroy(self) -> None:
        self._glass.destroy()
