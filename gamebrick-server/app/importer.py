"""Works out which game a file is, finds its details and pictures, and puts it in the library.

A dropped file waits in /config/waiting until someone presses Add. The names, facts and pictures
come from the public libretro lists. The descriptions are gameBrick's own, in descriptions.txt.
"""
import hashlib, io, json, os, re, secrets, shutil, threading, time, zipfile, zlib
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

BIGGEST = 100 << 20
LISTS = os.environ.get("LISTS", "https://raw.githubusercontent.com/libretro/libretro-database/master/metadat")
PICTURES = os.environ.get("PICTURES", "https://raw.githubusercontent.com/libretro-thumbnails")
SYSTEMS = {
    "snes": ("Super Nintendo", (".sfc", ".smc", ".fig", ".swc"), "Nintendo - Super Nintendo Entertainment System"),
    "nes": ("Nintendo (NES)", (".nes",), "Nintendo - Nintendo Entertainment System"),
    "gb": ("Game Boy", (".gb",), "Nintendo - Game Boy"),
    "gbc": ("Game Boy Color", (".gbc",), "Nintendo - Game Boy Color"),
    "gba": ("Game Boy Advance", (".gba",), "Nintendo - Game Boy Advance"),
    "n64": ("Nintendo 64", (".z64", ".n64", ".v64"), "Nintendo - Nintendo 64"),
    "megadrive": ("Sega Genesis", (".md", ".gen", ".smd"), "Sega - Mega Drive - Genesis"),
    "mastersystem": ("Master System", (".sms",), "Sega - Master System - Mark III"),
    "gamegear": ("Game Gear", (".gg",), "Sega - Game Gear"),
    "pcengine": ("TurboGrafx-16", (".pce",), "NEC - PC Engine - TurboGrafx 16"),
}
KINDS = ("no-intro", "genre", "maxusers", "releaseyear", "developer", "publisher", "esrb")
SHELF = {"Role-playing (RPG)": "Role Playing Game", "Puzzle": "Puzzle-Game", "Board": "Board game", "Gambling": "Casino",
         "Fighting": "Fight", "Card": "Playing cards", "Music / Dancing": "Music and Dance"}
EDITABLE = {"title": 200, "desc": 2000, "genre": 100, "players": 10}


class Sorry(Exception):
    """A problem to show on the page as it is."""


# ---- names ----
def words(n):
    n = re.sub(r"['\u2019]", "", re.sub(r"\([^)]*\)|\[[^\]]*\]", "", n)).lower()
    n = re.sub(r"\band\b", "", re.sub(r"^\s*the ", "", re.sub(r", the\b", "", n)))
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def squash(n):
    return words(n).replace(" ", "")


def region(n):
    for name, tags in ("USA", "USA|US|U|UE|JU|JUE|World"), ("Europe", "Europe|E"), ("Japan", "Japan|J"):
        if re.search(rf"\(({tags})\b", n, re.I):
            return name
    return "USA"


def plain_title(n):
    n = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", n).strip()
    return re.sub(r"^(.+?), (The|A|An)\b", r"\2 \1", n).replace(" - ", ": ")


def safe_name(n):
    n = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", n).strip(" .").lstrip("_@ .")
    base, ext = os.path.splitext(n)
    return base.encode()[:150].decode(errors="ignore").strip() + ext.lower()


def system_for(name):
    ext = os.path.splitext(name)[1].lower()
    return next((s for s, (_, ends, _) in SYSTEMS.items() if ext in ends), None)


# ---- the file itself ----
def open_rom(path, name):
    """(console, the game's bytes, its name inside the zip)"""
    ext, inner = os.path.splitext(name)[1].lower(), name
    if ext == ".7z":
        raise Sorry("I can't open .7z files. Unzip it first, then drop in the game inside.")
    if ext == ".zip":
        try:
            with zipfile.ZipFile(path) as z:
                roms = [i for i in z.infolist() if not i.is_dir() and (system_for(i.filename) or i.filename.lower().endswith(".bin"))]
                if not roms:
                    raise Sorry("There's no cartridge game in this zip that I know how to add.")
                if len(roms) > 1:
                    raise Sorry(f"This zip holds {len(roms)} games. Unzip it and drop in just the one you want.")
                inner = os.path.basename(roms[0].filename)
                with z.open(roms[0]) as f:
                    data = f.read(BIGGEST + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError):
            raise Sorry("This zip file is damaged or isn't really a zip.")
        except (RuntimeError, NotImplementedError):
            raise Sorry("I can't open this kind of zip. Unzip it first, then drop in the game inside.")
    else:
        with open(path, "rb") as f:
            data = f.read(BIGGEST + 1)
    if len(data) > BIGGEST:
        raise Sorry("That file is too big to be a cartridge game.")
    if len(data) < 1024:
        raise Sorry("This file is too small to be a game.")
    system = system_for(inner)
    if not system and inner.lower().endswith(".bin") and b"SEGA" in data[0x100:0x110]:
        system = "megadrive"
    if not system:
        raise Sorry("I don't know this kind of file. Cartridge games work: Nintendo, Super Nintendo, Game Boy, N64, Genesis and similar.")
    return system, data, inner


def crcs(d, system):
    """Every fingerprint the file could be listed under: as is, without a copier header, and with N64 bytes put in order."""
    found = [d]
    if system == "nes" and d[:3] == b"NES":
        found.append(d[16:])
    if len(d) % 1024 == 512:
        found.append(d[512:])
    if system == "n64" and len(d) % 4 == 0 and d[0] != 0x80:
        s, order = bytearray(len(d)), (1, 0, 3, 2) if d[0] == 0x37 else (3, 2, 1, 0)
        for to, source in enumerate(order):
            s[to::4] = d[source::4]
        found.append(s)
    return [f"{zlib.crc32(x):08X}" for x in found]


# ---- the public lists ----
def fetch(url, limit):
    req = urllib.request.Request(url, headers={"User-Agent": "rom-info-tool/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read(limit)


def parse(text):
    """(name, crc, value) rows out of one list"""
    for name, body in re.findall(r'\n\t(?:name|comment) "(.+)"\s*\n([\s\S]*?)\n\)', text):
        v = re.search(r'^\t(?:genre|users|releaseyear|developer|publisher|esrb_rating) "?([^"\r\n]+)', body, re.M)
        for crc in re.findall(r"\bcrc ([0-9A-Fa-f]{8})", body):
            yield name, crc.upper(), v[1].strip() if v else ""


class Lists:
    """Everything known about one console's games, downloaded once and kept for 30 days."""
    def __init__(self, folder, system):
        label, _, lib = SYSTEMS[system]
        self.by_crc, self.titles, self.facts, seen = {}, {}, {}, set()
        self.since = time.time()
        for kind in KINDS:
            path = f"{folder}/{system}-{kind}.dat"
            if not os.path.exists(path) or os.path.getmtime(path) < time.time() - 30 * 86400:
                try:
                    data = fetch(f"{LISTS}/{kind}/{urllib.parse.quote(lib)}.dat", 64 << 20)
                    with open(path + ".new", "wb") as f:
                        f.write(data)
                    os.replace(path + ".new", path)
                except OSError:
                    if not os.path.exists(path):
                        raise Sorry(f"I couldn't download the {label} game list. Check that the server can reach the internet, then try again.")
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            facts = self.facts[kind] = {}
            for name, crc, value in parse(text):
                if kind == "no-intro" or crc not in self.by_crc:
                    self.by_crc[crc] = name
                if value:
                    facts[crc] = facts["n:" + name] = value
                if name not in seen:
                    seen.add(name)
                    self.titles.setdefault(squash(name), (words(name), []))[1].append(name)

    def find(self, codes, base, inner):
        """(name if sure, key into titles, crc if sure, how sure)"""
        for c in codes:
            if c in self.by_crc:
                return self.by_crc[c], squash(self.by_crc[c]), c, "exact"
        for n in (inner, base):
            if squash(n) in self.titles and squash(n):
                return None, squash(n), None, "name"
        a = set(words(base).split())
        numbers = lambda s: {w for w in s if w.isdigit()}
        close = []
        for key, (w, _) in self.titles.items():
            b = set(w.split())
            if a and b and numbers(a) == numbers(b):
                more, less = len(a - b), len(b - a)
                if (more == 0 and less <= 5) or (less == 0 and more <= 2):
                    close.append((more + less, key))
        close.sort()
        if close and (len(close) == 1 or close[0][0] < close[1][0]):
            return None, close[0][1], None, "guess"
        return None


def picture(lib, folder, names):
    """The first picture there is for these names, or None."""
    for name in names:
        png = re.sub(r'[&*/:`<>?\\|"]', "_", name) + ".png"
        for _ in range(3):
            try:
                data = fetch(f"{PICTURES}/{lib.replace(' ', '_')}/master/{folder}/{urllib.parse.quote(png)}", 16 << 20)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    break
                time.sleep(1)
                continue
            except OSError:
                return None                      # offline: a game can do without a picture
            if data[:4] == b"\x89PNG":
                return data
            if len(data) > 300:
                break
            png = data.decode("utf-8", "replace").strip()     # this file only points to another picture
    return None


def load_descriptions(path):
    """list name|title|shelf|players|description, only the first and last always filled in"""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("|")
            if len(p) == 5 and not line.startswith("#"):
                out[squash(p[0])] = p[1:]
    return out


def sha256_of(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Importer:
    def __init__(self, library, config, descriptions):
        self.roms, self.waiting, self.lists = library + "/roms", config + "/waiting", config + "/lists"
        os.makedirs(self.waiting, exist_ok=True)
        os.makedirs(self.lists, exist_ok=True)
        self.descriptions, self.loaded, self.lock = load_descriptions(descriptions), {}, threading.RLock()

    # ---- games waiting to be added ----
    def folder(self, id):
        path = f"{self.waiting}/{id}"
        if not re.fullmatch(r"[0-9a-f]{32}", id) or not os.path.isdir(path):
            raise Sorry("That game is no longer in the list.")
        return path

    def info(self, id):
        with open(self.folder(id) + "/info.json", encoding="utf-8") as f:
            return json.load(f)

    def save_info(self, g):
        path = self.folder(g["id"]) + "/info.json"
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(g, f)
        os.replace(path + ".new", path)

    def all_waiting(self):
        games = []
        for id in sorted(os.listdir(self.waiting), key=lambda n: os.path.getmtime(f"{self.waiting}/{n}")):
            try:
                games.append(self.info(id))
            except (OSError, ValueError, Sorry):
                pass
        return games

    def take(self, name, stream, size):
        """Receives a dropped file and looks it up."""
        id = secrets.token_hex(16)
        folder = f"{self.waiting}/{id}"
        os.mkdir(folder)
        try:
            with open(folder + "/rom", "wb") as f:
                while size:
                    b = stream.read(min(size, 1 << 18))
                    if not b:
                        raise Sorry("The file didn't arrive in one piece. Try again.")
                    f.write(b)
                    size -= len(b)
            return self.look_up(id, name.replace("\\", "/").split("/")[-1])
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def look_up(self, id, name):
        folder = self.folder(id)
        system, data, inner = open_rom(folder + "/rom", name)
        label, _, lib = SYSTEMS[system]
        codes = crcs(data, system)
        del data
        with self.lock:
            known = self.loaded.get(system)
            if not known or known.since < time.time() - 30 * 86400:
                known = self.loaded[system] = Lists(self.lists, system)
        base = os.path.splitext(name)[0]
        g = dict(id=id, file=name, system=system, systemLabel=label, match="none", title=plain_title(base), desc="", genre="",
                 players="", developer="", publisher="", year="", rating="", image=False, thumb=False)
        hit = known.find(codes, base, os.path.splitext(inner)[0])
        if hit:
            sure, key, crc, g["match"] = hit
            here = region(base)
            names = sorted(known.titles[key][1], key=lambda n: (
                n != sure, bool(re.search(r"Beta|Proto|Virtual Console|Switch Online|Arcade|Pirate|\(Wii", n, re.I)),
                region(n) != here, region(n) != "USA", len(n)))
            fact = {k: next((v for v in [known.facts[k].get(crc)] + [known.facts[k].get("n:" + n) for n in names] if v), "") for k in KINDS[1:]}
            g["title"] = plain_title(names[0])
            g["genre"] = SHELF.get(fact["genre"], fact["genre"])
            many = fact["maxusers"]
            g["players"] = f"1-{many}" if many.isdigit() and int(many) > 1 else "1" if many else ""
            g.update(developer=fact["developer"], publisher=fact["publisher"], year=fact["releaseyear"], rating=fact["esrb"])
            ours = self.descriptions.get(key) if system == "snes" else None
            if ours:
                for field, value in zip(("title", "genre", "players", "desc"), ours):
                    g[field] = value or g[field]
            for kind, shelf in ("image", "Named_Snaps"), ("thumb", "Named_Boxarts"):
                png = picture(lib, shelf, names[:6])
                if png:
                    with open(f"{folder}/{kind}.png", "wb") as f:
                        f.write(png)
                    g[kind] = True
        self.save_info(g)
        return g

    def change(self, new):
        with self.lock:
            g = self.info(str(new.get("id")))
            for k, longest in EDITABLE.items():
                if isinstance(new.get(k), str):
                    g[k] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", new[k]).strip()[:longest]
            self.save_info(g)

    def drop(self, id):
        with self.lock:
            shutil.rmtree(self.folder(id))

    # ---- the library ----
    def open_list(self, system):
        path = f"{self.roms}/{system}/gamelist.xml"
        if not os.path.exists(path) or not os.path.getsize(path):
            return ET.Element("gameList")
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError:
            root = None
        if root is None or root.tag != "gameList":
            raise Sorry(f"The {SYSTEMS[system][0]} game list in the library can't be read, so I left it alone and added nothing.")
        return root

    def doubles(self):
        """Games in the library with the same title but maybe a different file, so there won't be two of one game."""
        out, lists = {}, {}
        for g in self.all_waiting():
            system = g["system"]
            try:
                root = lists[system] = lists[system] if system in lists else self.open_list(system)
            except Sorry:
                continue
            for n in root.findall("game"):
                path = (n.findtext("path") or "").removeprefix("./")
                if path == safe_name(g["file"]) or squash(n.findtext("name") or "") == squash(g["title"]) != "":
                    if os.path.exists(f"{self.roms}/{system}/{path}"):
                        out[g["id"]] = path
                        break
        return out

    def give(self, path):
        """New files belong to whoever owns the library, not to the container's root user."""
        st = os.stat(self.roms)
        if os.geteuid() == 0:
            os.chown(path, st.st_uid, st.st_gid)

    def place(self, source, dest):
        part = f"{os.path.dirname(dest)}/.{os.path.basename(dest)}.part"
        try:
            shutil.copyfile(source, part)
            if sha256_of(part) != sha256_of(source):
                raise Sorry("The copy in the library doesn't match the original. The disk may be failing.")
            self.give(part)
            os.replace(part, dest)
        except OSError as e:
            raise Sorry("The library is full." if e.errno == 28 else "I can't write to the library folder. Check that the server is allowed to.")
        finally:
            if os.path.exists(part):
                os.remove(part)

    def add(self, id):
        """Puts a waiting game in the library. Returns the files that are now ready to share."""
        with self.lock:
            g, src = self.info(id), self.folder(id)
            folder = f"{self.roms}/{g['system']}"
            file = safe_name(g["file"])
            if not os.path.splitext(file)[0]:
                raise Sorry("This file needs a proper name. Rename it and drop it in again.")
            try:
                for d in folder, folder + "/images":
                    if not os.path.isdir(d):
                        os.mkdir(d)
                        self.give(d)
            except OSError:
                raise Sorry("I can't write to the library folder. Check that the server is allowed to.")
            root = self.open_list(g["system"])
            dest = f"{folder}/{file}"
            if not os.path.exists(dest):
                self.place(src + "/rom", dest)
            elif sha256_of(dest) != sha256_of(src + "/rom"):
                raise Sorry(f"A different file called {file} is already in the library. Rename yours and add it again.")
            ready = [dest]
            game = next((n for n in root.findall("game") if n.findtext("path") == "./" + file), None)
            if game is None:
                game = ET.SubElement(root, "game")
            facts = {"path": "./" + file, "name": g["title"], "desc": g["desc"], "genre": g["genre"], "players": g["players"],
                     "developer": g["developer"], "publisher": g["publisher"],
                     "releasedate": g["year"] + "0101T000000" if re.fullmatch(r"\d{4}", g["year"]) else ""}
            for kind, tag in ("image", "image"), ("thumb", "thumbnail"):
                if g[kind]:
                    name = f"{os.path.splitext(file)[0]}-{kind}.png"
                    self.place(f"{src}/{kind}.png", f"{folder}/images/{name}")
                    ready.append(f"{folder}/images/{name}")
                    facts[tag] = "./images/" + name
            for tag, text in facts.items():
                if text:
                    n = game.find(tag)
                    if n is None:
                        n = ET.SubElement(game, tag)
                    n.text = text
            self.save_list(root, folder)
            shutil.rmtree(src)
            return ready

    def save_list(self, root, folder):
        """Written beside the old list, checked, then swapped in. The previous list stays as a backup."""
        path = folder + "/gamelist.xml"
        ET.indent(root)
        text = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        try:
            ET.parse(io.BytesIO(text))
        except ET.ParseError:
            raise Sorry("There's a character in the name or description that a Brick can't show. Take it out and try again.")
        if os.path.exists(path):
            shutil.copyfile(path, path + ".before-import.bak")
        with open(path + ".new", "wb") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        self.give(path + ".new")
        os.replace(path + ".new", path)
