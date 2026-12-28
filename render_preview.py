"""Render README screenshots through the actual app with fictional quota data."""
from pathlib import Path
import tkinter as tk
from PIL import Image, ImageFilter, ImageDraw
from test_core import _make_snapshot, AgySnapshot, AgyGroup, WindowPrediction
from taskbar_widget import TaskbarStrip
from widget import FloatingWidget
import material


def render():
    root = tk.Tk()
    root.withdraw()
    material.set_mode('classic')
    now = 1800000000
    gpt = _make_snapshot(28,now+14040,37,now+385200,now)
    gem = _make_snapshot(12.1,now+8400,40,now+226800,now)
    agy = AgySnapshot(available=True,observed_ts=now-8,plan_type="PRO",
        groups=[AgyGroup(id="gemini",name="Gemini",short_name="Gem",windows=gem.windows),
                AgyGroup(id="3p",name="Claude/GPT",short_name="Cla",windows=gem.windows)])
    def noop(*args):
        pass
    strip = TaskbarStrip(root,"primary",285,noop,noop)
    card = FloatingWidget(root,0,0,False,False,.9,noop,noop)
    for view in (card,strip):
        view._agy_snapshot=agy
        view._snapshot=gpt
        view._predictions={"primary":WindowPrediction("primary",36,7200,True,0,8),
                           "secondary":WindowPrediction("secondary",1.2,270000,True,0,8)}
        view._agy_predictions={"gemini":{"primary":WindowPrediction("primary",12,None,False,60,10)}}
    folder=Path("docs")
    folder.mkdir(exist_ok=True)
    for theme,bg in (("light","#e5effc"),("dark","#141c30")):
        card._theme=strip._theme=theme
        card._agy_active_group=strip._agy_active_group="gemini" if theme=="light" else "3p"
        light = theme == "light"
        material.set_mode("liquid" if light else "frost")
        strip._taskbar_style = "glass"
        frame = Image.new("RGBA", (920,968), bg)
        # Synthetic wallpaper, no user desktop or live quota data.
        draw = ImageDraw.Draw(frame)
        draw.ellipse((-300, -340, 620, 620), fill="#8cc8ff" if light else "#0e6394")
        draw.ellipse((460, 50, 1300, 950), fill="#bba4fe" if light else "#704294")
        draw.ellipse((-80, 650, 1100, 1700), fill="#8de1db" if light else "#13726f")
        frame = frame.filter(ImageFilter.GaussianBlur(96))
        for window, layer, dest, pad, radius in (
            (strip._glass, strip.render_image(gpt,False,now,848,76,96), (36,30), 0, 20),
            (card._glass, card.render_image(gpt,False,now,2.0)[0], (30,118),24,32),
        ):
            window._base, window._accent = layer, True
            window._pad, window._radius = pad, radius
            frame.alpha_composite(window._compose_frame(), dest)
        frame.convert("RGB").save(folder/(theme+".png"))
    strip.destroy()
    card.destroy()
    root.destroy()


if __name__ == "__main__":
    render()
