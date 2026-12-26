# gameBrick home server

Your own little game store at home. You add games on a web page, and each Brick shows
what's there under **Get games**. Whoever holds the Brick picks what to download.
It also hands out gameBrick updates. It runs in a standard Python container with nothing to install.

## Set up on a Synology

1. In File Station, make a shared folder `gamebrick` with these folders inside: `server`, `library`, `updates`.
   Inside `library`, make a folder `roms`.
2. Put `compose.yaml` and the `app` folder in `server`, and make an empty folder `config` next to them.
3. If you already have games in a saved card copy, copy its `roms` folder into `library`, so that you get
   `library/roms/snes` and so on. Copy only `roms`. The rest of a card copy holds your Wi-Fi password,
   and the server doesn't need it.
4. In `compose.yaml`, set the Synology's address, and the volume if yours isn't `volume1`.
   Give the Synology a fixed address in your router so that it doesn't change.
5. In Container Manager choose Project, Create, and pick the `server` folder.
6. Copy `server/config/gamebrick-library.txt` to the `system` folder on each Brick's SHARE partition.
   The file holds a secret key, so don't share it.

## Adding games

Open the server's address, such as `http://192.168.1.50:8790`, in a browser on your home network.
The password is in `server/config/page-password.txt`. To choose your own, change that file and restart the container.

Drop in a game. The page works out which game it is and fills in the name, description, shelf, players and
pictures. Check them, then press Add. The game is ready to pick on every Brick right away.

- Cartridge games work: Super Nintendo, NES, Game Boy (Color, Advance), N64, Genesis, Master System, Game Gear and
  TurboGrafx-16, as they are or in a zip.
- The names and pictures come from the public libretro lists, so the Synology needs internet for this. It sends
  them the game's name, never the game.
- You can also put files in `library/roms/<console>` yourself. They're shared a minute after they finish copying,
  with the details in that folder's `gamelist.xml`.
- To stop offering a game, delete its file from `library/roms`. Bricks that have it keep it.

## Getting games on a Brick

Open **Get games** on the home screen, pick a game and press A. It shows only games that Brick doesn't have.

- Nothing is added by itself. A Brick on Wi-Fi only looks, and shows a short notice when there's something new.
- Nothing on a Brick is ever deleted or replaced, and saves are never touched.
- A game deleted on a Brick shows up again under Get games.
- Apps under `ports`, and games kept in a folder of their own, aren't offered.

## Who can do what

Anyone with the password can add games. Bricks prove they hold the secret key, and can only read games and
pictures. Nothing here is encrypted on its way through your network, so keep it at home: don't forward port 8790
on your router, and don't reuse a password you use elsewhere.

## Firmware updates

Put the files made by `scripts/gamebrick-release` in `updates`. A Brick only installs a list signed
with gameBrick's own key, for its own model, with a higher version number.
