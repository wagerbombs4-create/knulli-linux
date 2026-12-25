"""gameBrick home server: hands games and firmware updates to Bricks on the home network.

/library  (read only)  a folder with roms/<console>/..., laid out like a Brick's card
/updates  (read only)  the files of a gameBrick release, optional
/config                the secret key, and gamebrick-library.txt to put on each card

It can only read, and only hands out games, their pictures and the release files.
Saves, settings and anything else in those folders can't be asked for.
"""
import hashlib, hmac, json, os, re, secrets, sys, threading, time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


class Library:
    def __init__(self):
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
            fresh = any(0 <= time.time() - t < SETTLE for t in (st.st_mtime, st.st_ctime))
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

    def send(self, body, headers):
        self.send_response(200)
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


if __name__ == "__main__":
    if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:\d+)?", ADDRESS):
        sys.exit("Set ADDRESS to how a Brick reaches this server, such as http://192.168.1.50:8790")
    KEY, library = load_key(), Library()
    try:
        print(f"{len(library.games())} games to share, not counting files that changed in the last minute. Card file: {CONFIG}/gamebrick-library.txt", flush=True)
    except OSError as e:
        sys.exit(f"Can't read the library folder: {e}")
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
