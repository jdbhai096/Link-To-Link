#!/bin/bash
cd "$(dirname "$0")"
echo "Link To Link v1.3 (Wayland portal + optional external OmniParser screen.parse, silent)"
export CANBERRA_DRIVER=null SDL_AUDIODRIVER=dummy
if ! python3 -c "import tkinter" 2>/dev/null; then
  echo "Tkinter missing. Install: sudo apt install python3-tk"
  echo "For Wayland portal capture/control also: sudo apt install python3-gi python3-gi-cairo gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire gstreamer1.0-plugins-base gstreamer1.0-plugins-good xdg-desktop-portal xdg-desktop-portal-gnome"
  echo "  (KDE/Plasma: xdg-desktop-portal-kde; Xfce/labwc: xdg-desktop-portal-gtk xdg-desktop-portal-wlr ydotool wl-clipboard instead of -gnome)"
  echo "For X11 screen control also: sudo apt install grim ydotool wl-clipboard ffmpeg imagemagick scrot xdotool xclip wmctrl"
  echo "Starting headless instead (no window)..."
  exec python3 link2link.py --headless
fi
exec python3 link2link.py
