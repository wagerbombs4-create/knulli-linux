"""gameBrick home server: hands games and firmware updates to Bricks on the home network.

/library              a folder with roms/<console>/..., laid out like a Brick's card
/updates  (read only)  the files of a gameBrick release, optional
/config                the secret key, the web page's password, and gamebrick-library.txt to put on each card

Bricks can only read: games, their pictures and the release files. Saves, settings and
anything else in those folders can't be asked for. The web page adds games to the library,
and needs the password.
"""
import hashlib, hmac, json, os, re, secrets, sys, threading, time, traceback, urllib.parse
import xml.etree.ElementTree as ET
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from importer import BIGGEST, Importer, Sorry

HERE = os.path.dirname(os.path.abspath(__file__))
LIBRARY = os.environ.get("LIBRARY", "/library")
UPDATES = os.environ.get("UPDATES", "/updates")
CONFIG = os.environ.get("CONFIG", "/config")
ADDRESS = os.environ.get("ADDRESS", "").rstrip("/")
PORT = int(os.environ.get("PORT", "8790"))
SETTLE = int(os.environ.get("SETTLE", "60"))      # leave files alone that are still being copied in
SKIP_SYSTEMS = {"ports", "tools"}
SKIP_ENDS = (".sh", ".py", ".txt", ".xml", ".cfg", ".conf", ".keys", ".so", ".squashfs", ".pygame", ".bak", ".part", ".new",
             ".db", ".tmp", ".srm", ".sav", ".state", ".png", ".jpg", ".jpeg", ".mp4", ".pdf")
FIELDS = ("name", "desc", "genre", "players", "developer", "publisher", "releasedate")


def load_key():
    path = CONFIG + "/key"
    if not os.path.exists(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        key = f.read().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        sys.exit(f"{path} is damaged. Delete it to make a new one, then copy the new card file to every Brick.")
    with open(CONFIG + "/gamebrick-library.txt", "w", newline="\n") as f:
        f.write(f"server={ADDRESS}\nkey={key}\n")
    return bytes.fromhex(key)


def load_password():
    path = CONFIG + "/page-password.txt"
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10)) + "\n")
    with open(path, encoding="utf-8-sig") as f:
        password = f.read().strip()
    if len(password) < 8:
        sys.exit(f"The password in {path} is too short. Use 8 letters or more, or delete the file to get a new one.")
    return password


class Library:
    def __init__(self):
        self.ready = set()                       # added by the web page, so known to be complete
        self.lock, self.files, self.hashes = threading.Lock(), {}, {}
        try:
            with open(CONFIG + "/checksums.json") as f:
                self.hashes = json.load(f)
        except (OSError, ValueError):
            pass

    def describe(self, path):
        """Size and checksum of a file, remembered until the file changes. None if it can't be shared yet."""
        try:
            st = os.lstat(path)
            fresh = path not in self.ready and any(0 <= time.time() - t < SETTLE for t in (st.st_mtime, st.st_ctime))
            if fresh or not os.path.isfile(path) or os.path.islink(path):
                return None
            old = self.hashes.get(path)
            if not old or old[:2] != [st.st_size, st.st_mtime_ns]:
                h = hashlib.sha256()
                with open(path, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""):
                        h.update(b)
                old = self.hashes[path] = [st.st_size, st.st_mtime_ns, h.hexdigest()]
                self.changed = True
        except OSError:
            return None
        self.files[old[2]] = path
        return {"file": os.path.basename(path), "size": old[0], "sha256": old[2]}

    def games(self):
        with self.lock:
            self.changed, found, roms = False, [], LIBRARY + "/roms"
            for system in sorted(os.listdir(roms)):
                folder = f"{roms}/{system}"
                if system in SKIP_SYSTEMS or not re.fullmatch(r"[a-z0-9_+-]+", system) or not os.path.isdir(folder):
                    continue
                info = {}
                try:
                    for n in ET.parse(folder + "/gamelist.xml").getroot().findall("game"):
                        info[(n.findtext("path") or "").removeprefix("./")] = n
                except (OSError, ET.ParseError):
                    pass
                for name in sorted(os.listdir(folder)):
                    if name.startswith((".", "_", "@")) or name.lower().endswith(SKIP_ENDS):
                        continue
                    game = self.describe(f"{folder}/{name}")
                    if not game:
                        continue
                    n = info.get(name)
                    game.update(system=system, pictures={})
                    if n is not None:
                        game.update({k: n.findtext(k) for k in FIELDS if n.findtext(k)})
                        for kind in ("image", "thumbnail"):
                            m = re.fullmatch(r"\./images/([^/\\]+\.(?:png|jpg|jpeg))", n.findtext(kind) or "", re.I)
                            picture = self.describe(f"{folder}/images/{m[1]}") if m else None
                            if picture:
                                game["pictures"][kind] = picture
                    found.append(game)
            if self.changed:
                with open(CONFIG + "/checksums.json.new", "w") as f:
                    json.dump(self.hashes, f)
                os.replace(CONFIG + "/checksums.json.new", CONFIG + "/checksums.json")
            return found


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "gameBrick", "", 60

    def refuse(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            return self.send(b"ok", {})
        if self.path == "/":
            with open(HERE + "/page.html", "rb") as f:
                return self.send(f.read(), PAGE_HEADERS)
        if self.path.startswith("/page/"):
            return self.page("GET")
        m = re.fullmatch(r"/updates/([A-Za-z0-9][A-Za-z0-9._-]*)", self.path)
        if m:                                            # signed separately, so these need no key
            return self.send_file(f"{UPDATES}/{m[1]}")
        proof = hmac.new(KEY, b"GET " + self.path.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(proof, self.headers.get("X-GB-Proof", "")):
            return self.refuse(403)
        if self.path == "/v1/list":
            body = json.dumps({"games": library.games()}).encode()
            return self.send(body, {"X-GB-Proof": hmac.new(KEY, body, hashlib.sha256).hexdigest()})
        m = re.fullmatch(r"/v1/file/([0-9a-f]{64})", self.path)
        if m and not library.files:
            library.games()                              # just restarted
        self.send_file(library.files.get(m[1]) if m else None)

    def do_POST(self):
        if self.path.startswith("/page/"):
            return self.page("POST")
        self.refuse(404)

    def page(self, method):
        """The web page's own requests."""
        try:
            path, _, query = self.path.partition("?")
            q = dict(urllib.parse.parse_qsl(query))
            # A form on another website can't send this header, or the cookie
            if method == "POST" and self.headers.get("X-GB-Page") != "1":
                return self.refuse(403)
            length = self.headers.get("Content-Length", "0")
            size = int(length) if length.isdigit() else -1
            if not 0 <= size <= (BIGGEST if path == "/page/load" else 100000) or "Transfer-Encoding" in self.headers:
                return self.answer({"error": "That file is too big to be a cartridge game."}, 413)
            if (method, path) == ("POST", "/page/login"):
                given = self.rfile.read(size).strip()
                with login_lock:                          # one guess at a time
                    if not hmac.compare_digest(given, PASSWORD.encode()):
                        time.sleep(1)
                        return self.answer({"error": "That isn't the password."}, 401)
                return self.answer({}, 200, {"Set-Cookie": f"gamebrick={SESSION}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict"})
            try:
                cookie = SimpleCookie(self.headers.get("Cookie", "")).get("gamebrick")
            except CookieError:
                cookie = None
            if not cookie or not hmac.compare_digest(cookie.value.encode(), SESSION.encode()):
                return self.answer({"error": "Type the password first."}, 401)
            match method, path:
                case "GET", "/page/waiting":
                    return self.answer({"games": importer.all_waiting()})
                case "GET", "/page/doubles":
                    return self.answer({"doubles": importer.doubles()})
                case "GET", "/page/art" if q.get("kind") in ("image", "thumb"):
                    with open(f"{importer.folder(q.get('id', ''))}/{q['kind']}.png", "rb") as f:
                        return self.send(f.read(), {"Content-Type": "image/png", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
                case "POST", "/page/load":
                    return self.answer(importer.take(q.get("name", ""), self.rfile, size))
                case "POST", "/page/save":
                    importer.change(json.loads(self.rfile.read(size)))
                    return self.answer({})
                case "POST", "/page/remove":
                    importer.drop(q.get("id", ""))
                    return self.answer({})
                case "POST", "/page/add":
                    library.ready.update(importer.add(q.get("id", "")))
                    return self.answer({})
            self.refuse(404)
        except Sorry as e:
            self.answer({"error": str(e)}, 400)
        except FileNotFoundError:
            self.refuse(404)
        except (ConnectionError, TimeoutError):
            raise
        except Exception:
            traceback.print_exc()
            self.answer({"error": "Something went wrong. The server's log says more."}, 500)

    def answer(self, data, code=200, headers={}):
        self.send(json.dumps(data).encode(), {"Content-Type": "application/json", "Cache-Control": "no-store", **headers}, code)

    def send(self, body, headers, code=200):
        self.send_response(code)
        for k, v in {"Content-Length": len(body), **headers}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path):
        try:
            f = open(path, "rb") if path else None
        except OSError:
            f = None
        if not f:
            return self.refuse(404)
        with f:
            size, start = os.fstat(f.fileno()).st_size, 0
            m = re.fullmatch(r"bytes=(\d+)-", self.headers.get("Range", ""))
            if m and int(m[1]) < size:
                start = int(m[1])
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.send_header("Content-Length", str(size - start))
            self.end_headers()
            f.seek(start)
            while True:
                b = f.read(1 << 18)
                if not b:
                    return
                self.wfile.write(b)

    def log_message(self, text, *args):
        if self.path != "/health":
            print(self.address_string(), text % args, flush=True)


PAGE_HEADERS = {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self'; "
                                           "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"}


if __name__ == "__main__":
    if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d+)?", ADDRESS):
        sys.exit("Set ADDRESS to how a Brick reaches this server, such as http://192.168.1.50:8790")
    KEY, PASSWORD, library = load_key(), load_password(), Library()
    SESSION, login_lock = hmac.new(KEY, b"page " + PASSWORD.encode(), hashlib.sha256).hexdigest(), threading.Lock()
    importer = Importer(LIBRARY, CONFIG, HERE + "/descriptions.txt")
    try:
        print(f"{len(library.games())} games to share, not counting files that changed in the last minute. Add games at {ADDRESS} with the password in page-password.txt.", flush=True)
    except OSError as e:
        sys.exit(f"Can't read the library folder: {e}")
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
