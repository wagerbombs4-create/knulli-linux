#!/bin/bash
# Settings are kept in /userdata/system/configs/Switchfin
export XDG_CONFIG_HOME=/userdata/system/configs
exec stdbuf -oL /usr/bin/switchfin > /userdata/system/logs/switchfin.log 2>&1
