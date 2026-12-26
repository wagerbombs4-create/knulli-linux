#!/usr/bin/env python3
"""The "Get games" screen: shows the games on the home server that this Brick doesn't have,
and downloads the ones somebody picks. Looks like the games-first theme."""
import os, sys, threading, time

import pygame
from pygame._sdl2 import controller

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import library

W, H = 1024, 768
GROUND, TILE, INK, QUIET, CREAM = "#071E27", "#17404F", "#FFFFFF", "#A9C6D0", "#F6E7B4"
FONTS = os.environ.get("GB_FONTS", "/usr/share/emulationstation/themes/es-theme-games-first/fonts")
COVERS = library.CACHE + "/covers"
COLUMNS, TILE_W, TILE_H, GAP, LEFT, TOP = 4, 214, 238, 24, 48, 96
CONSOLES = {"snes": "Super Nintendo", "nes": "Nintendo", "gb": "Game Boy", "gbc": "Game Boy Color", "gba": "Game Boy Advance",
            "n64": "Nintendo 64", "megadrive": "Sega Genesis", "mastersystem": "Master System", "gamegear": "Game Gear", "pcengine": "TurboGrafx-16"}

fonts = {}


def font(weight, size):
    if (weight, size) not in fonts:
        fonts[weight, size] = pygame.font.Font(f"{FONTS}/Bricolage-{weight}.ttf", size)
    return fonts[weight, size]


def shorten(text, f, width):
    if f.size(text)[0] <= width:
        return text
    while text and f.size(text + "…")[0] > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text, f, width, most):
    lines, line = [], ""
    for word in text.split():
        if line and f.size(line + " " + word)[0] > width:
            lines.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    lines.append(line)
    if len(lines) > most:
        lines[most - 1] = " ".join(lines[most - 1:])
    return [shorten(x, f, width) for x in lines[:most]]


def rounded(picture, size, radius, fill):
    """The picture in a box with round corners, filling it (cropped) or fitting inside it."""
    pw, ph = picture.get_size()
    scale = (max if fill else min)(size[0] / pw, size[1] / ph)
    new = max(1, round(pw * scale)), max(1, round(ph * scale))
    picture = pygame.transform.smoothscale(picture.convert_alpha(), new)
    box = size if fill else new
    out = pygame.Surface(box, pygame.SRCALPHA)
    pygame.draw.rect(out, INK, out.get_rect(), border_radius=radius)
    out.blit(picture, ((box[0] - new[0]) // 2, (box[1] - new[1]) // 2), special_flags=pygame.BLEND_RGBA_MULT)
    return out


class App:
    def __init__(self):
        pygame.display.init()
        pygame.font.init()
        try:
            self.window = pygame.display.set_mode((W, H), pygame.FULLSCREEN | pygame.SCALED)
        except pygame.error as e:
            print(f"get games: no scaled screen: {e}", flush=True)
            self.window = pygame.display.set_mode((W, H), pygame.FULLSCREEN)
        self.screen = pygame.Surface((W, H), pygame.SRCALPHA, 32)
        print(f"get games: screen {pygame.display.get_driver()} {self.window.get_size()} {self.window.get_masks()}", flush=True)
        pygame.mouse.set_visible(False)
        controller.init()
        self.pads = {}
        self.games, self.pick, self.top = [], 0, 0
        self.view, self.message, self.busy = "message", ("Looking for games", ""), True
        self.server, self.held, self.got_any = None, None, False
        self.covers, self.no_cover = {}, set()        # (sha, big) -> picture
        self.want, self.wake = [], threading.Event()
        self.done, self.total, self.stop, self.problem = 0, 1, False, ""
        self.had = set()                              # picked since the screen opened
        self.dirty, self.running, self.held_key = True, True, None
        self.again, self.shown_at = 0, 0
        threading.Thread(target=self.cover_loop, daemon=True).start()
        self.look()

    # ---- work that takes time, each in its own thread ----
    def look(self):
        self.view, self.message, self.busy, self.dirty = "message", ("Looking for games", ""), True, True
        threading.Thread(target=self.do_look, daemon=True).start()

    def do_look(self):
        try:
            if not os.path.exists(library.CONFIG):
                self.message = ("Not set up yet", "Ask a grown-up to connect this Brick to the game library at home.")
                return
            self.held = self.held or library.lock(wait=30)
            if not self.held:
                raise OSError("busy")
            for name in os.listdir(library.CACHE):    # downloads that were cut off
                if name.endswith(".part"):
                    os.remove(f"{library.CACHE}/{name}")
            self.server = library.Server()
            library.finish_pending()
            found = library.not_here_yet(self.server.games())
            if found:
                self.games, self.pick, self.top, self.view = found, 0, 0, "wall"
                self.tidy()
                library.mark_seen(found)
            else:
                self.message = ("You have them all!", "There's nothing new to get right now. Ask a grown-up to add more games.")
        except library.TROUBLE as e:
            print(f"get games: {e!r}", flush=True)
            self.message = ("Can't find the game library", "This works at home, on Wi-Fi. Check that Wi-Fi is on, then try again.")
        finally:
            self.busy, self.dirty = False, True

    def tidy(self):
        """Forget covers of games that aren't on offer any more."""
        os.makedirs(COVERS, exist_ok=True)
        keep = {p["sha256"] for g in self.games for p in g["pictures"].values()}
        for name in os.listdir(COVERS):
            if name not in keep:
                os.remove(f"{COVERS}/{name}")

    def cover_loop(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            while self.want:
                sha, big, f = key = self.want.pop(0)
                if (sha, big) in self.covers or sha in self.no_cover:
                    continue
                try:
                    path = f"{COVERS}/{sha}"
                    if not os.path.exists(path):
                        self.server.fetch(dict(f), path)
                    with open(path, "rb") as file:
                        picture = pygame.image.load(file)
                    made = rounded(picture, (400, 470) if big else (TILE_W, TILE_H), 14, not big)
                    if len(self.covers) > 80:
                        self.covers.pop(next(iter(self.covers)))
                    self.covers[sha, big] = made
                except (pygame.error, *library.TROUBLE) as e:
                    print(f"get games: cover: {e!r}", flush=True)
                    self.no_cover.add(sha)
                self.dirty = True

    def cover(self, game, big=False):
        """The picture if it's there. If not, asks for it and gives None."""
        f = game["pictures"].get("thumbnail") or game["pictures"].get("image")
        if not f:
            return None
        key = f["sha256"], big
        if key not in self.covers and f["sha256"] not in self.no_cover:
            item = (*key, tuple(f.items()))
            if item not in self.want:
                self.want.append(item)
                self.wake.set()
        return self.covers.get(key)

    def get(self):
        self.done, self.total, self.stop, self.problem, self.busy, self.dirty = 0, 1, False, "", True, True
        threading.Thread(target=self.do_get, args=(self.game,), daemon=True).start()

    def do_get(self, game):
        def step(done, total):
            if self.stop:
                raise library.Stopped
            if done * 100 // total != self.done * 100 // self.total:
                self.dirty = True
            self.done, self.total = done, total
        try:
            library.grab(self.server, game, step)
            self.had.add(game["sha256"])
            self.got_any = True
        except library.Stopped:
            pass
        except library.TROUBLE as e:
            print(f"get games: {e!r}", flush=True)
            full = isinstance(e, OSError) and e.errno == 28
            self.problem = "This Brick is full. Delete a game you don't play, then try again." if full else "That didn't work. Check that Wi-Fi is on, then try again."
        finally:
            self.busy, self.dirty = False, True

    @property
    def game(self):
        return self.games[self.pick]

    # ---- buttons ----
    def press(self, key):
        self.dirty = True
        if self.view == "message":
            if key == "B":
                self.running = False
            elif key == "A" and not self.busy:
                self.look()
        elif self.view == "wall":
            n = len(self.games)
            move = {"left": -1, "right": 1, "up": -COLUMNS, "down": COLUMNS, "L": -2 * COLUMNS, "R": 2 * COLUMNS}.get(key)
            if move:
                to = self.pick + move
                if key in ("L", "R") or (key == "down" and to >= n and self.pick // COLUMNS < (n - 1) // COLUMNS):
                    to = max(0, min(n - 1, to))
                if 0 <= to < n:
                    self.pick = to
                row = self.pick // COLUMNS
                self.top = min(max(self.top, row - 1), row)
            elif key == "A":
                self.view, self.problem = "game", ""
            elif key == "B":
                self.running = False
        elif self.view == "game":
            if key == "B":
                if self.busy:
                    self.stop = True
                else:
                    self.view = "wall"
            elif key == "A" and not self.busy and self.game["sha256"] not in self.had:
                self.get()

    # A Brick's own A sits on the right, which SDL calls B. The flag is Knulli's switch for the other way round
    if os.path.exists("/var/run/ports_xbox_layout.flag"):
        BUTTONS = {pygame.CONTROLLER_BUTTON_A: "A", pygame.CONTROLLER_BUTTON_B: "B"}
    else:
        BUTTONS = {pygame.CONTROLLER_BUTTON_B: "A", pygame.CONTROLLER_BUTTON_A: "B"}
    BUTTONS |= {pygame.CONTROLLER_BUTTON_DPAD_LEFT: "left", pygame.CONTROLLER_BUTTON_DPAD_RIGHT: "right",
                pygame.CONTROLLER_BUTTON_DPAD_UP: "up", pygame.CONTROLLER_BUTTON_DPAD_DOWN: "down",
                pygame.CONTROLLER_BUTTON_LEFTSHOULDER: "L", pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: "R"}
    KEYS = {pygame.K_RETURN: "A", pygame.K_ESCAPE: "B", pygame.K_LEFT: "left", pygame.K_RIGHT: "right", pygame.K_UP: "up",
            pygame.K_DOWN: "down", pygame.K_PAGEUP: "L", pygame.K_PAGEDOWN: "R"}

    def event(self, e):
        key = None
        if e.type == pygame.QUIT or (e.type == pygame.KEYDOWN and e.key == pygame.K_F4):   # the hotkey for leaving any game
            self.running = False
        elif e.type == pygame.CONTROLLERDEVICEADDED:
            pad = controller.Controller(e.device_index)
            self.pads[pad.as_joystick().get_instance_id()] = pad
        elif e.type == pygame.CONTROLLERDEVICEREMOVED:
            self.pads.pop(e.instance_id, None)
        elif e.type == pygame.CONTROLLERBUTTONDOWN:
            key = self.BUTTONS.get(e.button)
        elif e.type == pygame.KEYDOWN:
            key = self.KEYS.get(e.key)
        elif e.type in (pygame.CONTROLLERBUTTONUP, pygame.KEYUP):
            self.held_key = None
        if key:
            self.press(key)
            self.held_key = (key, time.monotonic() + 0.4) if key not in "AB" else None

    # ---- drawing ----
    def text(self, text, x, y, weight, size, color=INK, width=W - 96, center=False):
        f = font(weight, size)
        made = f.render(shorten(text, f, width), True, color)
        self.screen.blit(made, (x - made.get_width() // 2 if center else x, y))
        return made.get_width()

    def hints(self, *pairs):
        x = W - 48
        for letter, label in reversed(pairs):
            f = font(500, 28)
            x -= f.size(label)[0]
            self.screen.blit(f.render(label, True, INK), (x, 705))
            x -= 52
            pygame.draw.circle(self.screen, INK, (x + 20, 722), 20)
            self.text(letter, x + 20, 707, 700, 24, GROUND, center=True)
            x -= 28
        return x

    def draw(self):
        self.screen.fill(GROUND)
        {"message": self.draw_message, "wall": self.draw_wall, "game": self.draw_game}[self.view]()
        self.again = 5
        self.show()

    def show(self):
        """Puts the drawing on the screen. pygame leaves the see-through part of its own screen at 0, which
        a PC ignores but the Brick may show as nothing at all, so this sends the solid drawing as it is."""
        ours, theirs = self.screen, self.window
        if theirs.get_bitsize() == 32 and theirs.get_masks()[:3] == ours.get_masks()[:3] and theirs.get_pitch() == ours.get_pitch():
            theirs.get_buffer().write(ours.get_buffer().raw)
        else:
            theirs.blit(ours, (0, 0))
        pygame.display.flip()
        self.shown_at = time.monotonic()

    def draw_message(self):
        title, more = self.message
        self.text(title, W // 2, 260, 800, 56, center=True)
        for i, line in enumerate(wrap(more, font(500, 34), 760, 4)):
            self.text(line, W // 2, 360 + i * 46, 500, 34, QUIET, center=True)
        self.hints(*([] if self.busy else [("A", "Try again")]), ("B", "Back"))

    def draw_wall(self):
        self.text("Get games", 48, 30, 700, 32)
        n = len(self.games)
        count = f"{self.pick + 1} of {n}"
        self.text(count, W - 48 - font(500, 28).size(count)[0], 32, 500, 28, QUIET)
        for i in range(self.top * COLUMNS, min(n, (self.top + 2) * COLUMNS)):
            game = self.games[i]
            box = pygame.Rect(LEFT + i % COLUMNS * (TILE_W + GAP), TOP + (i // COLUMNS - self.top) * (TILE_H + GAP), TILE_W, TILE_H)
            picture = self.cover(game)
            if i == self.pick:
                pygame.draw.rect(self.screen, INK, box.inflate(18, 18), 5, border_radius=20)
            if picture:
                self.screen.blit(picture, box)
            else:
                pygame.draw.rect(self.screen, TILE, box, border_radius=12)
                for j, line in enumerate(wrap(game.get("name") or game["file"], font(700, 28), TILE_W - 32, 5)):
                    self.text(line, box.x + 16, box.y + 14 + j * 36, 700, 28)
            if game["sha256"] in self.had:
                self.tick(box.right - 30, box.bottom - 30)
        self.text(self.game.get("name") or self.game["file"], 48, 620, 800, 54)
        left = self.hints(("A", "Look"), ("B", "Back"))
        self.text(self.facts(self.game), 48, 705, 500, 28, QUIET, left - 48)

    def tick(self, x, y):
        pygame.draw.circle(self.screen, CREAM, (x, y), 24)
        pygame.draw.lines(self.screen, GROUND, False, [(x - 11, y + 1), (x - 3, y + 10), (x + 12, y - 9)], 6)

    @staticmethod
    def facts(g):
        players = {"": "", "1": "1 player"}.get(g.get("players", ""), g.get("players", "").replace("-", " to ") + " players")
        return ", ".join(x for x in (CONSOLES.get(g["system"], g["system"]), players) if x)

    def draw_game(self):
        g, area = self.game, pygame.Rect(48, 48, 400, 470)
        picture = self.cover(g, big=True)
        if picture:
            self.screen.blit(picture, area)
        else:
            pygame.draw.rect(self.screen, TILE, area, border_radius=14)
            self.text("No picture" if not self.waiting_for_cover(g) else "", area.centerx, area.centery - 20, 500, 30, QUIET, center=True)
        x, y, width = 488, 48, W - 488 - 48
        for line in wrap(g.get("name") or g["file"], font(800, 48), width, 3):
            self.text(line, x, y, 800, 48, width=width)
            y += 56
        self.text(self.facts(g), x, y + 6, 500, 28, QUIET, width)
        y += 58
        for line in wrap(g.get("desc", ""), font(500, 30), width, (518 - y) // 40):
            self.text(line, x, y, 500, 30, width=width)
            y += 40
        bar = pygame.Rect(48, 566, W - 96, 84)
        if self.busy:
            share = self.done / max(self.total, 1)
            pygame.draw.rect(self.screen, TILE, bar, border_radius=20)
            self.screen.set_clip(pygame.Rect(bar.x, bar.y, round(bar.w * share), bar.h))
            pygame.draw.rect(self.screen, CREAM, bar, border_radius=20)
            self.text(f"Getting it, {share:.0%}", W // 2, 584, 700, 38, GROUND, center=True)
            self.screen.set_clip(pygame.Rect(bar.x + round(bar.w * share), bar.y, bar.w, bar.h))
            self.text(f"Getting it, {share:.0%}", W // 2, 584, 700, 38, INK, center=True)
            self.screen.set_clip(None)
            self.hints(("B", "Stop"))
        elif g["sha256"] in self.had:
            self.tick(72, 608)
            self.text("It's on your Brick! Find it on your shelves.", 116, 584, 700, 38, CREAM)
            self.hints(("B", "Back"))
        else:
            pygame.draw.rect(self.screen, CREAM, bar, border_radius=20)
            self.text("Get this game", W // 2, 584, 700, 38, GROUND, center=True)
            left = self.hints(("A", "Get it"), ("B", "Back"))
            for i, line in enumerate(wrap(self.problem, font(500, 28), left - 48, 2)):
                self.text(line, 48, 672 + i * 36, 500, 28, CREAM, left - 48)

    def waiting_for_cover(self, g):
        return any(p["sha256"] not in self.no_cover for p in g["pictures"].values())

    def run(self):
        while self.running:
            e = pygame.event.wait(40)
            while e.type != pygame.NOEVENT:
                self.event(e)
                e = pygame.event.poll()
            if self.held_key and time.monotonic() > self.held_key[1]:
                self.press(self.held_key[0])
                self.held_key = self.held_key[0], time.monotonic() + 0.12
            if self.dirty:
                self.dirty = False
                self.draw()
            elif self.again or time.monotonic() > self.shown_at + 1:   # the Brick can hold a picture back until the next one
                self.again = max(0, self.again - 1)
                self.show()
        self.stop = True
        if self.got_any:                              # so that the new games are on every shelf
            try:
                library.urllib.request.urlopen(library.ES + "/reloadgames", timeout=10).close()
            except OSError:
                pass


if __name__ == "__main__":
    App().run()
    sys.stdout.flush()
    os._exit(0)                                       # don't wait for a download that hasn't noticed yet
