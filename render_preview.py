"""Render README screenshots through the actual app with fictional quota data."""
from pathlib import Path
import tkinter as tk
from PIL import Image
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
        frame=Image.new("RGBA",(920,968),bg)
        frame.alpha_composite(strip.render_image(gpt,False,now,848,76,96),(36,30))
        frame.alpha_composite(card.render_image(gpt,False,now,2.0)[0],(30,118))
        frame.convert("RGB").save(folder/(theme+".png"))
    strip.destroy()
    card.destroy()
    root.destroy()


if __name__ == "__main__":
    render()
