# Cat Cursor on Linux

Native Linux companion with the original character artwork and a spring follower
that trails behind the normal mouse pointer. Choose your character, size,
opacity, toy and idle/napping behaviour in the settings window.

## Supported desktops

- **KDE Plasma 6 (Wayland)**: native GTK layer-shell overlay and a temporary KWin
  script that supplies logical cursor coordinates over the local session bus.
  The pet follows outside the settings window, across native Wayland apps and
  outputs, without taking pointer or keyboard focus. No XWayland, root at
  runtime, raw input-device access, screen recording or remote-desktop
  permissions are required. An optional native KWin extension restores global
  click/drag/scroll reactions on Plasma 6.3+.
- **X11/Xorg** with compositing enabled: existing GTK/XInput2 backend with
  global click, drag and scroll reactions.
- **Umbriel**: supported through an evdev backend (see below).
- **Other Wayland compositors (including niri)**: not supported yet.

Check your session with `echo "$XDG_SESSION_TYPE"`. The launcher automatically
chooses the appropriate backend.

KDE Wayland's scripting API provides global pointer movement. The optional
**Cat Cursor input extension** supplements it with global mouse presses and
scrolling, so the same roll, click attacks, drag and sound triggers work as
on X11. Without that extension the pet still follows, plays and naps.
This is not a custom mouse pointer replacement.

## Umbriel

Umbriel has no interface that reports the cursor position, so the companion
works it out itself:

- Motion, clicks and scrolling are read from `/dev/input` through libinput.
  Your user needs to be in the `input` group (`sudo usermod -aG input "$USER"`, then log in
  again). Only devices with a left mouse button are opened. Note that group
  membership lets any program you run read all input devices.
- The position is integrated from that motion. libinput is configured with the
  `accel_profile` and `sensitivity` from Umbriel's `[input.mouse]` and
  `[input.touchpad]` settings, so any profile works. Restart the companion
  after changing them; per-device `[[input.device]]` overrides are not read.
- A transparent layer-shell surface on each monitor locates the pointer at
  start-up, after Umbriel moves focus, and at most every 20 seconds once the
  mouse rests. It accepts input for up to 0.12 s, so a tooltip may close or a
  click made in that instant may be lost.

The position can be off after a game locks the pointer, until the next
correction. libinput and GTK layer shell (`gtk-layer-shell` on Fedora and
Arch) are required.

## Install

Download the `linux-desktop` artifact from the GitHub Actions **Linux app**
workflow. Extract the Actions zip. It contains a portable tarball and Debian
package.

### Debian / Ubuntu / Mint / KDE neon

Install the Debian package:

```sh
sudo apt install ./cat-cursor-linux.deb
```

For a portable archive install the dependencies instead:

```sh
sudo apt install python3 python3-gi python3-gi-cairo python3-cairo gir1.2-gtk-3.0 libx11-6 libxi6 pulseaudio-utils
# Needed for KDE Plasma Wayland, including if recommends were skipped:
sudo apt install gir1.2-gtklayershell-0.1
```

### Fedora

```sh
sudo dnf install python3 python3-gobject python3-cairo gtk3 libX11 libXi pulseaudio-utils gtk-layer-shell
```

### Arch

```sh
sudo pacman -S python python-gobject python-cairo gtk3 libx11 libxi libpulse gtk-layer-shell
```

Extract `cat-cursor-linux.tar.gz` and launch:

```sh
tar -xzf cat-cursor-linux.tar.gz
cd cat-cursor-linux
./cat-cursor
```

For the installed Debian package, launch **Cat Cursor** from your applications
menu. Minimize the settings window to leave the companion running, or close it
to quit. The KWin script is loaded only while the app runs and unloaded on
normal exit. If the pet fails to start, run the launcher in a terminal to see
the diagnostic; no KWin restart or manual script installation is needed.

## Enable global KDE Wayland click and scroll reactions

The optional extension is a small compiled KWin plugin, not an input-grabbing
window. It observes button and wheel events without filtering, replaying or
injecting them. It does not collect keyboard input or store an input history.
It exposes only a compact mouse-button/scroll state to one active reader on
the local session bus, stops collecting on screen lock or lease expiry, and
is unloaded when the Cat Cursor instance that loaded it exits normally.

**KWin 6.3 or later is required for this extension.** Binary KWin plugins are
version-specific, so compile against the exact development SDK installed on
your machine. After every KWin package update, rerun this installation if
necessary (and log out/in if the currently running compositor is an older
version). Do not copy a plugin binary from another distro or KWin release.

Install development prerequisites for your distribution:

**Arch:**
```sh
sudo pacman -S --needed base-devel cmake extra-cmake-modules kwin qt6-base qt6-declarative kcoreaddons
```
**Fedora:**
```sh
sudo dnf install cmake gcc-c++ extra-cmake-modules kwin-devel qt6-qtbase-devel qt6-qtdeclarative-devel kf6-kcoreaddons-devel
```
**Debian 13 / Ubuntu 26.04 or newer with Plasma 6.3+:**
```sh
sudo apt install g++ cmake extra-cmake-modules kwin-dev qt6-base-dev qt6-declarative-dev libkf6coreaddons-dev
```

From the extracted portable package:
```sh
./kwin-input/install.sh
```

Or, if the Debian package is installed:
```sh
sh /usr/share/cat-cursor/kwin-input/install.sh
```

The installer builds as your normal user and requests sudo only to install the
compiled plugin in the system Qt plugin directory. Close and reopen Cat Cursor;
the settings window should report **Global clicks and scrolling available**.
No desktop restart is needed if the installed KWin ABI matches the running one.
If the optional extension is missing or incompatible the app automatically
falls back to movement-only operation.

To check compatibility, run `kwin_wayland --version`. You can unload the plugin
manually (after closing the app) with
`gdbus call --session --dest org.kde.KWin --object-path /Plugins --method org.kde.KWin.Plugins.UnloadPlugin catcursorinput`.
To remove it permanently, delete only the installed `catcursorinput.so` plugin
at the path printed by the installer. No system setting is permanently enabled.

## Building from source

Build the Windows project then run `Cat Cursor.exe --linux-atlas <output-directory>`.
Put the generated manifest and PNG sheets in `linux/assets/` and copy `Sounds/`
into `linux/Sounds/`. The Linux Actions workflow exports the original models
and packages the Linux app automatically.

Artwork is sampled once per animation during the build, so runtime does not
depend on a 3D graphics driver for the pet. The full live 3D editor and
independent throwable yarn are not included. KDE support has automated
cursor-bridge, input protocol, follower and geometry tests. The native plugin
is compiled against real KWin SDKs by CI; a real Plasma Wayland desktop test
is still required.
