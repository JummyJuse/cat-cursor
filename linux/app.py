#!/usr/bin/env python3
"""Cat Cursor native X11 and KDE Wayland companion."""
import argparse
import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
import time

BASE = pathlib.Path(__file__).resolve().parent
CONFIG = pathlib.Path(os.environ.get("XDG_CONFIG_HOME", pathlib.Path.home()/".config"))/"cat-cursor"/"settings.json"
DEFAULTS = dict(style="hedgehog", toy="yarn", size=80, opacity=100, naps=True, sounds=True, enabled=True)

def read_settings():
    try:
        data=json.loads(CONFIG.read_text())
        if not isinstance(data,dict):
            data={}
    except (OSError, ValueError):
        data={}
    result={**DEFAULTS, **{k:v for k,v in data.items() if k in DEFAULTS}}
    for k,low,high in (("size",40,150),("opacity",25,100)):
        try:
            value=float(result[k])
            result[k]=int(max(low,min(high,value))) if math.isfinite(value) else DEFAULTS[k]
        except (TypeError, ValueError):
            result[k]=DEFAULTS[k]
    if result["toy"] not in ("none","any","yarn","mouse","feather","fish"):
        result["toy"]="yarn"
    for k in ("enabled","naps","sounds"):
        result[k]=bool(result[k])
    return result

def save_settings(settings):
    try:
        CONFIG.parent.mkdir(parents=True,exist_ok=True)
        tmp=CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(settings,indent=2))
        tmp.replace(CONFIG)
    except OSError as e:
        print("Could not save settings:",e,file=sys.stderr)

def main():
    parser=argparse.ArgumentParser(description="Cat Cursor for Linux")
    parser.add_argument("--assets",type=pathlib.Path,default=BASE/"assets")
    parser.add_argument("--smoke-test",action="store_true",help=argparse.SUPPRESS)
    parser.add_argument("--background",action="store_true",help="Start minimized")
    args=parser.parse_args()
    session=os.environ.get("XDG_SESSION_TYPE","").lower()
    wayland=not args.smoke_test and (session=="wayland" or
             (not session and bool(os.environ.get("WAYLAND_DISPLAY"))))
    os.environ["GDK_BACKEND"]="wayland" if wayland else "x11"
    try:
        import gi
        gi.require_version("Gtk","3.0")
        from gi.repository import Gtk,Gdk,GdkPixbuf,GLib,Gio
        import cairo
        from follower import Follower
        if wayland:
            gi.require_version("GtkLayerShell","0.1")
            from gi.repository import GtkLayerShell
            from kwin_pointer import KWinPointer
            from evdev_pointer import EvdevPointer
            from wayland_overlay import WaylandOverlay
        else:
            from xinput import Pointer
    except (ImportError, ValueError) as e:
        print("Install GTK 3, Python GObject/Cairo and (for KDE Wayland) GTK Layer Shell packages (see README):",e,file=sys.stderr)
        return 2

    initialized=Gtk.init_check()
    if not (initialized[0] if isinstance(initialized,tuple) else initialized):
        print("Cannot open desktop display.",file=sys.stderr)
        return 2
    try:
        manifest=json.loads((args.assets/"manifest.json").read_text())
        if manifest["version"]!=1:
            raise ValueError("unsupported animation manifest")
        styles={s["id"]:s for s in manifest["styles"]}
        fw,fh,cols=manifest["frame_width"],manifest["frame_height"],manifest["columns"]
        if wayland:
            if not GtkLayerShell.is_supported():
                raise RuntimeError("This Wayland compositor has no layer-shell support.")
            if "UMBRIEL" in os.environ.get("XDG_CURRENT_DESKTOP","").upper():
                pointer=EvdevPointer()
            else:
                try:
                    pointer=KWinPointer(Gio,GLib)
                except GLib.Error as e:
                    raise RuntimeError("KDE Plasma 6 KWin cursor bridge unavailable: "+str(e)) from e
        else:
            pointer=Pointer()
    except (ValueError,KeyError,OSError,RuntimeError,GLib.Error) as e:
        print("Cannot start Cat Cursor:",e,file=sys.stderr)
        return 2

    settings=dict(DEFAULTS) if args.smoke_test else read_settings()
    if settings["style"] not in styles:
        settings["style"]=next(iter(styles))
    screen=Gdk.Screen.get_default()
    rgba=screen.get_rgba_visual()
    if rgba is None:
        print("No RGBA visual. Cat Cursor needs a composited desktop.",file=sys.stderr)
        pointer.close()
        return 2

    class Companion(Gtk.Window):
        def __init__(self,monitor=None):
            super().__init__(type=Gtk.WindowType.TOPLEVEL)
            self.monitor=monitor
            self.sprite_rect=None
            self.sprite_opacity=1.0
            self.set_title("Cat Cursor companion")
            self.set_decorated(False)
            self.set_app_paintable(True)
            self.set_visual(rgba)
            self.set_accept_focus(False)
            self.set_focus_on_map(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            if monitor is not None:
                GtkLayerShell.init_for_window(self)
                GtkLayerShell.set_namespace(self,"cat-cursor")
                GtkLayerShell.set_monitor(self,monitor)
                GtkLayerShell.set_layer(self,GtkLayerShell.Layer.OVERLAY)
                GtkLayerShell.set_keyboard_mode(self,GtkLayerShell.KeyboardMode.NONE)
                GtkLayerShell.set_exclusive_zone(self,-1)
                for edge in (GtkLayerShell.Edge.TOP,GtkLayerShell.Edge.BOTTOM,
                             GtkLayerShell.Edge.LEFT,GtkLayerShell.Edge.RIGHT):
                    GtkLayerShell.set_anchor(self,edge,True)
            else:
                self.set_keep_above(True)
                self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
            self.connect("realize",self.no_input)
            # A hidden layer surface is recreated on re-show: apply it again.
            self.connect("map",self.no_input)
            self.connect("draw",self.draw_frame)
            self.frame=None
            self.side=-1
            self.set_default_size(1,1)
        def no_input(self,*_):
            # Set it on the widget: GTK overwrites a shape set on the GdkWindow,
            # which leaves a Wayland surface accepting input everywhere.
            self.input_shape_combine_region(cairo.Region())
            self.get_window().set_pass_through(True)
        def update_sprite(self,rect,frame,side,opacity):
            old=self.sprite_rect
            if (self.get_visible() and old==rect and self.frame is frame and
                    self.side==side and self.sprite_opacity==opacity):
                return
            self.sprite_rect,self.frame,self.side,self.sprite_opacity=rect,frame,side,opacity
            if not self.get_visible():
                self.show_all()
                self.queue_draw()
            else:
                # Repaint both old and new rectangles, including their transparent pixels.
                if old is not None:
                    self.queue_draw_area(*old)
                self.queue_draw_area(*rect)
        def draw_frame(self,widget,cr):
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0,0,0,0)
            cr.paint()
            if self.frame is None or (not wayland and not screen.is_composited()):
                return True
            cr.set_operator(cairo.OPERATOR_OVER)
            cr.save()
            if self.monitor is not None:
                if self.sprite_rect is None:
                    cr.restore()
                    return True
                x,y,width,height=self.sprite_rect
                cr.translate(x,y)
            else:
                width,height=self.get_size()
            cr.scale(width/fw,height/fh)
            if self.side>0:
                cr.translate(fw,0)
                cr.scale(-1,1)
            Gdk.cairo_set_source_pixbuf(cr,self.frame,0,0)
            cr.paint_with_alpha(self.sprite_opacity if self.monitor is not None else settings["opacity"]/100)
            cr.restore()
            return True

    class Atlas:
        def __init__(self):
            self.style=None
            self.sheet=None
            self.frames={}
        def load(self, sid):
            if sid==self.style:
                return
            art=styles[sid]
            sheet=GdkPixbuf.Pixbuf.new_from_file(str(args.assets/art["file"]))
            if sheet.get_width()!=cols*fw or sheet.get_height()!=manifest["rows"]*fh or not sheet.get_has_alpha():
                raise ValueError("invalid RGBA sprite sheet: "+sid)
            self.style,self.sheet=sid,sheet
            self.frames={}
        def get(self,act,elapsed):
            clips=styles[self.style]["animations"]
            clip=clips.get(act,clips["idle"])
            duration=clip["duration"]
            pos=elapsed/duration if duration>0 else 0
            i=int((pos%1)*clip["count"]) if clip["loop"] else min(clip["count"]-1,int(pos*clip["count"]))
            index=clip["start"]+i
            if index not in self.frames:
                self.frames[index]=self.sheet.new_subpixbuf(index%cols*fw,index//cols*fh,fw,fh)
            return self.frames[index]

    class Sound:
        def __init__(self):
            self.player=shutil.which("paplay") or shutil.which("aplay")
            self.process=None
        def play(self,action,animal):
            if not settings["sounds"] or not self.player:
                return
            if action in ("leftPaw","rightPaw","bothPaws"):
                filename=("atomic-beam.wav" if animal=="godzilla" else
                          "saber-right.wav" if animal=="vader" and action=="rightPaw" else
                          "saber-left.wav" if animal=="vader" else
                          "tap2.wav" if action=="rightPaw" else "tap.wav")
            elif action=="roll":
                filename="roll.wav"
            else:
                return
            if self.process and self.process.poll() is None:
                self.process.terminate()
            path=BASE/"Sounds"/filename
            if path.is_file():
                try:
                    self.process=subprocess.Popen([self.player,str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                except OSError:
                    pass

    pet=WaylandOverlay(Gdk.Display.get_default(),Companion) if wayland else Companion()
    x,y,_=pointer.position()
    follower=Follower(x,y)
    waiting_for_pointer=wayland
    atlas=Atlas()
    sound=Sound()
    try:
        atlas.load(settings["style"])
    except Exception as e:
        print("Cannot load character art:",e,file=sys.stderr)
        pet.destroy()
        pointer.close()
        return 2
    # Validate every atlas in the smoke test, including the real model art.
    if args.smoke_test:
        try:
            for sid,style in styles.items():
                atlas.load(sid)
                for k,clip in style["animations"].items():
                    assert clip["count"]>0 and clip["duration"]>0
                    assert clip["start"]+clip["count"]<=cols*manifest["rows"]
                    frame=atlas.get(k,0)
                    assert frame.get_has_alpha()
            atlas.load(settings["style"])
        except Exception as e:
            print("Atlas validation failed:",e,file=sys.stderr)
            pointer.close()
            return 1

    control=Gtk.Window(title="Cat Cursor · Linux")
    control.set_default_size(360,260)
    control.set_border_width(16)
    control.connect("delete-event",lambda *_: (Gtk.main_quit(),False)[1])
    column=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12)
    control.add(column)
    heading=Gtk.Label(label="Choose your companion",xalign=0)
    column.pack_start(heading,False,False,0)

    def choice(label,key,options):
        row=Gtk.Box(spacing=12)
        row.pack_start(Gtk.Label(label=label,xalign=0),True,True,0)
        combo=Gtk.ComboBoxText()
        for value,name in options:
            combo.append(value,name)
        combo.set_active_id(settings[key])
        def changed(widget):
            value=widget.get_active_id()
            if value is not None:
                settings[key]=value
                save_settings(settings)
        combo.connect("changed",changed)
        row.pack_end(combo,False,False,0)
        column.pack_start(row,False,False,0)
    choice("Character","style",[(sid,s["name"]) for sid,s in styles.items()])
    choice("Toy","toy",[(k,k.title()) for k in ("none","any","yarn","mouse","feather","fish")])

    def slider(label,key,low,high):
        row=Gtk.Box(spacing=12)
        row.pack_start(Gtk.Label(label=label,xalign=0),False,False,0)
        slider=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,low,high,5)
        slider.set_value(settings[key]); slider.set_digits(0)
        def change(widget):
            settings[key]=int(widget.get_value())
            save_settings(settings)
        slider.connect("value-changed",change)
        row.pack_end(slider,True,True,0)
        column.pack_start(row,False,False,0)
    slider("Size","size",40,150)
    slider("Opacity","opacity",25,100)
    for key,label in (("enabled","Show companion"),("naps","Allow naps"),("sounds","Play sounds")):
        button=Gtk.CheckButton(label=label)
        button.set_active(settings[key])
        def changed(w,k=key):
            settings[k]=w.get_active()
            save_settings(settings)
        button.connect("toggled",changed)
        column.pack_start(button,False,False,0)
    status=Gtk.Label(xalign=0)
    status.set_line_wrap(True)
    column.pack_start(status,False,False,0)
    minimize=Gtk.Button(label="Minimize")
    minimize.connect("clicked",lambda *_: control.iconify())
    column.pack_start(minimize,False,False,0)

    previous=time.monotonic()
    started=previous
    last_action=None
    last_size=None
    errors=[]
    def tick():
        nonlocal previous,last_action,last_size,follower,waiting_for_pointer
        try:
            now=time.monotonic()
            dt=now-previous
            previous=now
            x,y,buttons,clicks,wheel=(pointer.read(settings["enabled"]) if wayland else pointer.read())
            if wayland and not pointer.ready:
                if now-started > 5:
                    raise RuntimeError("The pointer position could not be determined.")
                status.set_text("Waiting for the pointer position…")
                return True
            if waiting_for_pointer:
                follower=Follower(x,y)
                waiting_for_pointer=False
            if not settings["enabled"] or (not wayland and not screen.is_composited()):
                pet.hide()
                last_action=None
                status.set_text("Companion disabled." if not settings["enabled"] else "Enable your X11 compositor to show the transparent pet.")
                return True
            atlas.load(settings["style"])
            if not wayland:
                gscale=max(1,pet.get_scale_factor())
                x,y=x/gscale,y/gscale
            size=settings["size"]/100
            clips=styles[atlas.style]["animations"]
            act=follower.step(dt,x,y,buttons,clicks,wheel,settings["toy"],settings["naps"],size,
                              {k:v["duration"] for k,v in clips.items()})
            for cue in follower.drain_sounds():
                sound.play(cue,styles[atlas.style]["animal"])
            w,h=max(1,round(fw*2*size)),max(1,round(fh*2*size))
            left=round(follower.x-manifest["origin_x"]*2*size)
            top=round(follower.y-manifest["origin_y"]*2*size)
            frame=atlas.get(act,follower.elapsed)
            if wayland:
                pet.show_frame((left,top,w,h),frame,follower.side,settings["opacity"]/100)
            else:
                if last_size!=(w,h):
                    pet.resize(w,h)
                    last_size=(w,h)
                pet.move(left,top)
                pet.side=follower.side
                pet.frame=frame
                if not pet.get_visible():
                    pet.show_all()
                pet.queue_draw()
            message=(pointer.status if wayland else
                     "X11 · Global scrolling available" if pointer.opcode is not None else
                     "X11 · XInput2 unavailable; scroll reactions disabled")
            if status.get_text()!=message:
                status.set_text(message)
            last_action=act
            return True
        except Exception as e:
            errors.append(str(e))
            print("Companion stopped:",e,file=sys.stderr)
            pet.hide()
            status.set_text("Companion stopped: "+str(e))
            if args.smoke_test:
                Gtk.main_quit()
            return False
    if not args.smoke_test:
        control.show_all()
        if args.background:
            control.iconify()
    GLib.timeout_add(16,tick)
    if args.smoke_test:
        def finish():
            if not pet.get_visible() or not pet.get_window().get_pass_through() or pet.frame is None:
                errors.append("transparent X11 companion not visible or not click-through")
            Gtk.main_quit()
            return False
        GLib.timeout_add(1250,finish)
    try:
        Gtk.main()
    finally:
        pet.destroy()
        pointer.close()
        if not args.smoke_test:
            save_settings(settings)
    if args.smoke_test and not errors:
        print("PASS: all atlas clips, global X11 pointer, click-through GTK overlay")
    return 1 if errors else 0

if __name__=="__main__":
    raise SystemExit(main())
