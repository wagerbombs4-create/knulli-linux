#!/bin/bash
# Settings are kept in /userdata/system/configs/Switchfin
export XDG_CONFIG_HOME=/userdata/system/configs

# The Jellyfin address comes from jellyfin-server.txt at the top of the SHARE partition.
python3 - /userdata/jellyfin-server.txt "$XDG_CONFIG_HOME/Switchfin/config.json" <<'PY'
import json, os, re, sys

txt, cfg = sys.argv[1:]
conf = {}
if os.path.exists(cfg):
    with open(cfg, encoding="utf-8") as f:
        conf = json.load(f)
servers = conf.get("servers") or []

if not os.path.exists(txt):
    known = next((s["urls"][0] for s in servers if s.get("urls")), "")
    with open(txt, "w", newline="\r\n") as f:
        f.write("# Jellyfin server address, for example http://192.168.1.50:8096\n" + known + "\n")

raw = open(txt, "rb").read()
text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
lines = [l.strip() for l in text.splitlines()]
url = next((l for l in lines if l and not l.startswith("#")), "").rstrip("/")
if url and not re.match(r"https?://", url, re.I):
    url = "http://" + url + ("" if re.search(r":\d+$", url) else ":8096")

# A new address replaces the old one. Switchfin looks up the empty id itself,
# and stays signed in if it turns out to be the same server.
if url and not any(url in s.get("urls", []) for s in servers):
    conf["servers"] = [{"id": "", "name": "", "urls": [url]}]
    os.makedirs(os.path.dirname(cfg), exist_ok=True)
    with open(cfg + ".tmp", "w", encoding="utf-8") as f:
        json.dump(conf, f, indent=2)
    os.replace(cfg + ".tmp", cfg)
PY

exec stdbuf -oL /usr/bin/switchfin > /userdata/system/logs/switchfin.log 2>&1
