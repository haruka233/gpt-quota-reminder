"""Windows glass effects for the layered quota windows. GUI thread only."""
import ctypes as c
import logging
import time
import threading
import winreg
from functools import lru_cache
import random
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

user, gdi = c.windll.user32, c.windll.gdi32
P, I = c.c_void_p, c.c_int
mode = "liquid"
modes = {"liquid": "液态玻璃", "frost": "磨砂玻璃", "classic": "经典透明"}
log = logging.getLogger("gpt_quota_reminder")

def set_mode(value):
    global mode
    mode = value if value in modes else "classic"

def enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "EnableTransparency")[0])
    except OSError:
        return True

class Attribute(c.Structure):
    _fields_ = [("id",I),("ptr",P),("size",c.c_size_t)]

def native(hwnd, size, pad, radius, on):
    """Use the desktop compositor for live blur. Always retain per-pixel transparency."""
    if not hwnd:
        return False
    active = bool(on and enabled())
    def policy(state):
        values = (I*4)(state, 0, 0, 0)
        arg = Attribute(19, c.cast(values, P), c.sizeof(values))
        return bool(user.SetWindowCompositionAttribute(P(hwnd), c.byref(arg)))

    # Clip the blur to the rounded body, including on multi-monitor desktops.
    user.SetWindowRgn(P(hwnd), None, False)
    try:
        if not active:
            policy(0)
            return False
        gdi.CreateRoundRectRgn.restype = P
        w, h = size
        d = max(2, round(2 * radius))
        region = gdi.CreateRoundRectRgn(pad, pad, w-pad+1, h-pad+1, d, d)
        if region:
            if user.SetWindowRgn(P(hwnd), P(region), False):
                # Windows owns the region after a successful SetWindowRgn.
                if policy(3):  # ACCENT_ENABLE_BLURBEHIND
                    return True
            else:
                gdi.DeleteObject(P(region))
        policy(0)
    except (AttributeError, OSError):
        pass
    user.SetWindowRgn(P(hwnd), None, False)
    return active

@lru_cache(maxsize=16)
def rounded_mask(size, pad, radius):
    """4x-supersampled anti-aliased rounded rectangle mask matching draw_shadow_rounded_rect."""
    w, h = size
    s = 4
    sw, sh = w * s, h * s
    sp = max(0, int(pad) * s)
    sr = max(1, int(radius) * s)
    mask = Image.new("L", (sw, sh), 0)
    if sw - sp - 1 > sp and sh - sp - 1 > sp:
        ImageDraw.Draw(mask).rounded_rectangle((sp, sp, sw - sp - 1, sh - sp - 1), sr, fill=255)
    return mask.resize(size, Image.Resampling.LANCZOS)

@lru_cache(maxsize=4)
def _frost_grain(tile=128):
    rng = random.Random(2026)
    data = bytes(rng.randint(108, 148) for _ in range(tile * tile))
    return Image.frombytes("L", (tile, tile), data)

def _tiled_grain(size):
    w, h = size
    tile = _frost_grain()
    tw, th = tile.size
    out = Image.new("L", size)
    for y in range(0, h, th):
        for x in range(0, w, tw):
            out.paste(tile, (x, y))
    return out

def sample(x,y,w,h):
    """Only the covered rectangle, never the whole screen. No file output."""
    from glass_ui import BITMAPINFO, BITMAPINFOHEADER, _user32, _gdi32
    dc = _user32.GetDC(None)
    mem = _gdi32.CreateCompatibleDC(dc)
    bmp = old = None
    try:
        info = BITMAPINFO()
        info.bmiHeader.biSize = c.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth,info.bmiHeader.biHeight = w,-h
        info.bmiHeader.biPlanes,info.bmiHeader.biBitCount = 1,32
        bits = P()
        bmp = _gdi32.CreateDIBSection(dc,c.byref(info),0,c.byref(bits),None,0)
        if not bmp or not bits.value:
            raise OSError("No DIB")
        old = _gdi32.SelectObject(mem,bmp)
        if not gdi.BitBlt(P(mem),0,0,w,h,P(dc),x,y,0x40CC0020):
            raise OSError("No background")
        gdi.GdiFlush()
        return Image.frombytes("RGB",(w,h),c.string_at(bits,w*h*4),"raw","BGRX")
    finally:
        if old:
            _gdi32.SelectObject(mem,old)
        if bmp:
            _gdi32.DeleteObject(bmp)
        _gdi32.DeleteDC(mem)
        _user32.ReleaseDC(None,dc)

def sample_backdrop(x, y, size, pad, radius, blur_radius=11.0, add_grain=False, liquid_lens=False):
    """Sample only the covered rect, blur smoothly, optionally boost crystal vibrancy or frost grain, and clip."""
    w, h = size
    if w <= 0 or h <= 0 or w * h > 1600000:
        return None
    try:
        bg = sample(x, y, w, h)
    except Exception:
        return None
    # Downsample 2x for faster, smoother Gaussian blur without banding
    half_w, half_h = max(1, w // 2), max(1, h // 2)
    blurred = bg.resize((half_w, half_h), Image.Resampling.BILINEAR)
    blurred = blurred.filter(ImageFilter.GaussianBlur(max(1.0, blur_radius / 2.0)))
    blurred = blurred.resize((w, h), Image.Resampling.BICUBIC)
    if liquid_lens:
        blurred = ImageEnhance.Color(blurred).enhance(1.36)
        blurred = ImageEnhance.Contrast(blurred).enhance(1.05)
    blurred = blurred.convert("RGBA")
    if add_grain:
        grain = _tiled_grain((w, h)).convert("RGB")
        blurred_rgb = Image.blend(blurred.convert("RGB"), grain, 0.055)
        blurred = blurred_rgb.convert("RGBA")
    blurred.putalpha(rounded_mask((w, h), pad, radius))
    return blurred

import weakref

windows = weakref.WeakSet()
_device = None
_last_use = 0
_disabled = False

_starting = False

def warmup():
    global _starting
    if _starting or _device is not None or _disabled or mode != "liquid":
        return
    def init():
        global _device, _starting, _last_use, _disabled
        try:
            from lens_gpu import Lens
            dev = Lens()
            _last_use = time.monotonic()
            _device = dev
        except Exception as exc:
            log.warning("Glass warmup unavailable: %s",type(exc).__name__)
            _disabled = True
        finally:
            _starting = False
    _starting = True
    threading.Thread(target=init, daemon=True, name="glass-warmup").start()

def opening_rim(x, y, size, pad, radius):
    global _device, _last_use, _disabled
    if _disabled or size[0]*size[1] > 1600000:
        return None
    try:
        if _device is None:
            warmup()
            return None
        _last_use = time.monotonic()
        bg = sample(x,y,*size).filter(ImageFilter.GaussianBlur(0.8))
        rim = _device.render(bg, pad, radius)
        rim.putalpha(ImageChops.multiply(rim.getchannel("A"), rounded_mask(size, pad, radius)))
        return rim
    except Exception as exc:
        _disabled = True
        log.warning("Glass GPU unavailable: %s",type(exc).__name__)
        return None

def has_active_animation():
    return any(window.animating and window._visible for window in list(windows))

def tick():
    global _device
    now = time.monotonic()
    if _device and now - _last_use > 8:
        _device.close()
        _device = None
    for window in list(windows):
        if window.animating and window._visible:
            window.animate(now)

@lru_cache(maxsize=12)
def bevel(size, pad, r):
    """4x-supersampled Apple-style wet glass bezel: crisp outer lip, TIR dark groove, inner caustic & zero center."""
    w, h = size
    s = 4
    sw, sh = w * s, h * s
    sp = max(0, int(pad) * s)
    sr = max(1, int(r) * s)
    if sw - sp - 1 <= sp or sh - sp - 1 <= sp:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    box = (sp, sp, sw - sp - 1, sh - sp - 1)

    # Outer razor-thin dark hairline so clear glass never dissolves on bright white surfaces
    hair_ring = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(hair_ring).rounded_rectangle(box, sr, outline=255, width=max(1, int(round(s * 0.55))))

    # Bright outer specular lip
    outer_ring = Image.new("L", (sw, sh), 0)
    osp = sp + max(1, int(round(s * 0.45)))
    if sw - osp - 1 > osp and sh - osp - 1 > osp:
        ImageDraw.Draw(outer_ring).rounded_rectangle(
            (osp, osp, sw - osp - 1, sh - osp - 1),
            max(1, sr - int(round(s * 0.45))),
            outline=255,
            width=max(s, int(round(s * 1.15))),
        )

    # Total Internal Reflection (TIR) subtle dark optical trough sandwiched between bright outer & inner rims
    tir_ring = Image.new("L", (sw, sh), 0)
    tsp = sp + int(round(s * 1.9))
    if sw - tsp - 1 > tsp and sh - tsp - 1 > tsp:
        ImageDraw.Draw(tir_ring).rounded_rectangle(
            (tsp, tsp, sw - tsp - 1, sh - tsp - 1),
            max(1, sr - int(round(s * 1.9))),
            outline=255,
            width=max(2, int(round(s * 1.3))),
        )
        tir_ring = tir_ring.filter(ImageFilter.GaussianBlur(max(1.0, s * 0.45)))

    # Crisp recessed inner caustic highlight line
    inner_ring = Image.new("L", (sw, sh), 0)
    isp = sp + int(round(s * 3.1))
    if sw - isp - 1 > isp and sh - isp - 1 > isp:
        ImageDraw.Draw(inner_ring).rounded_rectangle(
            (isp, isp, sw - isp - 1, sh - isp - 1),
            max(1, sr - int(round(s * 3.1))),
            outline=255,
            width=max(1, int(round(s * 0.65))),
        )

    out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    # Subtle outer glass contact edge
    hair = Image.new("RGBA", (sw, sh), (15, 28, 52, 0))
    hair.putalpha(hair_ring.point(lambda a: round(a * 0.24)))
    out.alpha_composite(hair)

    # Dark TIR refraction groove (secret sauce that gives wet glass real physical thickness!)
    tir = Image.new("RGBA", (sw, sh), (12, 24, 46, 0))
    tir.putalpha(tir_ring.point(lambda a: round(a * 0.20)))
    out.alpha_composite(tir)

    # Base unbroken perimeter specular rim
    base_edge = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    base_edge.putalpha(outer_ring.point(lambda a: round(a * 0.56)))
    out.alpha_composite(base_edge)

    # Diagonal key/rim specular lobes plus subtle opposite prismatic caustics
    for fx, fy, color, gain, in_gain in (
        (0.06, -0.06, (255, 255, 255), 0.99, 0.55),
        (0.94, 1.06, (182, 232, 255), 0.90, 0.45),
        (0.96, 0.04, (220, 185, 255), 0.36, 0.18),
        (0.04, 0.96, (150, 246, 226), 0.34, 0.16),
    ):
        field = Image.new("L", (160, 120), 0)
        cx, cy = int(fx * 160), int(fy * 120)
        ImageDraw.Draw(field).ellipse((cx - 96, cy - 80, cx + 96, cy + 80), fill=255)
        field = field.filter(ImageFilter.GaussianBlur(20)).resize((sw, sh), Image.Resampling.BILINEAR)
        lobe = Image.new("RGBA", (sw, sh), (*color, 0))
        outer_a = ImageChops.multiply(outer_ring, field.point(lambda a: round(a * gain)))
        inner_a = ImageChops.multiply(inner_ring, field.point(lambda a: round(a * in_gain)))
        lobe.putalpha(ImageChops.lighter(outer_a, inner_a))
        out.alpha_composite(lobe)

    res = out.resize(size, Image.Resampling.LANCZOS)
    res.putalpha(ImageChops.multiply(res.getchannel("A"), rounded_mask(size, pad, r)))
    px_w, px_h = res.size
    if px_w > 2 * pad + 16 and px_h > 2 * pad + 16:
        hole_keep = Image.new("L", size, 255)
        in_x = max(pad + 6, int(px_w * 0.18))
        in_y = max(pad + 6, int(px_h * 0.32))
        if px_w - in_x > in_x and px_h - in_y > in_y:
            ImageDraw.Draw(hole_keep).rectangle((in_x, in_y, px_w - in_x, px_h - in_y), fill=0)
            res.putalpha(ImageChops.multiply(res.getchannel("A"), hole_keep))
    return res

@lru_cache(maxsize=16)
def liquid_sheen(size, pad, r, light=True):
    """Crisp wet meniscus specular ribbon and whisper-clear glass dome highlight (minimal milky fog)."""
    w, h = size
    s = 2
    sw, sh = w * s, h * s
    sp = max(0, int(pad) * s)
    sr = max(1, int(r) * s)
    if sw - sp - 1 <= sp or sh - sp - 1 <= sp:
        return Image.new("RGBA", size, (0, 0, 0, 0))

    inner_w = sw - 2 * sp
    inner_h = sh - 2 * sp
    out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))

    # Very light convex dome glint (kept airy so refracted background stays crystal-clear!)
    compact = min(inner_w, inner_h) < 110
    dome = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(dome).ellipse(
        (sp - int(inner_w * 0.18), sp - int(inner_h * 0.78), sp + int(inner_w * 1.12), sp + int(inner_h * 0.34)),
        fill=255,
    )
    dome = dome.filter(ImageFilter.GaussianBlur(max(2.0, min(inner_w, inner_h) * 0.06)))
    peak_a = (12 if light else 10) if compact else (20 if light else 16)
    wash = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    wash.putalpha(dome.point(lambda a: round(a * peak_a / 255.0)))
    out.alpha_composite(wash)

    # Sharp thin top specular ribbon (wet liquid meniscus catchlight)
    top_band = Image.new("L", (sw, sh), 0)
    band_h = max(2, int(round(min(inner_h * (0.07 if compact else 0.09), (3.5 if compact else 6) * s))))
    ImageDraw.Draw(top_band).rounded_rectangle(
        (sp + max(s, sr // 2), sp + s, sw - sp - max(s, sr // 2), sp + s + band_h),
        radius=max(1, band_h // 2),
        fill=255,
    )
    top_band = top_band.filter(ImageFilter.GaussianBlur(max(1.0, band_h * 0.25)))
    top_a = (38 if light else 28) if compact else (72 if light else 54)
    top_layer = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    top_layer.putalpha(top_band.point(lambda a: round(a * top_a / 255.0)))
    out.alpha_composite(top_layer)

    # Cool ice-cyan bottom curved lip bounce
    bot_band = Image.new("L", (sw, sh), 0)
    bot_h = max(2, int(round(min(inner_h * (0.07 if compact else 0.09), (3.5 if compact else 6) * s))))
    ImageDraw.Draw(bot_band).rounded_rectangle(
        (sp + max(s, sr // 2), sh - sp - s - bot_h, sw - sp - max(s, sr // 2), sh - sp - s),
        radius=max(1, bot_h // 2),
        fill=255,
    )
    bot_band = bot_band.filter(ImageFilter.GaussianBlur(max(1.0, bot_h * 0.30)))
    bot_a = (18 if light else 16) if compact else (38 if light else 34)
    bot_layer = Image.new("RGBA", (sw, sh), (175, 232, 255, 0))
    bot_layer.putalpha(bot_band.point(lambda a: round(a * bot_a / 255.0)))
    out.alpha_composite(bot_layer)

    res = out.resize(size, Image.Resampling.LANCZOS)
    res.putalpha(ImageChops.multiply(res.getchannel("A"), rounded_mask(size, pad, r)))
    return res

@lru_cache(maxsize=24)
def glass_tile_bevel(width, height, radius, light=True, hovered=False):
    """Sculpted 3D inner glass bevel overlay for floating quota tiles and active pill tabs."""
    w, h = max(4, int(width)), max(4, int(height))
    r = max(2, min(int(radius), min(w, h) // 2))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)

    # Top-left bright specular arc + bottom-right cool bounce via layered rounded borders
    top_l_a = (242 if hovered else 218) if light else (150 if hovered else 108)
    bot_r_a = (138 if hovered else 96) if light else (88 if hovered else 54)
    tir_a = (38 if hovered else 24) if light else (58 if hovered else 42)
    stroke = max(1, min(3, round(min(w, h) * 0.025)))

    # Crisp full perimeter hairline
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=(255, 255, 255, bot_r_a), width=stroke)
    # Subtle TIR dark inner groove on lower half
    if w > 6 and h > 6:
        d.rounded_rectangle((stroke, stroke, w - 1 - stroke, h - 1 - stroke), radius=max(1, r - stroke),
                            outline=(15, 23, 42, tir_a), width=max(1, stroke // 2))
    # Bright top specular meniscus highlight strip inside the upper edge
    inset_x = max(r // 2 + 2, 4)
    if w > inset_x * 2 + 6 and h > 8:
        hl_h = max(2, min(4, h // 12))
        hl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(hl).rounded_rectangle(
            (inset_x, stroke, w - inset_x, stroke + hl_h),
            radius=max(1, hl_h // 2),
            fill=(255, 255, 255, 86 if light else 48),
        )
        hl = hl.filter(ImageFilter.GaussianBlur(1.2))
        # Diagonal bright key rim on top edge
        rim_top = Image.new("L", (w, h), 0)
        ImageDraw.Draw(rim_top).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=255, width=stroke)
        grad = Image.new("L", (w, h), 0)
        gd = ImageDraw.Draw(grad)
        for y in range(h):
            val = int(round(top_l_a * max(0.0, 1.0 - (y / max(1, h - 1)) * 1.45)))
            gd.line((0, y, w - 1, y), fill=val)
        key_layer = Image.new("RGBA", (w, h), (255, 255, 255, 0))
        key_layer.putalpha(ImageChops.multiply(rim_top, grad))
        out = Image.alpha_composite(out, hl)
        out = Image.alpha_composite(out, key_layer)

    mask = rounded_mask((w, h), 0, r)
    out.putalpha(ImageChops.multiply(out.getchannel("A"), mask))
    return out

@lru_cache(maxsize=8)
def frosted_rim(size, pad, r):
    """4x-supersampled subtle frosted-acrylic edge highlight."""
    w, h = size
    s = 4
    sw, sh = w * s, h * s
    sp = max(0, int(pad) * s)
    sr = max(1, int(r) * s)
    if sw - sp - 1 <= sp or sh - sp - 1 <= sp:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    ring = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(ring).rounded_rectangle((sp, sp, sw - sp - 1, sh - sp - 1), sr, outline=255, width=s)
    out = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    out.putalpha(ring.point(lambda a: round(a * 0.28)))
    res = out.resize(size, Image.Resampling.LANCZOS)
    res.putalpha(ImageChops.multiply(res.getchannel("A"), rounded_mask(size, pad, r)))
    return res

def gleam(target, pad, r, point):
    w, h = target.size
    x, y = point
    p = pad + 1
    cy = p if y < h / 2 else h - p - 1
    if w - 2 * (r + p) < 4:
        return
    x = min(w - p - r - 1, max(r + p, x))
    left, right = max(p + r, x - 64), min(w - p - r, x + 64)
    if right <= left:
        return
    sw = (right - left) * 2
    sh = 8
    streak = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(streak)
    half = max(1, sw / 2)
    for j in range(sw):
        t = (j - half) / half
        alpha = int(190 * max(0.0, 1.0 - t * t) ** 2)
        d.line((j, 0, j, 1), fill=(255, 255, 255, alpha))
        d.line((j, 2, j, 5), fill=(215, 245, 255, alpha // 3))
    streak = streak.resize((right - left, 4), Image.Resampling.LANCZOS)
    if cy != p:
        streak = streak.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        cy -= 3
    layer = Image.new("RGBA", target.size, (0, 0, 0, 0))
    layer.paste(streak, (left, cy))
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), rounded_mask(target.size, pad, r)))
    target.alpha_composite(layer)
