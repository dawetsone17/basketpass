# app/config.py
DEVICE_PATH = "/dev/input/by-id/usb-IC_Reader_IC_Reader_08FF20171101-event-kbd"  # ← UPRAV podle ls -l /dev/input/by-id/
RESOLUTION = (480, 320)                          # Waveshare 3.5" typicky 480x320
FULLSCREEN = True
CLEAR_AFTER_MS = 3000                            # jak dlouho držet hlášku po skenu
LOGO_PATH = "app/assets/matchday.png"                # vlož sem klubové logo (PNG)
ADMIN_TOGGLE = ("ctrl+alt+s")                    # tajná zkratka
QUIT_TOGGLE  = ("ctrl+alt+q")
FONT_NAME = "DejaVu Sans"
