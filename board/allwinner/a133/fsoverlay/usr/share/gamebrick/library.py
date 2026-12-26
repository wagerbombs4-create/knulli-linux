#!/usr/bin/env python3
"""The Brick's side of the gameBrick home library.

Games are never added by themselves. The "Get games" screen (get-games.py) lists what the
home server has and this Brick doesn't, and brings a game over when somebody picks it.
Nothing here deletes a game, replaces one, or looks at saves.

Run as a program it only looks: is there anything new to pick, and where is the server?

Off unless /userdata/system/gamebrick-library.txt exists. The home server writes
that file; it holds the server's address and a secret key. Copy it to each card.
"""
import fcntl, hashlib, hmac, json, os, re, shutil, subprocess, sys, time
import urllib.error, urllib.request
import xml.etree.ElementTree as ET

ROOT = os.environ.get("GB_ROOT", "")          # only set by the tests
DATA = ROOT + "/userdata"
CONFIG = DATA + "/system/gamebrick-library.txt"
CACHE = DATA + "/system/.cache/gamebrick-library"
ES = os.environ.get("GB_ES", "http://127.0.0.1:1234")
KEEP_FREE = 300 << 20
# Things that run, or that the menu keeps for itself, are never accepted
BAD_ENDS = (".sh", ".py", ".txt", ".xml", ".cfg", ".conf", ".keys", ".so", ".squashfs", ".pygame", ".bak", ".part", ".new")
BAD_SYSTEMS = {"ports", "tools"}
FIELDS = ("name", "desc", "genre", "players", "developer", "publisher", "releasedate")
# What can go wrong when the server is off, isn't ours, or answers nonsense
TROUBLE = (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError)


class Stopped(Exception):
    """Somebody pressed Stop."""


def game_running():
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if b"emulatorlauncher" in f.read():
                        return True
            except OSError:
                pass
    return False


def good_name(name):
    return (isinstance(name, str) and 0 < len(name.encode()) <= 200 and not name.startswith(".")
            and not re.search(r'[/\\\x00-\x1f]', name) and not name.lower().endswith(BAD_ENDS))


def good_file(f):
    return good_name(f["file"]) and isinstance(f["size"], int) and bool(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]))


def good_game(g):
    pictures = g.setdefault("pictures", {})
    return (bool(re.fullmatch(r"[a-z0-9_+-]+", g["system"])) and g["system"] not in BAD_SYSTEMS and good_file(g)
            and set(pictures) <= {"image", "thumbnail"} and all(good_file(p) for p in pictures.values())
            and all(isinstance(g.get(k, ""), str) for k in FIELDS))


class Server:
    def __init__(self):
        conf = {}
        with open(CONFIG, encoding="utf-8-sig") as f:
            for line in f:
                k, eq, v = line.strip().partition("=")
                if eq:
                    conf[k.strip()] = v.strip()
        self.key = bytes.fromhex(conf["key"])
        m = re.fullmatch(r"(https?://)([A-Za-z0-9.-]+)((?::\d+)?)/?", conf["server"])
        if len(self.key) < 32 or not m:
            raise ValueError("gamebrick-library.txt isn't right")
        host = m[2]
        if host.endswith(".local"):          # names the system itself can't look up
            out = subprocess.run(["avahi-resolve", "-4", "-n", host], capture_output=True, text=True, timeout=10)
            host = (out.stdout.split() + ["", ""])[1] or host
        self.base = m[1] + host + m[3]

    def sign(self, data):
        return hmac.new(self.key, data, hashlib.sha256).hexdigest()

    def open(self, path):
        req = urllib.request.Request(self.base + path, headers={"X-GB-Proof": self.sign(b"GET " + path.encode())})
        return urllib.request.urlopen(req, timeout=20)

    def games(self):
        """Every game the server has that this Brick could play."""
        with self.open("/v1/list") as r:
            body = r.read(64 << 20)
            if not hmac.compare_digest(r.headers.get("X-GB-Proof", ""), self.sign(body)):
                raise ValueError("The list isn't from the right server")
        write(CACHE + "/server", self.base)      # gamebrick-update looks here for updates kept at home
        return [g for g in json.loads(body)["games"] if good_game(g) and os.path.isdir(f"{DATA}/roms/{g['system']}")]

    def fetch(self, f, dest, step=lambda got: None):
        """Download to the side, check it, then move it into place in one step."""
        if shutil.disk_usage(DATA).free < f["size"] + KEEP_FREE:
            raise OSError(28, "card full")
        part = f"{CACHE}/{f['sha256']}.part"
        h, got = hashlib.sha256(), 0
        try:
            with self.open("/v1/file/" + f["sha256"]) as r, open(part, "wb") as out:
                while got <= f["size"]:
                    b = r.read(1 << 16)
                    if not b:
                        break
                    out.write(b)
                    h.update(b)
                    got += len(b)
                    step(got)
                out.flush()
                os.fsync(out.fileno())
            if got != f["size"] or h.hexdigest() != f["sha256"]:
                raise ValueError("damaged download")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(part, dest)
        finally:
            if os.path.exists(part):
                os.remove(part)


def write(path, text):
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def read_json(name, default):
    try:
        with open(f"{CACHE}/{name}", encoding="utf-8") as f:
            data = json.load(f)
        return data if type(data) is type(default) else default
    except (OSError, ValueError):
        return default


def lock(wait=0):
    """Only one program works on the library at a time. None if another one keeps it."""
    os.makedirs(CACHE, exist_ok=True)
    f = open(CACHE + "/lock", "w")
    for left in range(int(wait * 10), -1, -1):
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if left:
                time.sleep(0.1)
    f.close()


# ---- the menu's own list of games ----
def load_list(system):
    path = f"{DATA}/roms/{system}/gamelist.xml"
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return ET.Element("gameList")
    root = ET.parse(path).getroot()
    if root.tag != "gameList":
        raise ValueError("gamelist")
    return root


def squash(name):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", name.lower()))


def not_here_yet(games):
    """Leaves out games this Brick has, also under another file name."""
    names = {}
    for system in {g["system"] for g in games}:
        names[system] = set()
        try:
            for n in load_list(system).findall("game"):
                path = (n.findtext("path") or "").removeprefix("./")
                if path and os.path.exists(f"{DATA}/roms/{system}/{path}"):
                    names[system].add(squash(n.findtext("name") or ""))
        except (OSError, ET.ParseError, ValueError):
            pass
    out = [g for g in games if not os.path.lexists(f"{DATA}/roms/{g['system']}/{g['file']}")
           and (squash(g.get("name", "")) or None) not in names[g["system"]]]
    return sorted(out, key=lambda g: g.get("name", g["file"]).lower())


def entry_for(root, game):
    """The list entry to add or complete, or None when the Brick already has a good one."""
    path = "./" + game["file"]
    old = next((n for n in root.findall("game") if n.findtext("path") == path), None)
    pictures = {k: "./images/" + v["file"] for k, v in game["pictures"].items()
                if os.path.exists(f"{DATA}/roms/{game['system']}/images/{v['file']}")}
    if old is not None and (old.findtext("image") or not pictures.get("image")):
        return None
    new = ET.Element("game")
    if old is not None:
        new.extend(list(old))    # keeps favourites and play counts
    for tag, text in {"path": path, **{k: game.get(k) for k in FIELDS}, **pictures}.items():
        if text and not new.findtext(tag):
            for empty in new.findall(tag):
                new.remove(empty)
            ET.SubElement(new, tag).text = text
    return new


def post(path, body, kind):
    req = urllib.request.Request(ES + path, data=body, headers={"Content-Type": kind}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def tell_menu(game):
    """The running menu adds the game itself, so it can't write over our change later. True when it's done."""
    system = game["system"]
    root = load_list(system)
    entry = entry_for(root, game)
    if entry is None:
        return True
    part = ET.Element("gameList")
    part.append(entry)
    try:
        post(f"/addgames/{system}", ET.tostring(part, encoding="utf-8"), "application/xml")
        return True
    except OSError:
        pass                     # refused, or the menu isn't running
    if subprocess.run(["pidof", "emulationstation"], capture_output=True).returncode == 0:
        return False             # it is there but busy: try again later
    for old in [n for n in root.findall("game") if n.findtext("path") == entry.findtext("path")]:
        root.remove(old)
    root.append(entry)
    write(f"{DATA}/roms/{system}/gamelist.xml", '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode"))
    return True


def finish_pending():
    """Completes the menu entries of games that arrived but that the menu doesn't know about yet."""
    left = []
    for g in read_json("pending.json", []):
        try:
            if os.path.exists(f"{DATA}/roms/{g['system']}/{g['file']}") and not tell_menu(g):
                left.append(g)
        except (ET.ParseError, ValueError):
            print(f"{g['system']}: the game list can't be read, so it was left alone")
    write(CACHE + "/pending.json", json.dumps(left))


def grab(server, game, step=lambda done, total: None):
    """Brings one game to this Brick, with its pictures and its place in the menu."""
    folder = f"{DATA}/roms/{game['system']}"
    pictures = [p for p in game["pictures"].values() if not os.path.lexists(f"{folder}/images/{p['file']}")]
    total, before = game["size"] + sum(p["size"] for p in pictures), 0
    # The game itself comes last, so that it is never there without the rest
    for f, dest in [(p, f"{folder}/images/{p['file']}") for p in pictures] + [(game, f"{folder}/{game['file']}")]:
        if f is game:
            others = [g for g in read_json("pending.json", []) if (g["system"], g["file"]) != (game["system"], game["file"])]
            write(CACHE + "/pending.json", json.dumps(others + [game]))
            if os.path.lexists(dest):
                break
        server.fetch(f, dest, lambda got: step(before + got, total))
        before += f["size"]
    finish_pending()


def mark_seen(games):
    """No notice about games somebody has already been shown."""
    write(CACHE + "/seen.json", json.dumps(sorted(set(read_json("seen.json", [])) | {g["sha256"] for g in games})))


def check():
    server = Server()
    finish_pending()
    games = not_here_yet(server.games())
    seen = read_json("seen.json", [])
    new = [g for g in games if g["sha256"] not in seen]
    if new and not game_running():
        name = new[0].get("name") or new[0]["file"]
        text = f"New in Get games: {name}" if len(new) == 1 else f"{len(new)} new games to pick from in Get games"
        print(text)
        try:
            post("/notify", text.encode(), "text/plain")
            mark_seen(new)
        except OSError:
            pass
    return 0


def main():
    if not os.path.exists(CONFIG):
        return 4                 # not set up
    held = lock()
    if not held:
        return 3                 # somebody is picking games right now
    try:
        return check()
    except TROUBLE as e:
        print(f"library: {e}")
        return 3


if __name__ == "__main__":
    sys.exit(main())
