#!/usr/bin/env python3
"""Build the Cider helper, icons, panel and an importable Alfred workflow using macOS tools."""
import json
import pathlib
import plistlib
import shutil
import subprocess
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'src'))
from panel import UI  # noqa: E402

workflow = ROOT / 'workflow'
shutil.rmtree(workflow, ignore_errors=True)
(workflow / 'Cider.alfredui').mkdir(parents=True)

subprocess.run(['xcrun', 'swift', str(ROOT / 'src/icons.swift'), str(workflow)], check=True)
subprocess.run(['xcrun', 'clang', '-arch', 'arm64', '-arch', 'x86_64',
                '-mmacosx-version-min=12.0', '-fobjc-arc', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                '-O2', '-framework', 'Foundation', str(ROOT / 'src/cider.m'), '-o', str(workflow / 'cider')], check=True)
subprocess.run(['codesign', '--force', '--sign', '-', str(workflow / 'cider')], check=True)
(workflow / 'Cider.alfredui/ui.json').write_text(json.dumps(UI, indent=2, ensure_ascii=False) + '\n')


def obj(uid, kind, version, config):
    return dict(uid=uid, type='alfred.workflow.' + kind, version=version, config=config)


def link(destination, modifiers=0, output=None):
    connection = dict(destinationuid=destination, modifiers=modifiers, modifiersubtext='', vitoclose=False)
    if output:
        connection['sourceoutputuid'] = output
    return connection


def hotkey(uid):
    return obj(uid, 'trigger.hotkey', 2, dict(action=0, argument=0, focusedappvariable=False, focusedappvariablename='',
                                               hotkey=0, hotmod=0, hotstring='', leftcursor=False, modsmode=0,
                                               relatedAppsMode=0))


def argument(uid, value):
    return obj(uid, 'utility.argument', 1, dict(argument=value, passthroughargument=False, variables={}))


CMD, ALT, CTRL = 1 << 20, 1 << 19, 1 << 18
HOTKEYS = [('PLAYPAUSE', 'playpause', 'Play/Pause'), ('NEXT', 'next', 'Next Track'),
           ('PREVIOUS', 'previous', 'Previous Track'), ('PLAYER', 'lyrics', 'Open Player')]
README = '''Control Cider, the Apple Music client, from Alfred.

**Setup:** In Cider open Settings → Connectivity → Manage External Application Access, create a token and paste it into this workflow's configuration. If you turned off "Require API Tokens" in Cider, leave the field empty.

**Use:** Type `cider` to see the current track and every command. ↩ on the track opens the player panel (lyrics, queue, details). ⌘↩ plays or pauses.

- `cider vol 40`, `cider vol +10` — set the volume
- `cider seek 1:30`, `cider seek +15` — jump within the track
- `cider queue` — list the queue: ↩ play, ⌘↩ remove, ⌥↩ move up, ⌃↩ move down
- `cider lyrics` — synced lyrics: ↩ jump to a line, ⌘C copy it

Assign the optional hotkeys on the canvas for Play/Pause, Next, Previous and the player panel. The player panel needs Alfred 6.'''

info = dict(
    name='Cider', bundleid='local.harshal.cider', version='1.0.0', createdby='Harshal Ranjhani',
    description='Control Cider: play, skip, volume, seek, queue, synced lyrics and a now-playing panel.',
    disabled=False, webaddress='https://harshalranjhani.in', readme=README,
    objects=[
        obj('CIDER-FILTER', 'input.scriptfilter', 3, dict(
            keyword='cider', title='Cider', subtext='Now playing and playback controls',
            argumenttype=1, withspace=True, argumenttrimmode=0, argumenttreatemptyqueryasnil=False,
            alfredfiltersresults=False, alfredfiltersresultsmatchmode=0,
            script='./cider filter "$1"', scriptargtype=1, scriptfile='', type=0,
            escaping=0, queuemode=2, queuedelaymode=0, queuedelaycustom=0,
            queuedelayimmediatelyinitially=True, runningsubtext='Asking Cider…')),
        obj('CIDER-ROUTE', 'utility.conditional', 1, dict(conditions=[dict(
            inputstring='{var:route}', matchcasesensitive=False, matchmode=0, matchstring='panel',
            outputlabel='Player panel', uid='CIDER-ROUTE-PANEL')], elselabel='Run action', hideelse=False)),
        obj('CIDER-RUN', 'action.script', 2, dict(
            script='./cider run "$1"', scriptargtype=1, scriptfile='', type=0, escaping=0, concurrently=True)),
        obj('CIDER-NOTIFY', 'output.notification', 1, dict(
            title='Cider', text='{query}', onlyshowifquerypopulated=True, removeextension=False, lastpathcomponent=False)),
        obj('CIDER-PANEL', 'userinterface.alfredui', 1, dict(launchmode=0, path='Cider.alfredui', stackview=False)),
        obj('CIDER-TRIGGER', 'trigger.external', 1, dict(availableviaurlhandler=True, triggerid='player')),
        *[hotkey(f'CIDER-HOTKEY-{key}') for key, _, _ in HOTKEYS],
        *[argument(f'CIDER-ARG-{key}', value) for key, value, _ in HOTKEYS],
    ],
    connections={
        'CIDER-FILTER': [link('CIDER-ROUTE', m) for m in (0, CMD, ALT, CTRL)],
        'CIDER-ROUTE': [link('CIDER-PANEL', output='CIDER-ROUTE-PANEL'), link('CIDER-RUN')],
        'CIDER-RUN': [link('CIDER-NOTIFY')],
        'CIDER-TRIGGER': [link('CIDER-PANEL')],
        **{f'CIDER-HOTKEY-{key}': [link(f'CIDER-ARG-{key}')] for key, _, _ in HOTKEYS},
        **{f'CIDER-ARG-{key}': [link('CIDER-PANEL' if key == 'PLAYER' else 'CIDER-RUN')] for key, _, _ in HOTKEYS},
    },
    uidata={
        'CIDER-FILTER': dict(xpos=60, ypos=60, note='cider · vol · seek · queue · lyrics'),
        'CIDER-ROUTE': dict(xpos=300, ypos=80), 'CIDER-RUN': dict(xpos=500, ypos=200),
        'CIDER-NOTIFY': dict(xpos=720, ypos=200), 'CIDER-PANEL': dict(xpos=720, ypos=40),
        'CIDER-TRIGGER': dict(xpos=500, ypos=40, note='alfred://runtrigger/local.harshal.cider/player/'),
        **{f'CIDER-HOTKEY-{key}': dict(xpos=60, ypos=240 + i * 130, note=title) for i, (key, _, title) in enumerate(HOTKEYS)},
        **{f'CIDER-ARG-{key}': dict(xpos=300, ypos=260 + i * 130) for i, (key, _, _) in enumerate(HOTKEYS)},
    },
    userconfigurationconfig=[
        dict(type='textfield', variable='cider_token', label='Cider API Token',
             description='Cider → Settings → Connectivity → Manage External Application Access. Leave empty if tokens are not required.',
             config=dict(default='', placeholder='Paste the token from Cider', required=False, trim=True)),
        dict(type='checkbox', variable='notify', label='Notifications',
             description='Errors are always shown.',
             config=dict(default=True, required=False, text='Show a notification after each action')),
    ],
)
with (workflow / 'info.plist').open('wb') as f:
    plistlib.dump(info, f)

dist = ROOT / 'dist'
dist.mkdir(exist_ok=True)
archive = dist / 'Cider.alfredworkflow'
with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
    for path in sorted(workflow.rglob('*')):
        if path.is_file():
            z.write(path, path.relative_to(workflow))
print(archive)
