#!/usr/bin/env python3
"""Tests for gamebrick-update, the home library and the home server with its web page, on small made-up files.
Needs openssl, xdelta3 and curl. Nothing outside a temporary folder is touched."""
import hashlib, hmac, http.client, http.server, json, os, random, shutil, signal, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.parse, zipfile, io, zlib
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = HERE + "/board/allwinner/a133/fsoverlay/usr/bin"
SHARE = HERE + "/board/allwinner/a133/fsoverlay/usr/share/gamebrick"
SERVER = HERE + "/gamebrick-server/app/server.py"
SIG = "".join(f"{n}_md5={hashlib.md5(n.encode()).hexdigest()}\n" for n in ("boot0.img", "boot.img", "env.img", "boot_package.fex"))


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def get(path):
    with open(path, "rb") as f:
        return f.read()


class Slow(http.server.SimpleHTTPRequestHandler):
    """A file server with Range that can be told to break off or crawl."""
    cut, crawl, asked = 0, False, []

    def log_message(self, *a): pass

    def do_GET(self):
        try:
            data = get(self.directory + self.path)
        except OSError:
            return self.send_error(404)
        rng = self.headers.get("Range")
        start = int(rng[6:-1]) if rng else 0
        Slow.asked.append((self.path, start))
        self.send_response(206 if rng else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        data = data[start:]
        if Slow.cut and len(data) > Slow.cut:
            data, Slow.cut = data[:Slow.cut], 0
        try:
            for i in range(0, len(data), 65536):
                self.wfile.write(data[i:i + 65536])
                if Slow.crawl and len(data) > 100000:
                    time.sleep(0.05)
        except OSError:
            pass


class Update(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        Slow.cut, Slow.crawl, Slow.asked = 0, False, []
        r = random.Random(1)
        self.old = r.randbytes(6 << 20)
        self.new = self.old[:2 << 20] + r.randbytes(300000) + self.old[2 << 20:]
        self.root, self.out = self.t + "/brick", self.t + "/out"
        put(self.root + "/boot/boot/knulli", self.old)
        put(self.root + "/boot/boot/knulli.board", "trimui-brick\n")
        put(self.root + "/boot/boot/firmware.sig", SIG)
        put(self.root + "/usr/share/knulli/knulli.version", "gameBrick-1.0.0 2026/12/25 07:19\n")
        os.makedirs(self.root + "/userdata/system")
        self.key = self.t + "/key"
        subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", self.key], check=True)
        self.pub = subprocess.run(["openssl", "ec", "-in", self.key, "-pubout"], check=True, capture_output=True).stdout
        put(self.root + "/usr/share/gamebrick/update-key.pem", self.pub)
        self.release()
        handler = lambda *a: Slow(*a, directory=self.out)
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.env = {**os.environ, "GB_ROOT": self.root, "GB_URL": f"http://127.0.0.1:{self.http.server_port}"}

    def release(self, version="gameBrick-1.1.0 2026/12/26 10:00", board="trimui-brick"):
        """Runs the real release tool on a made-up build."""
        b, k = self.t + "/build", self.t + "/keep"
        put(b + "/images/rootfs.squashfs", self.new)
        put(b + "/target/usr/share/knulli/knulli.version", version)
        put(b + "/target/usr/share/gamebrick/update-key.pem", self.pub)
        put(b + "/images/knulli/images/trimui-brick/firmware.sig", f'version="{version}"\nboard={board}\n' + SIG)
        put(k + "/gameBrick-1.0.0.squashfs", self.old)
        put(k + "/gameBrick-1.0.0.version", "gameBrick-1.0.0 2026/12/25 07:19")
        subprocess.run([sys.executable, HERE + "/scripts/gamebrick-release", "make", self.key, k, self.out, b], check=True, capture_output=True)

    def edit(self, sign=True, **change):
        p = self.out + "/gamebrick-update.json"
        put(p, json.dumps({**json.loads(get(p)), **change}))
        if sign:
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", self.key, "-out", p + ".sig", p], check=True)

    def run_it(self, what):
        r = subprocess.run([sys.executable, BIN + "/gamebrick-update", what], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        return r.returncode, r.stdout.strip().split("\n")[-1]

    def path(self, n): return self.root + "/boot/boot/" + n

    def assert_ready(self):
        self.assertEqual(get(self.path("knulli.update")), self.new)
        self.assert_untouched(ready=True)

    def assert_untouched(self, ready=False):
        self.assertEqual(get(self.path("knulli")), self.old)
        self.assertFalse(os.path.exists(self.path("knulli.new")))
        self.assertEqual(os.path.exists(self.path("knulli.update")), ready)

    def test_online_asks_home_only(self):
        """The menu's check before an update: the home server, else the router, never the internet."""
        fake = self.t + "/fake"
        def online(route="", ping=1, neigh="", server=None):
            put(fake + "/ip", f'#!/bin/sh\n[ "$1" = neigh ] && echo "{neigh}" || echo "{route}"\n')
            put(fake + "/ping", f'#!/bin/sh\necho "$@" >> {self.t}/pinged\nexit {ping}\n')
            for n in ("ip", "ping"):
                os.chmod(f"{fake}/{n}", 0o755)
            path = self.root + "/userdata/system/gamebrick-library.txt"
            if server:
                put(path, f"server={server}\r\nkey=x\r\n")
            elif os.path.exists(path):
                os.remove(path)
            return subprocess.run(["sh", BIN + "/gamebrick-online"], env={**os.environ, "GB_ROOT": self.root, "PATH": fake + ":" + os.environ["PATH"]}).returncode
        put(self.out + "/health", "ok")
        home, gone, route = f"http://127.0.0.1:{self.http.server_port}", "http://127.0.0.1:1", "default via 10.10.20.1 dev wlan0"
        self.assertEqual(online(server=home), 0)
        self.assertFalse(os.path.exists(self.t + "/pinged"))
        self.assertEqual(online(route, ping=0, server=gone), 0)
        self.assertEqual(online(route, ping=0), 0)
        self.assertEqual(online(route, neigh="10.10.20.1 dev wlan0 lladdr 00:11:22:33:44:55 REACHABLE"), 0)
        self.assertNotEqual(online(route, neigh="10.10.20.1 dev wlan0  FAILED"), 0)
        self.assertNotEqual(online(server=gone), 0)
        self.assertEqual({l.split()[-1] for l in get(self.t + "/pinged").decode().splitlines()}, {"10.10.20.1"})

    def test_patch(self):
        self.assertEqual(self.run_it("check"), (0, "gameBrick-1.1.0 2026/12/26 10:00"))
        self.assertEqual(self.run_it("apply"), (0, "Restart to finish"))
        self.assert_ready()
        self.assertFalse(any("system" in p for p, _ in Slow.asked))
        Slow.asked.clear()
        self.assertEqual(self.run_it("auto")[0], 0)              # already waiting: nothing fetched again
        self.assertEqual({p for p, _ in Slow.asked}, {"/gamebrick-update.json", "/gamebrick-update.json.sig"})

    def test_modified_system_gets_the_full_file(self):
        self.old = self.old[:-9] + b"different"
        put(self.path("knulli"), self.old)
        self.old = get(self.path("knulli"))
        put(self.path("knulli"), b"x" * 50 + self.old[50:])
        self.old = get(self.path("knulli"))
        self.assertEqual(self.run_it("apply")[0], 0)
        self.assert_ready()

    def test_full_in_parts_and_broken_connection(self):
        a, b = self.new[:3 << 20], self.new[3 << 20:]
        full = []
        for n, d in (("sys.1", a), ("sys.2", b)):
            put(f"{self.out}/{n}", d)
            full.append({"name": n, "size": len(d), "sha256": hashlib.sha256(d).hexdigest()})
        self.edit(full=full, patches={})
        Slow.cut = 1500000
        self.assertEqual(self.run_it("apply")[0], 0)
        self.assert_ready()
        self.assertIn(("/sys.1", 1500000), Slow.asked)           # carried on, didn't start over

    def test_refusals(self):
        for change, sign, code in ((dict(version="gameBrick-9.0.0 x"), False, 3), (dict(board="trimui-smart-pro"), True, 3),
                                   (dict(product="Knulli"), True, 3), (dict(boot={}), True, 3),
                                   (dict(version="gameBrick-1.0.0 later"), True, 2), (dict(version="gameBrick-0.9.9 x"), True, 2),
                                   (dict(version="scarab"), True, 2)):
            with self.subTest(change):
                keep = [get(self.out + "/gamebrick-update.json" + e) for e in ("", ".sig")]
                self.edit(sign, **change)
                for what in ("check", "apply", "auto"):
                    self.assertEqual(self.run_it(what)[0], 3 if code == 3 else 2)
                self.assert_untouched()
                for e, d in zip(("", ".sig"), keep):
                    put(self.out + "/gamebrick-update.json" + e, d)
        self.edit(full=[{"name": "../../x", "size": 1, "sha256": "0"}])
        self.assertEqual(self.run_it("apply")[0], 3)

    def test_damaged_download(self):
        name = json.loads(get(self.out + "/gamebrick-update.json"))["patches"].popitem()[1]["name"]
        d = bytearray(get(f"{self.out}/{name}")); d[1000] ^= 1
        put(f"{self.out}/{name}", bytes(d))
        self.assertEqual(self.run_it("apply"), (3, "The download was damaged. Try again"))
        self.assert_untouched()

    def test_low_battery(self):
        p = self.root + "/sys/class/power_supply/battery/"
        put(p + "type", "Battery"); put(p + "capacity", "12"); put(p + "status", "Discharging")
        self.assertEqual(self.run_it("apply")[0], 3)
        self.assert_untouched()
        put(p + "status", "Charging")
        self.assertEqual(self.run_it("apply")[0], 0)

    def test_power_cut_at_any_moment(self):
        """Kill it at many points. The old system must stay whole, and .update must be complete or absent."""
        self.edit(patches={})
        Slow.crawl = True
        for i, delay in enumerate([0.2 + 0.25 * n for n in range(14)]):
            p = subprocess.Popen([sys.executable, BIN + "/gamebrick-update", "apply"], env=self.env, stdout=subprocess.DEVNULL)
            time.sleep(delay)
            p.send_signal(signal.SIGKILL if i % 2 else signal.SIGTERM)
            p.wait()
            self.assertEqual(get(self.path("knulli")), self.old)
            if os.path.exists(self.path("knulli.update")):
                self.assertEqual(get(self.path("knulli.update")), self.new)
        self.assertEqual(self.run_it("apply")[0], 0)
        self.assert_ready()

    def test_no_network(self):
        self.env["GB_URL"] = "http://127.0.0.1:1"
        self.assertEqual(self.run_it("check"), (3, "Couldn't reach the update page"))

    def test_home_first_then_github(self):
        good = self.env["GB_URL"]
        self.env["GB_URL"] = "http://127.0.0.1:1 " + good
        self.assertEqual(self.run_it("apply")[0], 0)
        self.assert_ready()


class Menu(http.server.BaseHTTPRequestHandler):
    got, status = [], 200

    def log_message(self, *a): pass

    def do_POST(self):
        Menu.got.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(Menu.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


class Games(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t)
        Menu.got, Menu.status = [], 200
        self.lib, self.root = self.t + "/library", self.t + "/brick"
        self.rom("snes", "Mario.sfc", b"mario" * 1000, name="Super Mario World", fav=True)
        self.rom("snes", "Pokémon & co.zip", b"p" * 999)
        put(self.lib + "/roms/snes/images/Mario-image.png", b"\x89PNG mario")
        put(self.lib + "/roms/ports/Evil.sh", "rm -rf /")
        put(self.lib + "/roms/snes/evil.sh", "x")
        put(self.lib + "/saves/snes/Mario.srm", b"SECRET save")
        put(self.lib + "/system/knulli.conf", "wifi.key=SECRET")
        os.symlink(self.lib + "/system/knulli.conf", self.lib + "/roms/snes/link.sfc")
        for s in ("snes", "nes", "ports"):
            os.makedirs(f"{self.root}/userdata/roms/{s}")
        put(self.root + "/userdata/saves/snes/Mario.srm", b"my save")
        self.port = self.free()
        self.start()
        m = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Menu)
        threading.Thread(target=m.serve_forever, daemon=True).start()
        self.addCleanup(m.server_close); self.addCleanup(m.shutdown)
        self.env = {**os.environ, "GB_ROOT": self.root, "GB_ES": f"http://127.0.0.1:{m.server_port}"}
        shutil.copy(self.t + "/config/gamebrick-library.txt", self.root + "/userdata/system/") if os.path.isdir(self.root + "/userdata/system") else (
            os.makedirs(self.root + "/userdata/system"), shutil.copy(self.t + "/config/gamebrick-library.txt", self.root + "/userdata/system/"))

    more = {}

    @staticmethod
    def free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def start(self):
        os.makedirs(self.t + "/config", exist_ok=True); os.makedirs(self.t + "/updates", exist_ok=True)
        put(self.t + "/updates/a.json", "0123456789")
        env = {**os.environ, "LIBRARY": self.lib, "UPDATES": self.t + "/updates", "CONFIG": self.t + "/config", "SETTLE": "0",
               "PORT": str(self.port), "PYTHONDONTWRITEBYTECODE": "1", **self.more, "ADDRESS": f"http://127.0.0.1:{self.port}"}
        self.srv = subprocess.Popen([sys.executable, SERVER], env=env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.srv.stdout.close); self.addCleanup(self.srv.wait); self.addCleanup(self.srv.kill)
        self.srv.stdout.readline()
        for _ in range(100):
            try:
                return socket.create_connection(("127.0.0.1", self.port)).close()
            except OSError:
                time.sleep(0.05)

    def rom(self, system, file, data, name=None, fav=False):
        folder = f"{self.lib}/roms/{system}"
        put(f"{folder}/{file}", data)
        if name:
            put(folder + "/gamelist.xml", f"<gameList><game><path>./{file}</path><name>{name}</name><desc>Jump &amp; run</desc>"
                f"<image>./images/Mario-image.png</image><playcount>77</playcount></game></gameList>")

    def look(self, code=0):
        """What the background job does."""
        r = subprocess.run([sys.executable, SHARE + "/library.py"], env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (code, ""), r.stdout)
        return r.stdout

    def brick(self, code, **env):
        """Runs a few lines on the Brick's side, as the Get games screen would."""
        code = "import library as L\nheld = L.lock()\ns = L.Server()\noffer = L.not_here_yet(s.games())\ng = {x['file']: x for x in offer}\n" + code
        r = subprocess.run([sys.executable, "-c", code], env={**self.env, "PYTHONPATH": SHARE, **env}, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stdout)
        return r.stdout.strip()

    def on(self, rel): return self.root + "/userdata/roms/" + rel

    def ask(self, path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body

    def test_looking_never_adds_and_says_so_once(self):
        before = sorted(os.walk(self.root + "/userdata/roms"))
        self.assertIn("2 new games", self.look())
        self.assertEqual(sorted(os.walk(self.root + "/userdata/roms")), before)
        self.assertEqual([p for p, _ in Menu.got], ["/notify"])
        self.assertEqual(self.look(), "")
        self.rom("snes", "Third.sfc", b"3" * 99)
        self.assertIn("New in Get games: Third.sfc", self.look())
        self.assertEqual(get(self.root + "/userdata/system/.cache/gamebrick-library/server").decode(), f"http://127.0.0.1:{self.port}")

    def test_grab_one_game(self):
        out = self.brick("L.grab(s, g['Mario.sfc'], lambda d, t: print(d, t))\nprint(len(L.not_here_yet(s.games())))")
        self.assertEqual(out.split("\n")[-2:], ["5010 5010", "1"])
        self.assertEqual(get(self.on("snes/Mario.sfc")), b"mario" * 1000)
        self.assertEqual(sorted(os.listdir(self.on("snes"))), ["Mario.sfc", "images"])
        self.assertEqual(get(self.root + "/userdata/saves/snes/Mario.srm"), b"my save")
        path, body = Menu.got[0]
        self.assertEqual(path, "/addgames/snes")
        n = ET.fromstring(body)[0]
        self.assertEqual([n.findtext(k) for k in ("path", "name", "desc", "image", "playcount")],
                         ["./Mario.sfc", "Super Mario World", "Jump & run", "./images/Mario-image.png", None])

    def test_deleted_games_can_be_picked_again(self):
        self.brick("L.grab(s, g['Mario.sfc'])")
        os.remove(self.on("snes/Mario.sfc"))
        self.assertEqual(self.brick("print(len(offer)); L.grab(s, g['Mario.sfc'])"), "2")
        self.assertEqual(get(self.on("snes/Mario.sfc")), b"mario" * 1000)

    def test_never_replaces_a_game(self):
        put(self.on("snes/Mario.sfc"), b"a different mario")
        self.assertEqual(self.brick("print('Mario.sfc' in g)\nL.grab(s, next(x for x in s.games() if x['file'] == 'Mario.sfc'))"), "False")
        self.assertEqual(get(self.on("snes/Mario.sfc")), b"a different mario")

    def test_same_game_under_another_name_is_not_offered(self):
        put(self.on("snes/smw (U).smc"), b"x")
        put(self.on("snes/gamelist.xml"), "<gameList><game><path>./smw (U).smc</path><name>Super Mario World (USA)</name></game></gameList>")
        self.assertEqual(self.brick("print(len(offer))"), "1")
        os.remove(self.on("snes/smw (U).smc"))          # the list may still name a deleted game
        self.assertEqual(self.brick("print(len(offer))"), "2")

    def test_stop_and_full_card_leave_nothing(self):
        self.brick("""
def stop(d, t): raise L.Stopped
try: L.grab(s, g['Mario.sfc'], stop)
except L.Stopped: pass
L.KEEP_FREE = 1 << 60
try: L.grab(s, g['Mario.sfc'])
except OSError as e: assert e.errno == 28
else: raise SystemExit(1)""")
        self.assertFalse(os.path.exists(self.on("snes/Mario.sfc")))
        self.assertEqual([f for _, _, fs in os.walk(self.root) for f in fs if f.endswith((".part", ".new"))], [])

    def test_busy_menu_is_told_later(self):
        put(self.t + "/bin/pidof", "#!/bin/sh\nexit 0\n")
        os.chmod(self.t + "/bin/pidof", 0o755)
        Menu.status = 500
        self.brick("L.grab(s, g['Mario.sfc'])", PATH=self.t + "/bin:" + os.environ["PATH"])
        self.assertFalse(os.path.exists(self.on("snes/gamelist.xml")))
        Menu.got, Menu.status = [], 200
        self.look()
        self.assertEqual(Menu.got[0][0], "/addgames/snes")
        Menu.got = []
        self.look()
        self.assertEqual(Menu.got, [])

    def test_keeps_favourites_without_a_menu(self):
        put(self.on("snes/gamelist.xml"), "<gameList><game><path>./Mario.sfc</path><name>MINE</name><favorite>true</favorite>"
            "<playcount>5</playcount></game><game><path>./other.sfc</path><name>Other</name></game></gameList>")
        self.env["GB_ES"] = "http://127.0.0.1:1"
        self.brick("L.grab(s, g['Mario.sfc'])")
        root = ET.parse(self.on("snes/gamelist.xml")).getroot()
        m = {n.findtext("path"): n for n in root}["./Mario.sfc"]
        self.assertEqual([m.findtext(k) for k in ("name", "favorite", "playcount", "image")], ["MINE", "true", "5", "./images/Mario-image.png"])
        self.assertEqual(len(root), 2)

    def test_server_gives_nothing_else(self):
        key = bytes.fromhex(get(self.t + "/config/key").decode())
        def ask(p): return self.ask(p, X_GB_Proof=hmac.new(key, b"GET " + p.encode(), hashlib.sha256).hexdigest())
        self.assertEqual(self.ask("/v1/list")[0], 403)
        status, listing = ask("/v1/list")
        self.assertEqual(status, 200)
        for secret in ("Evil", "evil", "knulli.conf", "link.sfc", "srm", "ports"):
            self.assertNotIn(secret, listing)
        for p in ("/v1/file/" + hashlib.sha256(b"wifi.key=SECRET").hexdigest(), "/v1/file/../../system/knulli.conf", "/../library/system/knulli.conf"):
            self.assertEqual(ask(p)[0], 404)
        for p in ("/updates/../config/key", "/updates/..%2fconfig%2fkey", "/updates/"):
            self.assertEqual(self.ask(p)[0], 403)
        self.assertEqual(self.ask("/updates/a.json", Range="bytes=4-"), (206, "456789"))

    def test_wrong_server_and_wrong_key(self):
        put(self.root + "/userdata/system/gamebrick-library.txt", f"server=http://127.0.0.1:{self.port}\nkey={'ab' * 32}\n")
        self.look(3)
        self.assertEqual(os.listdir(self.on("snes")), [])

    def test_hostile_list_from_a_paired_server(self):
        self.srv.kill(); self.srv.wait()
        key = bytes.fromhex(get(self.t + "/config/key").decode())
        bad = [("snes", "../../system/custom.sfc"), ("../system", "a.sfc"), ("ports", "a.zip"), ("snes", "a.sh"), ("snes", ".hidden"), ("snes", "gamelist.xml")]
        body = json.dumps({"games": [{"system": s, "file": f, "size": 1, "sha256": hashlib.sha256(b"x").hexdigest()} for s, f in bad]}).encode()

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                d = body if self.path == "/v1/list" else b"x"
                self.send_response(200); self.send_header("X-GB-Proof", hmac.new(key, d, hashlib.sha256).hexdigest())
                self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
        h = http.server.HTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=h.serve_forever, daemon=True).start()
        before = sorted(os.walk(self.root + "/userdata/roms"))
        self.assertEqual(self.brick("print(offer)"), "[]")
        self.look()
        h.shutdown(); h.server_close()
        self.assertEqual(sorted(os.walk(self.root + "/userdata/roms")), before)

    def test_off_without_a_card_file(self):
        os.remove(self.root + "/userdata/system/gamebrick-library.txt")
        self.look(4)


def png(n): return b"\x89PNG\r\n\x1a\n" + bytes([n]) * 400


class Page(Games):
    """The web page that adds games, with made-up public lists."""
    MARIO, PUZZLE = b"M" * 4096, b"Z" * 2048
    MARIO_CRC = f"{zlib.crc32(MARIO):08x}"

    def setUp(self):
        test = self
        self.web = {}
        lib, repo = "Nintendo - Super Nintendo Entertainment System", "Nintendo_-_Super_Nintendo_Entertainment_System"
        def rows(kind, *games): self.web[f"/lists/{kind}/{lib}.dat"] = ("clrmamepro (\n\tname \"x\"\n\tversion 1\n)\n" + "".join(
            f'\ngame (\n\t{"name" if kind == "no-intro" else "comment"} "{n}"\n{x}\trom ( crc {c} )\n)\n' for n, c, x in games)).encode()
        a, b, c = "Super Mario World (USA)", "Puzzle & Co (Europe)", "Mega Man X2 (USA)"
        for k in ("maxusers", "developer", "publisher", "esrb"):
            rows(k)
        rows("no-intro", (a, self.MARIO_CRC, ""), (b, "11111111", ""), (c, "22222222", ""))
        rows("genre", (a, self.MARIO_CRC, '\tgenre "Platform"\n'), (b, "11111111", '\tgenre "Puzzle"\n'))
        rows("maxusers", (b, "11111111", "\tusers 2\n"))
        rows("releaseyear", (a, self.MARIO_CRC, '\treleaseyear "1991"\n'))
        self.web[f"/pics/{repo}/master/Named_Snaps/{a}.png"] = png(1)
        self.web[f"/pics/{repo}/master/Named_Boxarts/{a}.png"] = b"Other name.png"
        self.web[f"/pics/{repo}/master/Named_Boxarts/Other name.png"] = png(2)
        self.web[f"/pics/{repo}/master/Named_Snaps/Puzzle _ Co (Europe).png"] = png(3)

        class Web(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                d = test.web.get(urllib.parse.unquote(self.path))
                self.send_response(200 if d else 404); self.end_headers(); self.wfile.write(d or b"")
        w = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
        threading.Thread(target=w.serve_forever, daemon=True).start()
        self.addCleanup(w.server_close); self.addCleanup(w.shutdown)
        self.more = {"LISTS": f"http://127.0.0.1:{w.server_port}/lists", "PICTURES": f"http://127.0.0.1:{w.server_port}/pics", "SETTLE": "60"}
        super().setUp()
        self.cookie = None
        self.password = get(self.t + "/config/page-password.txt").decode().strip()

    def page(self, method, path, body=b"", expect=200, header=True, **q):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = {"X-GB-Page": "1"} if header else {}
        if self.cookie:
            h["Cookie"] = self.cookie
        c.request(method, "/page" + path + "?" + urllib.parse.urlencode(q), body or None, h)
        r = c.getresponse()
        data = r.read()
        self.assertEqual(r.status, expect, data)
        if r.getheader("Set-Cookie"):
            self.assertIn("HttpOnly; SameSite=Strict", r.getheader("Set-Cookie"))
            self.cookie = r.getheader("Set-Cookie").split(";")[0]
        c.close()
        return json.loads(data) if data[:1] == b"{" else data

    def login(self): self.page("POST", "/login", self.password.encode())
    def names(self): return {n.findtext("path"): n for n in ET.parse(self.lib + "/roms/snes/gamelist.xml").getroot()}

    def test_nothing_without_the_password(self):
        self.page("POST", "/login", b"wrong-password", 401)
        for cookie in (None, "gamebrick=" + "0" * 64, "gamebrick=\u00e9", "gamebrick"):
            self.cookie = cookie and cookie.encode("latin-1").decode("latin-1")
            for m, p in ("GET", "/waiting"), ("GET", "/doubles"), ("GET", "/art"), ("POST", "/load"), ("POST", "/save"), ("POST", "/remove"), ("POST", "/add"):
                self.page(m, p, expect=401)
        self.login()
        self.page("GET", "/waiting")
        self.page("POST", "/load", self.MARIO, 403, header=False, name="a.sfc")
        self.page("GET", "/add", expect=404)
        self.assertEqual(self.ask("/")[0], 200)

    def test_known_game_is_filled_in_and_shared_at_once(self):
        self.login()
        g = self.page("POST", "/load", self.MARIO, name="smw hack name.sfc")
        self.assertEqual([g[k] for k in ("match", "title", "genre", "players", "year", "system", "image", "thumb")],
                         ["exact", "Super Mario World", "Platform", "1-2", "1991", "snes", True, True])
        self.assertIn("Yoshi", g["desc"])
        self.assertEqual(self.page("GET", "/art", id=g["id"], kind="thumb"), png(2))
        self.assertEqual(self.page("GET", "/doubles")["doubles"], {g["id"]: "Mario.sfc"})
        g.update(title="Mario & <Luigi>", desc="Fun\x01 é", players="1", system="ports", file="../evil.sh")
        self.page("POST", "/save", json.dumps(g).encode())
        self.page("POST", "/add", id=g["id"])
        n = self.names()
        self.assertEqual(n["./Mario.sfc"].findtext("playcount"), "77")
        n = n["./smw hack name.sfc"]
        self.assertEqual([n.findtext(k) for k in ("name", "desc", "players", "releasedate", "thumbnail")],
                         ["Mario & <Luigi>", "Fun é", "1", "19910101T000000", "./images/smw hack name-thumb.png"])
        self.assertTrue(os.path.exists(self.lib + "/roms/snes/gamelist.xml.before-import.bak"))
        self.assertEqual(self.page("GET", "/waiting"), {"games": []})
        # The other files are too fresh to share; this one is known to be complete
        self.assertEqual(self.brick("print(sorted(g))\nL.grab(s, g['smw hack name.sfc'])"), "['smw hack name.sfc']")
        self.assertEqual(get(self.on("snes/smw hack name.sfc")), self.MARIO)
        self.assertEqual(get(self.on("snes/images/smw hack name-thumb.png")), png(2))

    def test_zip_header_name_and_guess(self):
        self.login()
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("readme.txt", "hi"); f.writestr("in/x.smc", b"\0" * 512 + self.MARIO)
        g = self.page("POST", "/load", z.getvalue(), name="anything.zip")
        self.assertEqual((g["match"], g["title"], g["file"]), ("exact", "Super Mario World", "anything.zip"))
        g = self.page("POST", "/load", self.PUZZLE, name="puzzle and co.sfc")
        self.assertEqual([g[k] for k in ("match", "title", "genre", "players", "image", "thumb")], ["name", "Puzzle & Co", "Puzzle-Game", "1-2", True, False])
        self.assertEqual(self.page("POST", "/load", self.PUZZLE, name="mega man x2 rockman.sfc")["match"], "guess")
        g = self.page("POST", "/load", self.PUZZLE, name="mega man x3.sfc")
        self.assertEqual((g["match"], g["title"]), ("none", "mega man x3"))
        self.assertEqual(len(self.page("GET", "/waiting")["games"]), 4)

    def test_n64_byte_orders(self):
        sys.path.insert(0, os.path.dirname(SERVER)); sys.dont_write_bytecode = True
        import importer
        good = bytes([0x80, 0x37, 0x12, 0x40]) + os.urandom(4092)
        swapped = b"".join(good[i + 1:i + 2] + good[i:i + 1] for i in range(0, 4096, 2))
        little = b"".join(good[i:i + 4][::-1] for i in range(0, 4096, 4))
        for d in (good, swapped, little):
            self.assertIn(f"{zlib.crc32(good):08X}", importer.crcs(d, "n64"))

    def test_refuses_what_it_should(self):
        self.login()
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as f:
            f.writestr("a.sfc", self.MARIO); f.writestr("b.sfc", self.MARIO)
        for name, data, why in (("a.sh", b"x" * 2000, "kind of file"), ("a.sfc", b"x", "too small"), ("a.7z", b"x" * 2000, "7z"),
                                ("a.zip", b"x" * 2000, "damaged"), ("a.zip", z.getvalue(), "2 games")):
            self.assertIn(why, self.page("POST", "/load", data, 400, name=name)["error"])
        self.assertEqual(os.listdir(self.t + "/config/waiting"), [])
        for id in ("../lists", "", "0" * 32):
            self.page("POST", "/add", expect=400, id=id)
            self.page("POST", "/remove", expect=400, id=id)
        g = self.page("POST", "/load", self.MARIO, name="Mario.sfc")
        self.assertIn("different file", self.page("POST", "/add", expect=400, id=g["id"])["error"])
        self.assertEqual(get(self.lib + "/roms/snes/Mario.sfc"), b"mario" * 1000)
        self.page("POST", "/remove", id=g["id"])
        g = self.page("POST", "/load", self.MARIO, name="../../../config/..\\.x.sfc")
        self.page("POST", "/add", id=g["id"])
        self.assertIn("x.sfc", os.listdir(self.lib + "/roms/snes"))
        put(self.lib + "/roms/snes/gamelist.xml", "<gameList><broken")
        g = self.page("POST", "/load", self.MARIO, name="new.sfc")
        self.assertIn("can't be read", self.page("POST", "/add", expect=400, id=g["id"])["error"])
        self.assertEqual(get(self.lib + "/roms/snes/gamelist.xml"), b"<gameList><broken")

    def test_offline_says_so(self):
        self.login()
        self.web.clear()
        self.assertIn("internet", self.page("POST", "/load", self.MARIO, 400, name="a.sfc")["error"])


# Page borrows the set-up of Games, not its tests
for name in [n for n in dir(Games) if n.startswith("test_") and n not in vars(Page)]:
    setattr(Page, name, None)


if __name__ == "__main__":
    unittest.main()
