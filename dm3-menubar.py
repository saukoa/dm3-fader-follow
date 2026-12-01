#!/opt/homebrew/bin/python3.11
"""
DM3 Fader Follower — Menu Bar App
Replaces dm3-fader-follow.py daemon. Runs the follower in a background
thread and exposes controls via a macOS menu bar icon.
"""

import rumps
import socket
import threading
import time
import json
import os
import logging

# ── Config ──────────────────────────────────────────────────────────────────

CONFIG_PATH = os.path.expanduser('~/.dm3-follow.json')
LOG_PATH    = os.path.expanduser('~/Library/Logs/dm3-fader-follow.log')

DM3_IP   = '192.168.4.202'
DM3_PORT = 49280
INCH_COUNT      = 16
MIX_INDEX       = 0
RECONNECT_DELAY = 5

STEREO_SRC = 'MIXER:Current/St/Fader/Level'
STEREO_DST = 'MIXER:Current/Mix/Fader/Level'
INCH_SRC   = 'MIXER:Current/InCh/Fader/Level'
INCH_DST   = 'MIXER:Current/InCh/ToMix/Level'

DEFAULT_CONFIG = {
    'enabled': True,
    'active_scenes': [1],
    'trim_offset': 0,       # dB × 100
    'scene_names': {'1': 'Desktop'},
}

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format='%(asctime)s  %(levelname)s  %(message)s',
)
log = logging.getLogger('dm3-follow')


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
            # Back-fill any keys added after first save
            for k, v in DEFAULT_CONFIG.items():
                cfg.setdefault(k, v)
            return cfg
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg):
    with open(CONFIG_PATH, 'w') as f:
        json.dump(cfg, f, indent=2)


def clamp(value, lo=-32768, hi=1000):
    return max(lo, min(hi, value))


# ── App ─────────────────────────────────────────────────────────────────────

class DM3App(rumps.App):

    def __init__(self):
        # Must be set before NSApplication.sharedApplication() is called (in super().__init__)
        import AppKit
        AppKit.NSBundle.mainBundle().infoDictionary()['LSUIElement'] = '1'

        self.cfg  = load_config()
        self._lock = threading.Lock()

        # Live state updated by background thread
        self._connected     = False
        self._current_scene = None          # int or None
        self._sock          = None
        self._resync        = threading.Event()

        super().__init__(
            'DM3',
            menu=self._build_menu(),
            quit_button=None,
        )

        # Keep references to items we update dynamically
        self._status_item        = self.menu['_status']
        self._enable_item        = self.menu['_enable']
        self._trim_item          = self.menu['_trim_label']
        self._login_item         = self.menu['_launch_at_login']

        # Per-channel offsets (send − fader), computed at each sync.
        # Preserves whatever relative level the user has dialled in on the mixer.
        # Keyed by channel index (int) for InCh, 'stereo' for the stereo bus.
        self._offsets = {}

        self._rebuild_scene_menu()
        self._refresh_ui()

        t = threading.Thread(target=self._run_follower, daemon=True)
        t.start()

        rumps.Timer(self._tick, 1).start()

    # ── Menu construction ────────────────────────────────────────────────────

    def _build_menu(self):
        return [
            rumps.MenuItem('_status'),
            None,
            rumps.MenuItem('_enable', callback=self.toggle_enable),
            None,
            {'Active Scenes': [
                rumps.MenuItem('Add Scene…',    callback=self.add_scene),
                rumps.MenuItem('Remove Scene…', callback=self.remove_scene),
            ]},
            None,
            rumps.MenuItem('_trim_label'),
            rumps.MenuItem('Sub +1 dB', callback=self.trim_up),
            rumps.MenuItem('Sub −1 dB', callback=self.trim_down),
            rumps.MenuItem('Set Trim…', callback=self.set_trim),
            None,
            rumps.MenuItem('Re-sync Now', callback=self.resync_now),
            None,
            rumps.MenuItem('_launch_at_login', callback=self.toggle_launch_at_login),
            None,
            rumps.MenuItem('Quit', callback=rumps.quit_application),
        ]

    def _rebuild_scene_menu(self):
        scenes_menu = self.menu['Active Scenes']
        # Remove existing scene items (keep Add/Remove at the end)
        for key in list(scenes_menu.keys()):
            if key not in ('Add Scene…', 'Remove Scene…'):
                del scenes_menu[key]

        for slot in sorted(self.cfg['active_scenes']):
            name = self.cfg['scene_names'].get(str(slot), f'B{slot:02d}')
            label = f'B{slot:02d} — {name}'
            item = rumps.MenuItem(label)
            item.state = 1  # all configured scenes are "active" (checked)
            scenes_menu.insert_before('Add Scene…', item)

        if self.cfg['active_scenes']:
            scenes_menu.insert_before('Add Scene…', None)

    # ── UI refresh ───────────────────────────────────────────────────────────

    def _tick(self, _):
        self._refresh_ui()

    def _refresh_ui(self):
        with self._lock:
            connected     = self._connected
            current_scene = self._current_scene

        following = (
            self.cfg['enabled']
            and connected
            and current_scene in self.cfg['active_scenes']
        )

        # Menu bar title
        if not connected:
            self.title = 'DM3 ✕'
        elif following:
            self.title = 'DM3 ●'
        else:
            self.title = 'DM3 ○'

        # Status line
        if not connected:
            status = '🔴  Disconnected'
        else:
            if current_scene is not None:
                name = self.cfg['scene_names'].get(str(current_scene), f'B{current_scene:02d}')
                scene_str = f'Scene B{current_scene:02d} · {name}'
            else:
                scene_str = 'Scene unknown'

            if not self.cfg['enabled']:
                status = f'⚪  {scene_str} · Disabled'
            elif following:
                status = f'🟢  {scene_str} · Following'
            else:
                status = f'⚪  {scene_str} · Inactive'

        self._status_item.title = status

        # Enable toggle
        self._enable_item.title = 'Enable Following'
        self._enable_item.state = 1 if self.cfg['enabled'] else 0

        # Trim label
        db = self.cfg['trim_offset'] / 100
        self._trim_item.title = f'Sub Trim: {db:+.1f} dB'

        # Launch at login
        self._login_item.title = 'Launch at Login'
        self._login_item.state = 1 if self._login_enabled() else 0

    # ── Callbacks ────────────────────────────────────────────────────────────

    def toggle_enable(self, _):
        self.cfg['enabled'] = not self.cfg['enabled']
        save_config(self.cfg)
        self._refresh_ui()

    def trim_up(self, _):
        self.cfg['trim_offset'] = min(1000, self.cfg['trim_offset'] + 100)
        save_config(self.cfg)
        self._refresh_ui()

    def trim_down(self, _):
        self.cfg['trim_offset'] = max(-3200, self.cfg['trim_offset'] - 100)
        save_config(self.cfg)
        self._refresh_ui()

    def set_trim(self, _):
        current_db = self.cfg['trim_offset'] / 100
        w = rumps.Window(
            message='Enter trim offset in dB (e.g. −3.0 means sub runs 3 dB lower):',
            title='Set Sub Trim',
            default_text=f'{current_db:.1f}',
            ok='Set',
            cancel='Cancel',
            dimensions=(220, 24),
        )
        r = w.run()
        if r.clicked:
            try:
                val = float(r.text.replace('−', '-'))
                self.cfg['trim_offset'] = int(round(val * 100))
                save_config(self.cfg)
                self._refresh_ui()
            except ValueError:
                rumps.alert('Invalid value', f'"{r.text}" is not a number.')

    # ── Launch at login ──────────────────────────────────────────────────────

    @staticmethod
    def _launchagent_path():
        return os.path.expanduser('~/Library/LaunchAgents/com.local.dm3-fader-follow.plist')

    @staticmethod
    def _launchagent_source():
        # When running as a .app bundle, the plist is in Resources.
        # Fall back to the script directory for dev runs.
        bundle = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        resources = os.path.join(bundle, 'Resources', 'com.local.dm3-fader-follow.plist')
        if os.path.exists(resources):
            return resources
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'com.local.dm3-fader-follow.plist')

    def _login_enabled(self):
        return os.path.exists(self._launchagent_path())

    def toggle_launch_at_login(self, _):
        if self._login_enabled():
            os.system(f'launchctl unload "{self._launchagent_path()}" 2>/dev/null')
            try:
                os.remove(self._launchagent_path())
            except OSError:
                pass
        else:
            src = self._launchagent_source()
            if not os.path.exists(src):
                rumps.alert('Not found', 'LaunchAgent plist not found in app bundle.')
                return
            import shutil
            os.makedirs(os.path.dirname(self._launchagent_path()), exist_ok=True)
            shutil.copy(src, self._launchagent_path())
            os.system(f'launchctl load "{self._launchagent_path()}"')
        self._refresh_ui()

    def add_scene(self, _):
        w = rumps.Window(
            message='Scene slot number to follow (e.g. 2 for B02):',
            title='Add Scene',
            default_text='',
            ok='Add',
            cancel='Cancel',
            dimensions=(100, 24),
        )
        r = w.run()
        if not r.clicked:
            return
        try:
            slot = int(r.text.strip())
        except ValueError:
            rumps.alert('Invalid slot', f'"{r.text}" is not a number.')
            return

        # Ask for a name
        w2 = rumps.Window(
            message=f'Name for scene B{slot:02d} (optional):',
            title='Scene Name',
            default_text=f'Scene {slot}',
            ok='OK',
            cancel='Skip',
            dimensions=(220, 24),
        )
        r2 = w2.run()
        name = r2.text.strip() if r2.clicked and r2.text.strip() else f'Scene {slot}'

        if slot not in self.cfg['active_scenes']:
            self.cfg['active_scenes'].append(slot)
        self.cfg['scene_names'][str(slot)] = name
        save_config(self.cfg)
        self._rebuild_scene_menu()
        self._refresh_ui()

    def remove_scene(self, _):
        if not self.cfg['active_scenes']:
            rumps.alert('No scenes', 'No scenes configured.')
            return
        options = ', '.join(
            f"B{s:02d}" for s in sorted(self.cfg['active_scenes'])
        )
        w = rumps.Window(
            message=f'Slot number to remove ({options}):',
            title='Remove Scene',
            default_text='',
            ok='Remove',
            cancel='Cancel',
            dimensions=(100, 24),
        )
        r = w.run()
        if not r.clicked:
            return
        try:
            slot = int(r.text.strip())
        except ValueError:
            rumps.alert('Invalid slot', f'"{r.text}" is not a number.')
            return
        if slot in self.cfg['active_scenes']:
            self.cfg['active_scenes'].remove(slot)
            self.cfg['scene_names'].pop(str(slot), None)
            save_config(self.cfg)
            self._rebuild_scene_menu()
            self._refresh_ui()
        else:
            rumps.alert('Not found', f'B{slot:02d} is not in the active scene list.')

    def resync_now(self, _):
        self._resync.set()

    # ── Follower background thread ────────────────────────────────────────────

    def _run_follower(self):
        while True:
            sock = None
            try:
                log.info(f'Connecting to {DM3_IP}:{DM3_PORT}…')
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPALIVE, 10)
                sock.settimeout(10)
                sock.connect((DM3_IP, DM3_PORT))
                sock.settimeout(None)
                with self._lock:
                    self._connected = True
                    self._sock = sock
                    # Assume active scene on connect — same as original daemon.
                    # Scene NOTIFYs will correct this if a different scene is loaded.
                    if self._current_scene is None and self.cfg['active_scenes']:
                        self._current_scene = self.cfg['active_scenes'][0]
                log.info('Connected. Syncing…')
                self._sync_all(sock)

                buf = b''
                while True:
                    if self._resync.is_set():
                        self._resync.clear()
                        log.info('Re-sync requested.')
                        self._sync_all(sock)

                    sock.settimeout(0.5)
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        continue
                    finally:
                        sock.settimeout(None)

                    if not chunk:
                        raise ConnectionResetError('DM3 closed connection')
                    buf += chunk
                    while b'\n' in buf:
                        line, buf = buf.split(b'\n', 1)
                        self._process(sock, line.decode('ascii', errors='replace').strip())

            except (OSError, ConnectionResetError, socket.timeout) as e:
                log.warning(f'Connection lost: {e}. Retrying in {RECONNECT_DELAY}s…')
                with self._lock:
                    self._connected = False
                    self._sock = None
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass
                time.sleep(RECONNECT_DELAY)

    def _is_following(self):
        with self._lock:
            scene = self._current_scene
        return self.cfg['enabled'] and scene in self.cfg['active_scenes']

    def _sync_all(self, sock):
        """
        Read each fader and its current Mix 1 send level.
        Store send−fader as the per-channel offset so the natural relationship
        the user has set on the mixer is preserved when faders move.
        Then push sends to fader + stored_offset + trim so everything is
        consistent with the current trim setting.
        """
        sock.settimeout(2)
        try:
            stereo_fader = self._get_level(sock, f'{STEREO_SRC} 0 0')
            stereo_send  = self._get_level(sock, f'{STEREO_DST} 0 {MIX_INDEX}')
            if stereo_fader is not None and stereo_send is not None:
                self._offsets['stereo'] = stereo_send - stereo_fader
                log.info(f'sync  Stereo offset: {self._offsets["stereo"] / 100:+.2f} dB')
            if stereo_fader is not None and self._is_following():
                target = clamp(stereo_fader + self._offsets.get('stereo', 0) + self.cfg['trim_offset'])
                sock.sendall(f'set {STEREO_DST} 0 {MIX_INDEX} {target}\n'.encode('ascii'))

            for ch in range(INCH_COUNT):
                fader = self._get_level(sock, f'{INCH_SRC} {ch} 0')
                send  = self._get_level(sock, f'{INCH_DST} {ch} {MIX_INDEX}')
                if fader is not None and send is not None:
                    self._offsets[ch] = send - fader
                if fader is not None and self._is_following():
                    target = clamp(fader + self._offsets.get(ch, 0) + self.cfg['trim_offset'])
                    sock.sendall(f'set {INCH_DST} {ch} {MIX_INDEX} {target}\n'.encode('ascii'))
        finally:
            sock.settimeout(None)

    def _get_level(self, sock, addr):
        """Send a get command and return the integer value, or None on failure."""
        sock.sendall(f'get {addr}\n'.encode('ascii'))
        resp = b''
        try:
            while b'\n' not in resp:
                resp += sock.recv(4096)
        except socket.timeout:
            return None
        line = resp.split(b'\n')[0].decode('ascii', errors='replace').strip()
        parts = line.split()
        if not parts or parts[0] != 'OK' or len(parts) < 5:
            return None
        try:
            return int(parts[-1])
        except ValueError:
            return None

    def _process(self, sock, line):
        # Scene recall
        if line.startswith('NOTIFY ssupdate_ex scene_b '):
            parts = line.split()
            try:
                slot = int(parts[3])
            except (IndexError, ValueError):
                return
            with self._lock:
                self._current_scene = slot
            name = self.cfg['scene_names'].get(str(slot), f'B{slot:02d}')
            if slot in self.cfg['active_scenes']:
                log.info(f'Scene B{slot:02d} ({name}) recalled — following.')
                if self.cfg['enabled']:
                    self._sync_all(sock)
            else:
                log.info(f'Scene B{slot:02d} recalled — not in active scenes, inactive.')
            return

        if not self._is_following():
            return

        if not line.startswith('NOTIFY set '):
            return
        parts = line.split()
        if len(parts) < 6:
            return
        base = parts[2]
        try:
            idx1  = int(parts[3])
            value = int(parts[5])
        except ValueError:
            return

        if base == STEREO_SRC:
            offset = self._offsets.get('stereo', 0)
            target = clamp(value + offset + self.cfg['trim_offset'])
            sock.sendall(f'set {STEREO_DST} 0 {MIX_INDEX} {target}\n'.encode('ascii'))

        elif base == INCH_SRC and 0 <= idx1 < INCH_COUNT:
            offset = self._offsets.get(idx1, 0)
            target = clamp(value + offset + self.cfg['trim_offset'])
            sock.sendall(f'set {INCH_DST} {idx1} {MIX_INDEX} {target}\n'.encode('ascii'))


if __name__ == '__main__':
    DM3App().run()
