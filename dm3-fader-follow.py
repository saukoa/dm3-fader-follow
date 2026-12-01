#!/opt/homebrew/bin/python3.11
"""
DM3 Fader Follower
Mirrors faders to Mix 1 (sub) via Yamaha RCP on port 49280:
  - Stereo bus fader  →  Mix 1 bus fader
  - Each InCh fader   →  that channel's Mix 1 send level

Only active on the Desktop scene (slot 1). Disables automatically
when any other scene is recalled; re-enables and re-syncs on return.
"""

import socket
import time
import logging
import sys

DM3_IP   = '192.168.4.202'
DM3_PORT = 49280

DESKTOP_SCENE = 1   # Scene slot number for "Desktop"
INCH_COUNT    = 16  # DM3 has 16 mono InCh
MIX_INDEX     = 0   # 0 = Mix 1

# Trim offset in dB×100 applied to all targets (e.g. -300 = sub 3dB lower)
TRIM_OFFSET = 0

RECONNECT_DELAY = 5

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s  %(levelname)s  %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger('dm3-follow')

STEREO_SRC = 'MIXER:Current/St/Fader/Level'
STEREO_DST = 'MIXER:Current/Mix/Fader/Level'
INCH_SRC   = 'MIXER:Current/InCh/Fader/Level'
INCH_DST   = 'MIXER:Current/InCh/ToMix/Level'


def clamp(value, lo=-32768, hi=1000):
    return max(lo, min(hi, value))


def sync_all(sock):
    sock.settimeout(2)
    try:
        _sync_one(sock,
                  f'get {STEREO_SRC} 0 0\n',
                  lambda v: f'set {STEREO_DST} 0 {MIX_INDEX} {clamp(v + TRIM_OFFSET)}\n',
                  'Stereo')
        for ch in range(INCH_COUNT):
            _sync_one(sock,
                      f'get {INCH_SRC} {ch} 0\n',
                      lambda v, ch=ch: f'set {INCH_DST} {ch} {MIX_INDEX} {clamp(v + TRIM_OFFSET)}\n',
                      f'Ch{ch + 1}')
    finally:
        sock.settimeout(None)


def _sync_one(sock, get_cmd, make_set_cmd, label):
    sock.sendall(get_cmd.encode('ascii'))
    resp = b''
    try:
        while b'\n' not in resp:
            resp += sock.recv(4096)
    except socket.timeout:
        log.warning(f'No response syncing {label}')
        return
    line = resp.split(b'\n')[0].decode('ascii', errors='replace').strip()
    parts = line.split()
    if parts[0] != 'OK' or len(parts) < 5:
        return
    try:
        value = int(parts[-1])
    except ValueError:
        return
    sock.sendall(make_set_cmd(value).encode('ascii'))
    log.info(f'sync  {label}: {value / 100:+.2f} dB  →  {clamp(value + TRIM_OFFSET) / 100:+.2f} dB')


def process_line(sock, line, state):
    # Scene recall: NOTIFY ssupdate_ex scene_b <slot>
    if line.startswith('NOTIFY ssupdate_ex scene_b '):
        parts = line.split()
        try:
            scene_num = int(parts[3])
        except (IndexError, ValueError):
            return
        if scene_num == DESKTOP_SCENE:
            log.info(f'Scene {scene_num} (Desktop) recalled — follower active.')
            state['active'] = True
            sync_all(sock)
        else:
            log.info(f'Scene {scene_num} recalled — follower inactive.')
            state['active'] = False
        return

    if not state['active']:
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

    target_value = clamp(value + TRIM_OFFSET)

    if base == STEREO_SRC:
        sock.sendall(f'set {STEREO_DST} 0 {MIX_INDEX} {target_value}\n'.encode('ascii'))
        log.info(f'Stereo {value / 100:+.2f} dB  →  Mix1 bus {target_value / 100:+.2f} dB')

    elif base == INCH_SRC and 0 <= idx1 < INCH_COUNT:
        sock.sendall(f'set {INCH_DST} {idx1} {MIX_INDEX} {target_value}\n'.encode('ascii'))
        log.info(f'Ch{idx1 + 1} {value / 100:+.2f} dB  →  Mix1 send {target_value / 100:+.2f} dB')


def run():
    while True:
        sock = None
        try:
            log.info(f'Connecting to {DM3_IP}:{DM3_PORT}...')
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(10)
            sock.connect((DM3_IP, DM3_PORT))
            sock.settimeout(None)
            log.info('Connected. Syncing all faders...')
            # Assume Desktop on connect since that is the only scene using this rig
            state = {'active': True}
            sync_all(sock)
            log.info('Sync complete. Listening...')

            buf = b''
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionResetError('DM3 closed connection')
                buf += chunk
                while b'\n' in buf:
                    line, buf = buf.split(b'\n', 1)
                    process_line(sock, line.decode('ascii', errors='replace').strip(), state)

        except (OSError, ConnectionResetError, socket.timeout) as e:
            log.warning(f'Connection lost: {e}. Retrying in {RECONNECT_DELAY}s...')
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass
            time.sleep(RECONNECT_DELAY)


if __name__ == '__main__':
    run()
