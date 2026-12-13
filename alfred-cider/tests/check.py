#!/usr/bin/env python3
"""Check the helper against a fake Cider server: menu, volume, seek, queue, lyrics, actions, panel and package."""
import json
import os
import pathlib
import plistlib
import subprocess
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / 'workflow'
BIN = WORKFLOW / 'cider'
TOKEN = 'test-token'

def song(ident, name, artist, seconds):
    return {'id': ident, 'type': 'songs', 'attributes': {
        'name': name, 'artistName': artist, 'albumName': name + ' (Single)', 'durationInMillis': seconds * 1000,
        'playParams': {'id': ident, 'kind': 'song'}, 'artwork': {'url': 'http://art.invalid/{w}x{h}bb.png'}}}

QUEUE = [song('100', 'Earlier', 'Band A', 180), song('200', 'Current Song', 'Band B', 200), song('300', 'Later', 'Band C', 150)]
STATE = {'playing': True, 'volume': 0.5, 'shuffle': 0, 'repeat': 0, 'autoplay': False, 'loaded': True}
LYRICS = [{'start': 0, 'end': 5, 'text': '', 'empty': True}, {'start': 5, 'end': 30, 'text': 'First line', 'empty': False},
          {'start': 30, 'end': 90, 'text': 'Second line', 'empty': False}, {'start': 90, 'end': 200, 'text': 'Third line', 'empty': False}]
calls = []


class Cider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self, method):
        length = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        if self.headers.get('apptoken') != TOKEN:
            return self.reply(403, {'error': 'UNAUTHORIZED_APP_TOKEN'})
        path = self.path
        calls.append((method, path, body))
        info = {'name': 'Current Song', 'artistName': 'Band B', 'albumName': 'Album', 'durationInMillis': 200000,
                'currentPlaybackTime': 42.5, 'playParams': {'id': '200', 'kind': 'song'}, 'releaseDate': '2024-01-02',
                'genreNames': ['Pop', 'Music'], 'inLibrary': False, 'inFavorites': False,
                'url': 'https://music.apple.com/x', 'artwork': {'url': 'http://art.invalid/600x600bb.png'}}
        get = {
            '/api/v1/playback/now-playing': {'status': 'ok', 'info': info if STATE['loaded'] else {}},
            '/api/v1/playback/is-playing': {'status': 'ok', 'is_playing': STATE['playing']},
            '/api/v1/playback/volume': {'status': 'ok', 'volume': STATE['volume']},
            '/api/v1/playback/shuffle-mode': {'status': 'ok', 'value': STATE['shuffle']},
            '/api/v1/playback/repeat-mode': {'status': 'ok', 'value': STATE['repeat']},
            '/api/v1/playback/autoplay': {'status': 'ok', 'value': STATE['autoplay']},
            '/api/v1/playback/queue': QUEUE,
            '/api/v2/lyrics/200': {'data': {'id': '200', 'lines': LYRICS}},
        }
        if method == 'GET' and path in get:
            return self.reply(200, get[path])
        if method == 'POST' and path.startswith('/api/v1/playback/'):
            if path.endswith('/volume'):
                STATE['volume'] = body['volume']
            if path.endswith('/toggle-shuffle'):
                STATE['shuffle'] ^= 1
            return self.reply(200, {'status': 'ok'})
        self.reply(404, {'error': 'not found'})

    def do_GET(self):
        self.handle_any('GET')

    def do_POST(self):
        self.handle_any('POST')


server = ThreadingHTTPServer(('127.0.0.1', 0), Cider)
threading.Thread(target=server.serve_forever, daemon=True).start()
env = dict(os.environ, CIDER_URL=f'http://127.0.0.1:{server.server_port}', cider_token=TOKEN,
           CIDER_CACHE_DIR=tempfile.mkdtemp(), notify='1')


def run(*args, **extra):
    return subprocess.run([str(BIN), *args], text=True, capture_output=True, env=dict(env, **extra), cwd=WORKFLOW)


def items(query='', **extra):
    result = json.loads(run('filter', query, **extra).stdout)
    for item in result['items']:
        icon = item['icon']['path']
        assert (WORKFLOW / icon).exists() or os.path.exists(icon), icon
    return result


def act(action):
    calls.clear()
    result = run('run', action)
    assert result.returncode == 0, result
    return result.stdout, [(m, p, b) for m, p, b in calls if m == 'POST']


# Menu
menu = items()
titles = [i['title'] for i in menu['items']]
card = menu['items'][0]
assert card['title'] == 'Current Song' and '0:42 / 3:20' in card['subtitle'] and card['variables'] == {'route': 'panel'}, card
assert card['mods']['cmd']['arg'] == 'playpause' and card['mods']['cmd']['variables'] == {'route': 'run'}
assert titles[1] == 'Pause' and 'Volume · 50%' in titles and 'Queue' in titles and menu['rerun'] == 1, titles
assert [i['title'] for i in items('nex')['items']] == ['Next Track', 'Queue']
assert [i['title'] for i in items('love')['items']] == ['Favorite Track']
assert items('zzz')['items'][0]['valid'] is False
assert items('vol')['items'][0]['autocomplete'] == 'vol '

# Volume and seek input
assert items('vol 40')['items'][0]['arg'] == 'volume:40'
assert items('vol +10')['items'][0]['title'] == 'Set volume to 60%'
assert len(items('vol ')['items']) == 7
assert items('seek 1:30')['items'][0]['arg'] == 'seek:1:30'
assert items('seek +15')['items'][0]['title'] == 'Seek to 0:57'
for bad in ['vol 101', 'vol -', 'vol 4.5', 'vol 40; rm -rf ~', 'seek 9:99', 'seek 5:00', 'seek abc', 'seek 1:2:3']:
    assert not items(bad)['items'][0]['valid'], bad

# Queue and lyrics
queue = items('queue ')['items']
assert [i['title'] for i in queue] == ['Earlier', 'Current Song', 'Later', 'Clear Queue'], queue
assert queue[1]['subtitle'].startswith('Now playing') and queue[0]['subtitle'].startswith('Played')
assert queue[2]['arg'] == 'queue-play:2:300' and queue[2]['mods']['cmd']['arg'] == 'queue-remove:2:300'
assert not queue[0]['mods']['alt']['valid'] and not queue[2]['mods']['ctrl']['valid']
assert [i['title'] for i in items('queue lat')['items']] == ['Later']
lyrics = items('lyrics ')
assert [i['title'] for i in lyrics['items']] == ['First line', 'Second line', 'Third line'] and lyrics['rerun'] == 0.5
assert lyrics['items'][1]['subtitle'].startswith('▶︎ Now') and lyrics['items'][1]['arg'] == 'lyric:30.000'

# Actions send the right requests
assert act('playpause') == ('Toggled play/pause', [('POST', '/api/v1/playback/playpause', None)])
assert act('next')[1] == [('POST', '/api/v1/playback/next', None)]
assert act('favorite')[1] == [('POST', '/api/v1/playback/add-to-library', None), ('POST', '/api/v1/playback/set-rating', {'rating': 1})]
assert act('volume:30') == ('Volume 30%', [('POST', '/api/v1/playback/volume', {'volume': 0.3})])
assert act('volume:+10')[1] == [('POST', '/api/v1/playback/volume', {'volume': 0.4})]
assert act('seek:1:30') == ('Jumped to 1:30', [('POST', '/api/v1/playback/seek', {'position': 90})])
assert act('lyric:30.000')[1] == [('POST', '/api/v1/playback/seek', {'position': 29.75})]
assert act('shuffle')[0] == 'Shuffle on'
assert act('queue-up:2:300')[1] == [('POST', '/api/v1/playback/queue/move-to-position', {'startIndex': 2, 'destinationIndex': 1})]
assert act('queue-play:0:100')[1] == [('POST', '/api/v1/playback/queue/change-to-index', {'index': 0})]
assert act('queue-remove:2:300')[1] == [('POST', '/api/v1/playback/queue/remove-by-index', {'index': 2})]
assert act('queue-clear')[1] == [('POST', '/api/v1/playback/queue/clear-queue', None)]
for bad in ['queue-play:1:999', 'queue-up:0:100', 'volume:500', 'seek:3:40', 'seek:x', 'lyric:abc', 'reboot', 'next:1']:
    out, posts = act(bad)
    assert out and not posts, (bad, out, posts)
assert run('run', 'next', notify='0').stdout == ''

# Errors
assert items(cider_token='wrong')['items'][0]['arg'] == 'config'
assert items(CIDER_URL='http://127.0.0.1:9')['items'][0]['arg'] == 'open-cider'
assert 'Make sure' in run('run', 'next', CIDER_URL='http://127.0.0.1:9').stdout
STATE['loaded'] = False
assert items()['items'][0]['title'] == 'Nothing playing' and not items('seek 1:00')['items'][0]['valid']
STATE['loaded'] = True

# Panel
view = json.loads(run('ui', 'init', '', '', '', 'queue').stdout)
ids = view['update']['ids']
assert view['variables'] == {'track': '200', 'tab': 'queue', 'line': 'l2'}, view['variables']
assert ids['title']['text'] == 'Current Song' and ids['queuePane']['hidden'] is False and ids['lyricsPane']['hidden'] is True
assert ids['queueList']['select'] == '1:200' and len(ids['queueList']['data']['src']) == 3
assert ids['lyricsList']['data']['src'][0]['lyricText.text'] == '♪' and ids['play']['image']['src'] == 'pause.fill'
assert abs(ids['progress']['progress'] - 42.5 / 200) < 1e-6
poll = json.loads(run('ui', 'poll', '200', 'lyrics', 'l1').stdout)['update']['ids']
assert poll['lyricsList'] == {'select': 'l2'} and 'title' not in poll
assert 'lyricsList' not in json.loads(run('ui', 'poll', '200', 'lyrics', 'l2').stdout)['update']['ids']
calls.clear()
moved = json.loads(run('ui', 'queue-down', '200', 'queue', 'l2', '0:100').stdout)['update']['ids']
assert ('POST', '/api/v1/playback/queue/move-to-position', {'startIndex': 0, 'destinationIndex': 1}) in calls
assert moved['queueList']['select'] == '1:200' and moved['status']['text'] == 'Moved down'
assert json.loads(run('ui', 'copy-lyric', '200', 'lyrics', 'l2', 'l2').stdout)['copy']['src'] == 'Second line'
offline = json.loads(run('ui', 'poll', '200', 'lyrics', '', CIDER_URL='http://127.0.0.1:9').stdout)['update']['ids']
assert offline['title']['text'] == "Cider isn't running" and offline['play']['enabled'] is False

# Package
with zipfile.ZipFile(ROOT / 'dist/Cider.alfredworkflow') as z:
    info = plistlib.loads(z.read('info.plist'))
    names = set(z.namelist())
    assert info['objects'][0]['config']['keyword'] == 'cider'
    assert {'cider', 'icon.png', 'Cider.alfredui/ui.json', 'icons/play.png'} <= names
    assert (z.getinfo('cider').external_attr >> 16) & 0o111
    ui = json.loads(z.read('Cider.alfredui/ui.json'))
    assert ui['pulse']['src'] == '../cider'
    text = json.dumps(ui)
    for id_ in ['art', 'title', 'progress', 'play', 'volume', 'lyricsList', 'queueList', 'infoText', 'status']:
        assert f'"id": "{id_}"' in text, id_

server.shutdown()
print('All checks passed')
sys.exit(0)
