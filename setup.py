from setuptools import setup

APP = ['dm3-menubar.py']

DATA_FILES = [('', ['com.local.dm3-fader-follow.plist'])]

OPTIONS = {
    'argv_emulation': False,
    'packages': ['rumps'],
    'plist': {
        'LSUIElement': True,
        'CFBundleName': 'DM3 Fader Follow',
        'CFBundleDisplayName': 'DM3 Fader Follow',
        'CFBundleIdentifier': 'com.local.dm3-fader-follow',
        'CFBundleVersion': '1.0.0',
        'CFBundleShortVersionString': '1.0.0',
        'NSHighResolutionCapable': True,
    },
}

setup(
    name='DM3 Fader Follow',
    app=APP,
    data_files=DATA_FILES,
    options={'py2app': OPTIONS},
    setup_requires=['py2app'],
)
