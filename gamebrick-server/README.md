# gameBrick home server

Hands new games and gameBrick updates to every Brick on your home Wi-Fi.
It is one small Python file in a standard container, and it can only read your games.

## Set up on a Synology

1. In File Station, make a shared folder `gamebrick` with these folders inside: `server`, `library`, `updates`.
2. Put `compose.yaml` and `server.py` in `server`, and make an empty folder `config` next to them.
3. Copy the `roms` folder of your saved card copy into `library`, so that you get `library/roms/snes` and so on.
   Copy only `roms`. The rest of a card copy holds your Wi-Fi password, and the server doesn't need it.
4. In `compose.yaml`, set the Synology's address, and the volume if yours isn't `volume1`.
   Give the Synology a fixed address in your router so that it doesn't change.
5. In Container Manager choose Project, Create, and pick the `server` folder.
6. Copy `server/config/gamebrick-library.txt` to the `system` folder on each Brick's SHARE partition.
   The file holds a secret key, so don't share it.

Don't forward port 8790 on your router. Bricks sync while they're at home.

## Adding games

Put a game in `library/roms/<console>`. Bricks pick it up within half an hour of being on Wi-Fi.
Files are shared a minute after they finish copying. The names, descriptions and pictures come from
the `gamelist.xml` in the same folder, which the game importer writes.

- Nothing is ever deleted from a Brick, and saves are never touched.
- A game you put on a Brick another way is left alone.
- A game deleted on a Brick stays deleted there.
- Apps under `ports`, and games kept in a folder of their own, aren't synced.

## Firmware updates

Put the files made by `scripts/gamebrick-release` in `updates`. A Brick only installs a list signed
with gameBrick's own key, for its own model, with a higher version number.
