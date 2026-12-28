"""One dispatch per popup opening. No swap chain or continuous render loop."""
import ctypes as c
import struct
from PIL import Image

P, U, H = c.c_void_p, c.c_uint, c.c_long
SHADER = b"""
StructuredBuffer<uint> src : register(t0);
RWStructuredBuffer<uint> dst : register(u0);
[numthreads(8,8,1)]
void main(uint3 pos : SV_DispatchThreadID) {
    uint w=src[0], h=src[1], i=pos.y*w+pos.x;
    if(pos.x>=w || pos.y>=h) return;
    float pad=src[2], radius=src[3];
    float2 halfSize=float2(w,h)*0.5;
    float2 p=float2(pos.xy)+0.5-halfSize;
    float2 q=abs(p)-(halfSize-pad-radius);
    float2 v=max(q,0);
    float depth=radius-length(v)-min(max(q.x,q.y),0);
    float innerMin=max(4.0, min(float(w)-2.0*pad, float(h)-2.0*pad));
    float band=min(max(14.0, radius*1.12), innerMin*0.28);
    if (depth<0 || depth>=band) {dst[i]=0;return;}
    float2 normal=sign(p)*(length(v)>0.001 ? normalize(v) :
                   (q.x>q.y ? float2(1,0) : float2(0,1)));
    float f=saturate(1.0-depth/band);
    // Strong plano-convex meniscus refraction bending wallpaper lines around the curved glass bezel
    float curve=2.35*f*f*f+0.35*f*f;
    float maxPull=band*0.92;
    int2 uvR=int2(clamp(float2(pos.xy)-normal*maxPull*(curve*0.78),0,float2(w-1,h-1)));
    int2 uvG=int2(clamp(float2(pos.xy)-normal*maxPull*(curve*1.00),0,float2(w-1,h-1)));
    int2 uvB=int2(clamp(float2(pos.xy)-normal*maxPull*(curve*1.24),0,float2(w-1,h-1)));
    uint cR=src[4+uvR.y*w+uvR.x];
    uint cG=src[4+uvG.y*w+uvG.x];
    uint cB=src[4+uvB.y*w+uvB.x];
    float r=float(cR&0xffu)/255.0;
    float g=float((cG>>8)&0xffu)/255.0;
    float b=float((cB>>16)&0xffu)/255.0;
    // Total Internal Reflection (TIR) subtle dark optical trough just inside the outer glass lip
    float tir=exp(-pow((depth-4.2)/2.1,2.0));
    float darkMul=1.0-0.22*tir;
    // Razor-sharp outer specular catchlight + opposite ice-cyan bounce
    float specTL=pow(saturate(dot(-normal, normalize(float2(0.70, 0.71)))), 2.6);
    float specBR=pow(saturate(dot(normal, normalize(float2(0.70, 0.71)))), 2.6);
    float lip=exp(-pow((depth-1.4)/1.25,2.0));
    float innerRim=exp(-pow((depth-7.5)/2.2,2.0))*0.28;
    float sheen=lip*(0.30+0.68*specTL+0.50*specBR)+innerRim*(0.35+0.65*specTL);
    r=saturate(r*darkMul*1.08+sheen*0.98+specBR*lip*0.08);
    g=saturate(g*darkMul*1.10+sheen*1.00+specBR*lip*0.18);
    b=saturate(b*darkMul*1.14+sheen*1.08+specBR*lip*0.30);
    float innerFade=smoothstep(0.0,0.42,f);
    float edgeFade=1.0-smoothstep(0.92,1.0,f);
    float alpha=saturate((0.92*pow(f,0.68)+0.32*lip+0.12*tir)*innerFade*edgeFade);
    dst[i]=(uint(r*255.0)) | (uint(g*255.0)<<8) | (uint(b*255.0)<<16) | (uint(alpha*255.0)<<24);
}
"""

def method(obj, index, result, *args):
    ptr = c.cast(obj, c.POINTER(c.POINTER(P)))[0][index]
    return c.WINFUNCTYPE(result, P, *args)(ptr)

def check(hr):
    if hr < 0:
        raise OSError("D3D11 HRESULT %08x" % (hr & 0xffffffff))

def release(obj):
    if obj:
        method(obj, 2, U)(obj)

class Lens:
    def __init__(self):
        self.dev, self.ctx, self.shader = P(), P(), P()
        blob, error = P(), P()
        try:
            check(c.windll.d3d11.D3D11CreateDevice(None, 1, None, 0, None, 0, 7,
                  c.byref(self.dev), None, c.byref(self.ctx)))
            check(c.windll.d3dcompiler_47.D3DCompile(SHADER, c.c_size_t(len(SHADER)), None,
                  None, None, b"main", b"cs_5_0", 0, 0, c.byref(blob), c.byref(error)))
            check(method(self.dev, 18, H, P, c.c_size_t, P, P)(self.dev,
                  method(blob, 3, P)(blob), method(blob, 4, c.c_size_t)(blob),
                  None, c.byref(self.shader)))
        except Exception:
            self.close()
            raise
        finally:
            release(error)
            release(blob)

    def close(self):
        for obj in (self.shader, self.ctx, self.dev):
            release(obj)
            obj.value = None

    def render(self, image, pad, radius):
        w, h = image.size
        n = w*h*4
        raw = struct.pack("<4I", w,h,pad,radius) + image.convert("RGBA").tobytes()
        initial = (P*3)(c.cast(c.c_char_p(raw), P), None, None)
        dev, ctx = self.dev, self.ctx
        owned = []

        def create(index, *args):
            obj = P()
            check(method(dev, index, H, *([P]*(len(args)+1)))(dev, *args, c.byref(obj)))
            owned.append(obj)
            return obj
        try:
            src = create(3, (U*6)(n+16, 1, 8, 0, 64, 4), initial)
            dest = create(3, (U*6)(n, 0, 128, 0, 64, 4), None)
            stage = create(3, (U*6)(n, 3, 0, 131072, 0, 0), None)
            srv = create(7, src, None)
            uav = create(8, dest, None)
            method(ctx, 67, None, U,U,P)(ctx,0,1,c.byref(srv))
            method(ctx, 68, None, U,U,P,P)(ctx,0,1,c.byref(uav),None)
            method(ctx, 69, None, P,P,U)(ctx,self.shader,None,0)
            method(ctx, 41, None, U,U,U)(ctx,(w+7)//8,(h+7)//8,1)
            method(ctx, 47, None, P,P)(ctx,stage,dest)
            mapped = (P*3)()
            check(method(ctx,14,H,P,U,U,U,P)(ctx,stage,0,1,0,mapped))
            try:
                return Image.frombytes("RGBA",(w,h),c.string_at(mapped[0],n))
            finally:
                method(ctx,15,None,P,U)(ctx,stage,0)
        finally:
            method(ctx,110,None)(ctx)  # ClearState
            for obj in reversed(owned):
                release(obj)


