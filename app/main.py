import os, sys, time, math, select
import pygame

# TEST MODE ---------------------------------------------------
TEST_MODE = True   # <---- přepínač
# -------------------------------------------------------------

if not TEST_MODE:
    from evdev import InputDevice, ecodes
else:
    # Mock evdev pro Windows
    class ecodes:
        KEY_ENTER = pygame.K_RETURN

    class InputDevice:
        def __init__(self, path): pass
        def grab(self): pass
        def read(self): return []
        @property
        def fd(self): return 0

from app.config import DEVICE_PATH, RESOLUTION, FULLSCREEN, CLEAR_AFTER_MS, LOGO_PATH, ADMIN_TOGGLE, QUIT_TOGGLE, FONT_NAME
from app.data.firebase import init as fb_init, record_visit, get_settings, get_card, get_active_match

# ---------- Pomocné -----------
def now_ms(): return int(time.time()*1000)

def load_image(path):
    if not os.path.exists(path):
        return None
    img = pygame.image.load(path).convert()
    return img

def keymods():
    mods = pygame.key.get_mods()
    return {
        "ctrl": bool(mods & pygame.KMOD_CTRL),
        "alt":  bool(mods & pygame.KMOD_ALT),
        "shift":bool(mods & pygame.KMOD_SHIFT),
    }

def combo_pressed(pattern: str, event):
    parts = pattern.split("+")
    mods = keymods()
    key_part = parts[-1]
    need_ctrl = "ctrl"  in parts
    need_alt  = "alt"   in parts
    need_shift= "shift" in parts
    if need_ctrl and not mods["ctrl"]: return False
    if need_alt  and not mods["alt"]:  return False
    if need_shift and not mods["shift"]: return False
    return (event.type == pygame.KEYDOWN and event.key == getattr(pygame, f"K_{key_part}"))

def build_keymap():
    m = {}
    if not TEST_MODE:
        m[ecodes.KEY_ENTER] = 'ENTER'
        if hasattr(ecodes, 'KEY_KPENTER'):
            m[ecodes.KEY_KPENTER] = 'ENTER'
        for d,ch in enumerate("0123456789"):
            m[getattr(ecodes, f"KEY_{ch}")] = ch
            m[getattr(ecodes, f"KEY_KP{d}")] = ch
        for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            m[getattr(ecodes, f"KEY_{ch}")] = ch
    return m

# ---------- UI vrstvy ----------
class UI:
    def __init__(self, screen, background):
        self.screen = screen
        self.bgimg = background
        self.w, self.h = screen.get_size()
        self.big = pygame.font.SysFont(FONT_NAME, 40, bold=True)
        self.med = pygame.font.SysFont(FONT_NAME, 28)
        self.sml = pygame.font.SysFont(FONT_NAME, 20)
        self.ok = (60, 200, 90)
        self.warn = (240, 180, 60)
        self.err = (220, 70, 70)
        self.txt = (235, 235, 235)

    def draw_idle(self, club="Basketball Újezd nad Lesy"):
        if self.bgimg:
            self.screen.blit(self.bgimg, (0,0))
        self._center(self.big, f"{club} BasketPass", y=self.h*0.18, color=self.txt)
        self._center(self.med, "Přilož permanentku k čtečce", y=self.h*0.60, color=self.warn)

    def draw_msg(self, title, subtitle="", kind="ok"):
        if self.bgimg:
            self.screen.blit(self.bgimg, (0,0))
        col = {"ok": self.ok, "warn": self.warn, "err": self.err}.get(kind, self.txt)
        self._center(self.big, title, y=self.h*0.18, color=col)
        if subtitle:
            self._center(self.med, subtitle, y=self.h*0.58, color=self.txt)

    def draw_admin(self, lines):
        surf = pygame.Surface((self.w, self.h), pygame.SRCALPHA)
        surf.fill((0,0,0,0))
        box = pygame.Surface((self.w*0.96, self.h*0.44), pygame.SRCALPHA)
        box.fill((0,0,0,180))
        surf.blit(box, (self.w*0.02, self.h*0.04))
        y = int(self.h*0.06)
        for line in lines:
            txt = self.sml.render(line, True, (230,230,230))
            surf.blit(txt, (int(self.w*0.04), y))
            y += 24
        self.screen.blit(surf, (0,0))

    def draw_match_info(self, home, away, start_ts):
        if self.bgimg:
            self.screen.blit(self.bgimg, (0,0))
        # Soupeři
        self._place(self.med, home, 80, 250, self.txt)
        self._place(self.med, away, 580, 250, self.txt)

        # Datum a čas
        dt = time.strftime("%d.%m.%Y %H:%M", time.localtime(start_ts/1000))
        self._place(self.big, dt, 250, 500, self.warn)

        # Odpočet
        diff = (start_ts - now_ms()) // 1000
        if diff > 0:
            mins, secs = divmod(diff, 60)
            countdown = f"Začátek za {mins:02d}:{secs:02d}"
            self._place(self.big, countdown, 250, 560, self.ok)

    def _center(self, font, text, y, color):
        render = font.render(text, True, color)
        x = (self.w - render.get_width())//2
        self.screen.blit(render, (x, int(y)))

    def _place(self, font, text, x, y, color):
        render = font.render(text, True, color)
        self.screen.blit(render, (x, y))

# ---------- RFID + hlavní smyčka ----------
def main():
    fb_init()
    settings = get_settings()
    club = settings.get("clubName", "BC Wizards")

    # Pygame
    pygame.init()
    flags = pygame.FULLSCREEN if FULLSCREEN else 0
    screen = pygame.display.set_mode(RESOLUTION, flags)
    pygame.display.set_caption("BasketPass")
    pygame.mouse.set_visible(False)
    pygame.event.set_blocked([pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP])

    bg = load_image(LOGO_PATH)
    ui = UI(screen, bg)

    if not TEST_MODE:
        if not os.path.exists(DEVICE_PATH):
            print(f"[ERR] DEVICE_PATH neexistuje: {DEVICE_PATH}", file=sys.stderr)
        dev = InputDevice(DEVICE_PATH)
        dev.grab()
        keymap = build_keymap()
        buf = []
    else:
        buf = []  # simulace UID z klávesnice

    admin = False
    state = "idle"
    state_until = 0
    last_uid = ""
    last_result = ""

    clock = pygame.time.Clock()

    while True:
        for e in pygame.event.get():
            if combo_pressed(QUIT_TOGGLE, e):
                pygame.quit(); sys.exit(0)
            if combo_pressed(ADMIN_TOGGLE, e):
                admin = not admin

            if TEST_MODE and e.type == pygame.KEYDOWN:
                if e.key == pygame.K_RETURN:
                    uid = "".join(buf).strip().upper()
                    buf.clear()
                    if uid:
                        last_uid = uid
                        try:
                            res = record_visit(uid)
                            last_result = str(res)
                            if not res.get("ok"):
                                reason = res.get("reason")
                                if reason == "unknown_card":
                                    state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                    ui.draw_msg("Neznámá karta", "Obraťte se na obsluhu", "err")
                                elif reason == "inactive_card":
                                    state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                    ui.draw_msg("Karta je neaktivní", "", "err")
                                elif reason == "already_checked_in":
                                    state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                    ui.draw_msg("Již zaznamenáno", "Už jsi na tomto zápase zapsán", "warn")
                                elif reason == "no_active_match":
                                    state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                    ui.draw_msg("Mimo čas zápasu", "Přijďte 30 min před začátkem až 30 min po", "warn")
                                else:
                                    state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                    ui.draw_msg("Chyba systému", reason or "", "err")
                            else:
                                card = res.get("card") or get_card(uid) or {}
                                name = card.get("ownerName", "Fanoušku")
                                visits = res.get("totalVisits")
                                state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                                subtitle = f"Návštěvy celkem: {visits}" if isinstance(visits, int) else ""
                                ui.draw_msg(f"Vítej, {name}!", subtitle, "ok")
                        except Exception as ex:
                            state = "message"; state_until = now_ms()+CLEAR_AFTER_MS
                            ui.draw_msg("Chyba připojení", str(ex), "err")
                else:
                    buf.append(e.unicode.upper())

        # --- Kreslení ---
        if state == "idle" or now_ms() > state_until:
            state = "idle"
            match = get_active_match()
            if match:
                home = match.data.get("home", "DOMÁCÍ")
                away = match.data.get("away", "HOSTÉ")
                start_ts = int(match.data.get("startTs", 0))
                ui.draw_match_info(home, away, start_ts)
            else:
                ui.draw_idle(club)

        if admin:
            lines = [
                "ADMIN MODE (Ctrl+Alt+S)",
                f"Aktivní klub: {club}",
                f"Poslední UID: {last_uid}",
                f"Poslední výsledek: {last_result[:60]}...",
                f"Zařízení: {os.path.basename(DEVICE_PATH) if not TEST_MODE else 'SIMULACE'}",
                "Ukončit: Ctrl+Alt+Q",
            ]
            ui.draw_admin(lines)

        pygame.display.flip()
        clock.tick(60)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pygame.quit()
        sys.exit(0)
