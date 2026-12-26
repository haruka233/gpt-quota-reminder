"""Windows glass effects for the layered quota windows. GUI thread only."""
import ctypes as c
import logging
import time
import threading
import winreg
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter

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
    """Use an optional composition accent. Remove the region on fallback."""
    if not hwnd:
        return False
    policy = (I*4)(3 if on else 0, 0, 0, 0)
    arg = Attribute(19, c.cast(policy,P), c.sizeof(policy))
    try:
        ok = user.SetWindowCompositionAttribute(P(hwnd), c.byref(arg))
    except AttributeError:
        ok = False
    if not on or not ok:
        user.SetWindowRgn(P(hwnd),None,True)
        return False
    w,h = size
    gdi.CreateRoundRectRgn.restype = P
    region = gdi.CreateRoundRectRgn(pad,pad,w-pad+1,h-pad+1,2*radius,2*radius)
    if region and user.SetWindowRgn(P(hwnd),P(region),True):
        return True
    if region:
        gdi.DeleteObject(P(region))
    return native(hwnd,size,pad,radius,False)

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
        return _device.render(bg,pad,radius)
    except Exception as exc:
        _disabled = True
        log.warning("Glass GPU unavailable: %s",type(exc).__name__)
        return None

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
def bevel(size,pad,r):
    w,h = size
    out = Image.new("RGBA",size)
    d = ImageDraw.Draw(out)
    for i,color in enumerate(((255,255,255,145),(34,51,85,65),(217,244,255,46),(204,239,255,23))):
        p = pad+i
        d.rounded_rectangle((p,p,w-p-1,h-p-1),max(1,r-i),outline=color)
    for i in range(2):
        p = pad+i
        d.arc((p,p,p+2*r,p+2*r),185,270,fill=(255,255,255,220-i*108))
        d.arc((w-p-2*r-1,h-p-2*r-1,w-p-1,h-p-1),5,90,fill=(202,245,255,198-i*80))
    return out

def gleam(target,pad,r,point):
    w,h = target.size
    x,y = point
    p = pad+1
    cy = p if y < h/2 else h-p-1
    if w-2*(r+p) < 4:
        return
    x = min(w-p-r-1,max(r+p,x))
    left,right=max(p+r,x-58),min(w-p-r,x+58)
    if right <= left:
        return
    streak = Image.new("RGBA",(right-left,4))
    d = ImageDraw.Draw(streak)
    for j in range(left,right):
        alpha = int(215*max(0,1-((x-j)/58)**2)**2)
        d.line((j-left,0,j-left,0),fill=(255,255,255,alpha))
        d.line((j-left,1,j-left,2),fill=(220,247,255,alpha//3))
    if cy != p:
        streak = streak.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        cy -= 3
    target.alpha_composite(streak,(left,cy))
