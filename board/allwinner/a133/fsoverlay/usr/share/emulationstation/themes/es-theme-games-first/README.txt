GAMES FIRST
A Knulli theme that puts the game before the console. Made for a 1024 x 768 screen (TrimUI Brick).

INSTALL
1. Turn the Brick off and put its SD card in your computer.
2. Open the SHARE part of the card (it has folders such as roms, system and themes).
3. Copy the "themes" and "system" folders from this download onto it. If asked, choose to merge the folders.
   This adds the theme and one shelf file (system/configs/emulationstation/collections/play nearby.xcc).
4. Eject the card, put it back and turn the Brick on.
5. Press Start, open User Interface Settings, and set Theme Set to es-theme-games-first.

TURN ON THE SHELVES
Press Start, open Game Collection Settings, and set:
- Automatic Game Collections: all games, last played, favorites, 2 players, Action, Adventure, Platform, Puzzle-Game,
  Race/Driving, Sports, Music and Dance, Role playing games. Empty shelves stay hidden.
- Custom Game Collections: play nearby
- Group Custom Collections: Never
- Sort Systems: By release year
- Start on System: recent (this may show as "last played")
- Start on Gamelist: on
- Systems Displayed: untick every console to hide them. Their games still show in All games and the other shelves.
Leave Gamelist View Style on Automatic, or the layouts won't show.
Restart the Brick. It opens on the last game played.

ADDING GAMES
Copy them into the console folders inside "roms". Games added while the Brick is off appear the next time it starts.
If you add them over Wi-Fi: Start, Game Settings, Update Gamelists, Yes. (That is Start, then A three times.)
Genre and player shelves need game details. Press Start and open Scraper to download them.

FOR KIDS
In User Interface Settings, set User Interface Mode to Kiosk once everything is set up. It hides the settings menus.
Knulli shows you the unlock code as you turn it on. The shelves are not an age filter: All games shows everything on
the card, so only copy over games you're happy with.

PLAYING WITH SOMEONE NEARBY
"Play together" is for two players on one device. "Play nearby" is for two devices on the same Wi-Fi.
Netplay is off until you turn it on. First, keep it to nearby devices. Open system/knulli.conf on the SHARE part of the
card in a text editor and add these two lines at the end:
  global.netplay_public_announce=0
  global.netplay.lobby=http://127.0.0.1:1234/systems
Then on the Brick: Start, Game Settings, Netplay Settings, Enable Netplay. Do this on both devices.
- To host: hold A on a game, choose Start a Netplay Game, then Host. Leave "Publicly announce game" off.
- To join: press X on the shelves screen and pick the game.
Both devices need the same game file. Play nearby leaves out Game Boy, Game Boy Color and Game Boy Advance,
because their standard emulators don't support it.

ARTWORK
The theme shows whatever artwork your games have. To download it, connect to Wi-Fi, press Start and open Scraper.
Fan art looks best full screen. Without it, the theme uses the screenshot, then the cover.
Games with no artwork show their name instead.

THE "STARTING" SCREEN
The theme has a matching screen for when a game launches (gamesplash.xml). Knulli on handhelds hides its menu
at that moment by default, and has no menu option to change it, so you probably won't see it for now.

BUTTONS
Left and right pick a game. A plays it. B opens the shelves. Start opens settings.

MAKE IT YOURS
- Logo: replace art/logo.png (a square or tall PNG with a clear background).
- Name under the logo: change "gameBrick" in splash.xml.
- Colors: the six-digit codes at the top of theme.xml. Change the same codes in splash.xml and gamesplash.xml.

GO BACK
Pick your old theme in Theme Set. To remove this one, delete its folder. Your games and saves aren't touched.

The font is Bricolage Grotesque, under the SIL Open Font License (fonts/OFL.txt).
