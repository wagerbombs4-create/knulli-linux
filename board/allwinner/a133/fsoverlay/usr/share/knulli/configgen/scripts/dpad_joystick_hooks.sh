#!/bin/bash
# Handhelds without a stick: on consoles that steer with one, the D-pad acts as
# the stick while the game runs. Menu + Select switches it at any time.

read -r BOARD 2>/dev/null < /boot/boot/knulli.board
[ "$BOARD" = "trimui-brick" ] || exit 0

DIR=/tmp/trimui_inputd
FLAGS="$DIR/input_no_dpad $DIR/input_dpad_to_joystick"
AUTO=/tmp/dpad-joystick.auto

# Undo what an earlier game start turned on; leave a player's own choice alone.
if [ -f "$AUTO" ]; then
    rm -f $FLAGS "$AUTO"
fi

[ "$1" = "gameStart" ] || exit 0

case "$2" in
    n64|n64dd|dreamcast)
        if [ ! -f "$DIR/input_dpad_to_joystick" ]; then
            mkdir -p "$DIR"
            touch $FLAGS "$AUTO"
        fi
        ;;
esac

exit 0
