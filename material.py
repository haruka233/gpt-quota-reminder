"""Windows glass effects for the layered quota windows. GUI thread only."""
import ctypes as c
import logging
import time
import threading
import winreg
from functools import lru_cache
import random
from PIL import Image, ImageChops, ImageDraw, ImageFilter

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
    """Clear legacy Win32 blur regions (which clip as sharp squares on Win11) and report software glass support."""
    if not hwnd:
        return False
    policy = (I*4)(0, 0, 0, 0)
    arg = Attribute(19, c.cast(policy, P), c.sizeof(policy))
    try:
        user.SetWindowCompositionAttribute(P(hwnd), c.byref(arg))
    except AttributeError:
        pass
    try:
        user.SetWindowRgn(P(hwnd), None, True)
    except Exception:
        pass
    return bool(on and enabled())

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

def sample_backdrop(x, y, size, pad, radius, blur_radius=11.0, add_grain=False):
    """Sample only the covered rect, blur smoothly, optionally add frost grain, and mask to anti-aliased rounded corners."""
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
    blurred = blurred.resize((w, h), Image.Resampling.BICUBIC).convert("RGBA")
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
        bg = sample(x,y,*size).filter(ImageFilter.GaussianBlur(2.3))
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

@lru_cache(maxsize=8)
def bevel(size, pad, r):
    """4x-supersampled smooth liquid-glass rim with diagonal specular sheen and zero jagged arcs."""
    w, h = size
    s = 4
    sw, sh = w * s, h * s
    sp = max(0, int(pad) * s)
    sr = max(1, int(r) * s)
    if sw - sp - 1 <= sp or sh - sp - 1 <= sp:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    box = (sp, sp, sw - sp - 1, sh - sp - 1)

    outer_ring = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(outer_ring).rounded_rectangle(box, sr, outline=255, width=s)

    inner_ring = Image.new("L", (sw, sh), 0)
    isp = sp + s
    if sw - isp - 1 > isp and sh - isp - 1 > isp:
        ImageDraw.Draw(inner_ring).rounded_rectangle(
            (isp, isp, sw - isp - 1, sh - isp - 1),
            max(1, sr - s),
            outline=255,
            width=max(1, s // 2),
        )

    out = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    # Subtle full-perimeter glass edge so rounded corners remain crisp and unbroken
    base_edge = Image.new("RGBA", (sw, sh), (255, 255, 255, 0))
    base_edge.putalpha(outer_ring.point(lambda a: round(a * 0.34)))
    out.alpha_composite(base_edge)

    # Diagonal soft specular lobes: bright white top-left, cool cyan-white bottom-right
    for fx, fy, color, gain in (
        (0.08, -0.05, (255, 255, 255), 0.78),
        (0.92, 1.05, (195, 236, 255), 0.62),
    ):
        field = Image.new("L", (160, 120), 0)
        cx, cy = int(fx * 160), int(fy * 120)
        ImageDraw.Draw(field).ellipse((cx - 95, cy - 80, cx + 95, cy + 80), fill=255)
        field = field.filter(ImageFilter.GaussianBlur(22)).resize((sw, sh), Image.Resampling.BILINEAR)
        lobe = Image.new("RGBA", (sw, sh), (*color, 0))
        outer_a = ImageChops.multiply(outer_ring, field.point(lambda a: round(a * gain)))
        inner_a = ImageChops.multiply(inner_ring, field.point(lambda a: round(a * gain * 0.35)))
        lobe.putalpha(ImageChops.lighter(outer_a, inner_a))
        out.alpha_composite(lobe)

    # Faint inner glass depth line
    depth = Image.new("RGBA", (sw, sh), (226, 244, 255, 0))
    depth.putalpha(inner_ring.point(lambda a: round(a * 0.14)))
    out.alpha_composite(depth)

    res = out.resize(size, Image.Resampling.LANCZOS)
    res.putalpha(ImageChops.multiply(res.getchannel("A"), rounded_mask(size, pad, r)))
    return res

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
