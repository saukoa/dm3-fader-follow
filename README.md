# DM3 Fader Follower

macOS menu bar app that mirrors faders on a Yamaha DM3 to Mix 1 (sub) in real time via the RCP protocol on port 49280.

## What it does

- **Stereo bus fader → Mix 1 bus fader** — master fader controls both tops and sub
- **Each input channel fader → that channel's Mix 1 send level** — pulling a channel down cuts its sub contribution too (Mix 1 sends are pre-fader on the DM3, so without this the sub keeps playing)
- Preserves whatever relative offset is set between each channel's fader and its Mix 1 send in the mixer's mix view
- Scene-aware — only active on configured scenes; disables automatically when any other scene is recalled

## Requirements

- macOS
- Python 3.11 via Homebrew: `brew install python@3.11`
- rumps: `/opt/homebrew/bin/python3.11 -m pip install rumps`
- Yamaha DM3 on the same network

## Setup

1. Edit `dm3-menubar.py` and set `DM3_IP` to your mixer's IP address
2. Copy `dm3-menubar.py` to `~/dm3-menubar.py`
3. Copy `com.local.dm3-fader-follow.plist` to `~/Library/LaunchAgents/`
4. Load it: `launchctl load ~/Library/LaunchAgents/com.local.dm3-fader-follow.plist`

The app auto-starts at login via the LaunchAgent.

## Menu bar

| Icon | Meaning |
|------|---------|
| `DM3 ●` | Connected and following |
| `DM3 ○` | Connected but inactive (wrong scene or disabled) |
| `DM3 ✕` | Disconnected |

Click the icon for controls:

- **Enable Following** — master on/off toggle
- **Active Scenes** — add or remove scene slot numbers that trigger following (default: B01)
- **Sub Trim** — global dB offset applied on top of per-channel offsets; +1/−1 dB buttons or type a value
- **Re-sync Now** — re-reads all fader and send levels and recomputes offsets without restarting

## Configuration

Settings are saved to `~/.dm3-follow.json`. The app writes this automatically; you don't need to edit it manually.

## How offsets work

On connect (and on each scene recall), the app reads both the fader level and the current Mix 1 send level for every channel. The difference (`send − fader`) is stored as that channel's offset. When the fader moves, the send is set to `fader + offset + trim`. This means whatever balance you've dialled in on the mixer is preserved as you ride faders.

## Troubleshooting

**Duplicate instances in dock:**
```
pkill -f dm3-menubar
launchctl kickstart -k gui/$(id -u)/com.local.dm3-fader-follow
```

**Check the log:**
```
tail -f ~/Library/Logs/dm3-fader-follow.log
```
