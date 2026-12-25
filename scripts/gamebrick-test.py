#!/usr/bin/env python3
"""Tests for gamebrick-update, gamebrick-library and the home server, on small made-up files.
Needs openssl and xdelta3. Nothing outside a temporary folder is touched."""
import hashlib, hmac, http.client, http.server, json, os, random, shutil, signal, socket, subprocess, sys, tempfile, threading, time, unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = HERE + "/board/allwinner/a133/fsoverlay/usr/bin"
SERVER = HERE + "/gamebrick-server/server.py"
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

    @staticmethod
    def free():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def start(self):
        os.makedirs(self.t + "/config", exist_ok=True); os.makedirs(self.t + "/updates", exist_ok=True)
        put(self.t + "/updates/a.json", "0123456789")
        env = {**os.environ, "LIBRARY": self.lib, "UPDATES": self.t + "/updates", "CONFIG": self.t + "/config", "SETTLE": "0",
               "PORT": str(self.port), "ADDRESS": f"http://127.0.0.1:{self.port}"}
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

    def sync(self, code=0):
        r = subprocess.run([sys.executable, BIN + "/gamebrick-library"], env=self.env, capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (code, ""), r.stdout)
        return r.stdout

    def on(self, rel): return self.root + "/userdata/roms/" + rel

    def ask(self, path, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, body

    def test_adds_games_and_tells_the_menu(self):
        self.assertIn("2 new games", self.sync())
        self.assertEqual(get(self.on("snes/Mario.sfc")), b"mario" * 1000)
        self.assertEqual(get(self.on("snes/Pokémon & co.zip")), b"p" * 999)
        self.assertEqual(sorted(os.listdir(self.on("snes"))), sorted(["Mario.sfc", "Pokémon & co.zip", "images"]))
        self.assertEqual(os.listdir(self.on("ports")), [])
        self.assertEqual(get(self.root + "/userdata/saves/snes/Mario.srm"), b"my save")
        path, body = Menu.got[0]
        self.assertEqual(path, "/addgames/snes")
        g = {n.findtext("path"): n for n in ET.fromstring(body)}["./Mario.sfc"]
        self.assertEqual((g.findtext("name"), g.findtext("desc"), g.findtext("image"), g.findtext("playcount")),
                         ("Super Mario World", "Jump & run", "./images/Mario-image.png", None))
        self.assertEqual(self.sync(), "")

    def test_updates_only_its_own_and_never_deletes(self):
        put(self.on("snes/Mario.sfc"), b"a different mario")
        self.sync()
        self.assertEqual(get(self.on("snes/Mario.sfc")), b"a different mario")
        self.rom("snes", "Pokémon & co.zip", b"newer")
        self.sync()
        self.assertEqual(get(self.on("snes/Pokémon & co.zip")), b"newer")
        os.remove(self.lib + "/roms/snes/Pokémon & co.zip")
        self.sync()
        self.assertEqual(get(self.on("snes/Pokémon & co.zip")), b"newer")

    def test_deleted_on_the_brick_stays_deleted(self):
        self.sync()
        os.remove(self.on("snes/Mario.sfc"))
        self.sync()
        self.assertFalse(os.path.exists(self.on("snes/Mario.sfc")))

    def test_keeps_favourites_without_a_menu(self):
        put(self.on("snes/gamelist.xml"), "<gameList><game><path>./Mario.sfc</path><name>MINE</name><favorite>true</favorite>"
            "<playcount>5</playcount></game><game><path>./other.sfc</path><name>Other</name></game></gameList>")
        self.env["GB_ES"] = "http://127.0.0.1:1"
        self.sync()
        root = ET.parse(self.on("snes/gamelist.xml")).getroot()
        g = {n.findtext("path"): n for n in root}
        m = g["./Mario.sfc"]
        self.assertEqual([m.findtext(k) for k in ("name", "favorite", "playcount", "image")], ["MINE", "true", "5", "./images/Mario-image.png"])
        self.assertEqual(len(root), 3)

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
        self.sync(3)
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
        self.sync()
        h.shutdown(); h.server_close()
        self.assertEqual(sorted(os.walk(self.root + "/userdata/roms")), before)

    def test_off_without_a_card_file(self):
        os.remove(self.root + "/userdata/system/gamebrick-library.txt")
        self.sync(4)


if __name__ == "__main__":
    unittest.main()
