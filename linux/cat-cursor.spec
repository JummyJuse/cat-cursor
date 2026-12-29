# Packages the tree the Linux workflow assembles for the .deb:
#   rpmbuild -bb linux/cat-cursor.spec --define "payload /path/to/tree"
Name:       cat-cursor
Version:    1.2.0
Release:    1
Summary:    Animated mouse companion for Linux X11 and KDE Plasma Wayland
License:    LicenseRef-Unknown
URL:        https://github.com/JummyJuse/cat-cursor
BuildArch:  noarch
AutoReqProv: no

Requires:   /usr/bin/python3
Requires:   python3-gobject
Requires:   python3-cairo
Requires:   gtk3
Requires:   libX11
Requires:   libXi
Recommends: pulseaudio-utils
Recommends: gtk-layer-shell

# Ship the files exactly as staged (no byte-compiling or shebang rewriting).
%global __os_install_post %{nil}

%description
Native transparent GTK overlay with the original Cat Cursor character animations.

%install
cp -a %{payload}/usr %{buildroot}/

%files
%{_bindir}/cat-cursor
%{_datadir}/cat-cursor
%{_datadir}/applications/cat-cursor.desktop
%{_datadir}/icons/hicolor/128x128/apps/cat-cursor.png
