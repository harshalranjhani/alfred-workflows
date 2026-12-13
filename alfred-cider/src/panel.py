"""The Alfred 6 panel (Cider.alfredui/ui.json): player on the left, lyrics / queue / details on the right.

Every button runs the helper (`../cider ui <command> <state…> <selection>`), which answers with JSON
updates for the ids below plus the variables that make up the state. Opening shows cached data at once
(`init`, before the window appears) and fills in artwork, lyrics and queue thumbnails right after
(`load`, asynchronously). A pulse keeps progress, play state and lyrics in sync: every second while
playing, slower when paused or when Cider is closed, and resending only controls that changed.
"""

HELPER = '../cider'
ACCENT = 'systemPinkColor'
TINT = {'light': '#637E8512', 'dark': '#B4D6DF12'}
# track id · tab · selected lyric line · when volume/autoplay were last read · volume · autoplay ·
# signature of the controls last sent · current pulse interval · whether artwork (a) and lyrics (l) are shown
STATE = ['{var:track}', '{var:tab}', '{var:line}', '{var:stamp}', '{var:vol}', '{var:auto}', '{var:sig}', '{var:pace}', '{var:have}']


def run(command, selection=''):
    return {'type': 'script', 'src': HELPER, 'args': ['ui', command, *STATE, selection]}


def on(trigger, action):
    return {'triggers': trigger, 'action': action}


def label(id_, size, colour='labelColor', weight='regular', **extra):
    return {'type': 'label', 'id': id_, 'text': '', 'colour': colour, 'linebreak': 'truncatetail',
            'font': {'size': size, 'weight': weight}, 'constraints': {'stretch': 'horizontal'}, **extra}


def button(id_, symbol, command, tooltip, size=30, shortcut=None, **extra):
    config = {'type': 'button', 'id': id_, 'text': '', 'image': {'type': 'symbol', 'src': symbol},
              'bordered': False, 'tooltip': tooltip, 'contenttintcolour': 'labelColor',
              'constraints': {'size': {'width': size, 'height': size}},
              'events': [on('actioned', run(command))], **extra}
    if shortcut:
        config['shortcut'] = shortcut
    return config


def row(components, spacing=8, **extra):
    return {'type': 'view', 'layout': 'inline', 'direction': 'horizontal', 'spacing': spacing,
            'components': components, **extra}


def column(components, spacing=8, **extra):
    return {'type': 'view', 'layout': 'inline', 'direction': 'vertical', 'spacing': spacing,
            'components': components, **extra}


def spacer(width=0, height=0):
    return {'type': 'view', 'constraints': {'size': {'width': width, 'height': height}}}


def tab(id_, text, name, shortcut):
    return {'type': 'button', 'id': id_, 'text': text, 'bordershape': 'capsule', 'bordered': False,
            'constraints': {'size': {'width': 76}},
            'shortcut': shortcut, 'tooltip': f'{text} · {shortcut}', 'contenttintcolour': 'secondaryLabelColor',
            'events': [on('actioned', run('tab:' + name))]}


def selected_cell(cell, labels):
    init = {f'{cell}.background': None, **{f'{l}.colour': c for l, c in labels.items()}}
    selected = {f'{cell}.background': 'alfredSelectedResultBackgroundColor',
                **{f'{l}.colour': 'alfredSelectedResultTextColor' for l in labels}}
    return init, selected


player = column([
    {'type': 'imageview', 'id': 'art', 'image': {'type': 'symbol', 'src': 'music.note'}, 'cornerradius': 14,
     'constraints': {'size': {'width': 272, 'height': 272}}},
    spacer(height=4),
    label('title', 19, weight='semibold'),
    label('artist', 14, 'secondaryLabelColor'),
    label('album', 12, 'tertiaryLabelColor'),
    spacer(height=6),
    {'type': 'progress', 'id': 'progress', 'progress': 0, 'constraints': {'stretch': 'horizontal'}},
    {'type': 'view', 'layout': 'border', 'components': [
        {'type': 'label', 'id': 'elapsed', 'text': '0:00', 'colour': 'secondaryLabelColor',
         'font': {'size': 11, 'weight': 'medium'}, 'constraints': {'region': 'left'}},
        {'type': 'label', 'id': 'remaining', 'text': '0:00', 'colour': 'secondaryLabelColor',
         'font': {'size': 11, 'weight': 'medium'}, 'constraints': {'region': 'right'}},
    ], 'constraints': {'stretch': 'horizontal'}},
    row([
        button('shuffle', 'shuffle', 'shuffle', 'Shuffle · ⌘S', 30, '⌘S', contenttintcolour='secondaryLabelColor'),
        button('prev', 'backward.fill', 'previous', 'Previous · ⌘←', 36, '⌘←'),
        button('play', 'play.fill', 'playpause', 'Play/Pause · Space', 52, 'space',
               bordered=True, bordershape='circle', effect='glass'),
        button('next', 'forward.fill', 'next', 'Next · ⌘→', 36, '⌘→'),
        button('repeat', 'repeat', 'repeat', 'Repeat · ⌘R', 30, '⌘R', contenttintcolour='secondaryLabelColor'),
    ], spacing=14, constraints={'position': 'centre'}),
    row([
        button('volDown', 'speaker.fill', 'voldown', 'Volume −10% · ⌘↓', 22, '⌘↓', contenttintcolour='secondaryLabelColor'),
        column([{'type': 'progress', 'id': 'volume', 'progress': 0, 'constraints': {'stretch': 'horizontal'}}],
               constraints={'size': {'width': 150}, 'position': 'centre'}),
        button('volUp', 'speaker.wave.3.fill', 'volup', 'Volume +10% · ⌘↑', 22, '⌘↑', contenttintcolour='secondaryLabelColor'),
        {'type': 'label', 'id': 'volLabel', 'text': '', 'colour': 'secondaryLabelColor', 'font': {'size': 11},
         'constraints': {'size': {'width': 34}}},
    ], spacing=8, constraints={'position': 'centre'}),
    row([
        button('library', 'plus', 'library', 'Add to Library · ⌘L', 30, '⌘L', contenttintcolour='secondaryLabelColor'),
        button('favorite', 'heart', 'favorite', 'Favorite · ⌘F', 30, '⌘F', contenttintcolour='secondaryLabelColor'),
        button('autoplay', 'infinity', 'autoplay', 'Autoplay · ⌘A', 30, '⌘A', contenttintcolour='secondaryLabelColor'),
        button('stop', 'stop.fill', 'stop', 'Stop playback · ⌘.', 30, '⌘.', contenttintcolour='secondaryLabelColor'),
    ], spacing=22, constraints={'position': 'centre'}),
], spacing=6, constraints={'region': 'left', 'size': {'width': 272}})

lyric_init, lyric_selected = selected_cell('lyricCell', {'lyricText': 'secondaryLabelColor'})
lyric_init['lyricText.font'] = {'size': 14, 'weight': 'regular'}
lyric_selected['lyricText.font'] = {'size': 15, 'weight': 'bold'}
lyrics_pane = {
    'type': 'dataview', 'id': 'lyricsList', 'placeholder': 'No synced lyrics for this track', 'spacing': 2,
    'behaviour': {'selection': {'allowempty': True, 'wrap': 'none'}},
    'cell': {'height': 32, 'root': {'type': 'view', 'layout': 'border', 'id': 'lyricCell', 'padding': 7, 'cornerradius': 8,
                                     'components': [label('lyricText', 14, 'secondaryLabelColor',
                                                          constraints={'region': 'centre'})]},
             'init': lyric_init, 'selected': lyric_selected},
    'data': {'type': 'basic', 'src': []},
    'events': [on('doubleclicked', run('lyric', '{value:self.selected.uid}'))],
    'constraints': {'region': 'centre'},
}

queue_init, queue_selected = selected_cell('queueCell', {'queueTitle': 'labelColor', 'queueMeta': 'secondaryLabelColor'})
queue_list = {
    'type': 'dataview', 'id': 'queueList', 'placeholder': 'The queue is empty', 'spacing': 2,
    'behaviour': {'selection': {'allowempty': True, 'wrap': 'vertical'}},
    'cell': {'height': 50, 'root': {'type': 'view', 'layout': 'border', 'id': 'queueCell', 'spacing': 10, 'padding': 7,
                                     'cornerradius': 8, 'components': [
        {'type': 'imageview', 'id': 'queueThumb', 'cornerradius': 5, 'image': {'type': 'symbol', 'src': 'music.note'},
         'constraints': {'region': 'left', 'size': {'width': 36, 'height': 36}}},
        column([label('queueTitle', 13, weight='semibold'), label('queueMeta', 11, 'secondaryLabelColor')],
               spacing=2, constraints={'region': 'centre'}),
        {'type': 'imageview', 'id': 'queueNow', 'image': {'type': 'symbol', 'src': 'speaker.wave.2.fill'},
         'hidden': True, 'constraints': {'region': 'right', 'size': {'width': 16, 'height': 16}}},
    ]}, 'init': queue_init, 'selected': queue_selected},
    'data': {'type': 'basic', 'src': []},
    'events': [on('doubleclicked', run('queue-play', '{value:self.selected.uid}'))],
    'constraints': {'region': 'centre'},
}


def queue_button(id_, symbol, text, command, tooltip, shortcut=None):
    config = {'type': 'button', 'id': id_, 'text': text, 'bordershape': 'capsule', 'tooltip': tooltip,
              'events': [on('actioned', run(command, '{value:queueList.selected.uid}'))]}
    if shortcut:
        config['shortcut'] = shortcut
    return config


queue_pane = {'type': 'view', 'layout': 'border', 'id': 'queuePane', 'hidden': True, 'spacing': 8, 'components': [
    queue_list,
    {'type': 'view', 'layout': 'border', 'components': [
        row([
            queue_button('queuePlay', 'play.fill', 'Play', 'queue-play', 'Play the selected track · ↩', '↩'),
            queue_button('queueUp', 'arrow.up', 'Move Up', 'queue-up', 'Move up · ⌥↑', '⌥↑'),
            queue_button('queueDown', 'arrow.down', 'Move Down', 'queue-down', 'Move down · ⌥↓', '⌥↓'),
            queue_button('queueRemove', 'minus.circle', 'Remove', 'queue-remove', 'Remove from the queue · ⌘⌫', '⌘⌫'),
        ], spacing=6, constraints={'region': 'left'}),
        {'type': 'button', 'id': 'queueClear', 'text': 'Clear Queue', 'bordershape': 'capsule',
         'tooltip': 'Remove every track from the queue', 'constraints': {'region': 'right'},
         'events': [{'triggers': 'actioned', 'action': run('queue-clear'),
                     'confirm': {'message': 'Clear the Cider queue?', 'informativetext': 'This removes every queued track.',
                                 'confirmbuttontext': 'Clear Queue', 'cancelbuttontext': 'Cancel'}}]},
    ], 'constraints': {'region': 'bottom'}},
], 'constraints': {'region': 'centre'}}

lyrics_wrap = {'type': 'view', 'layout': 'border', 'id': 'lyricsPane', 'spacing': 8, 'components': [
    lyrics_pane,
    {'type': 'view', 'layout': 'border', 'components': [
        {'type': 'label', 'text': 'Double-click a line to jump to it', 'colour': 'tertiaryLabelColor',
         'font': {'size': 11}, 'constraints': {'region': 'left'}},
        {'type': 'button', 'id': 'copyLyric', 'text': 'Copy Line',
         'bordershape': 'capsule', 'shortcut': '⌘C', 'tooltip': 'Copy the highlighted line · ⌘C',
         'constraints': {'region': 'right'},
         'events': [on('actioned', run('copy-lyric', '{value:lyricsList.selected.uid}'))]},
    ], 'constraints': {'region': 'bottom'}},
], 'constraints': {'region': 'centre'}}

info_pane = {'type': 'view', 'layout': 'border', 'id': 'infoPane', 'hidden': True, 'components': [
    {'type': 'markdownarea', 'id': 'infoText', 'background': None, 'autoadjustcontentinsets': False,
     'behaviour': {'mode': 'replace', 'scroll': 'start'}, 'constraints': {'region': 'centre'}},
], 'constraints': {'region': 'centre'}}

side = {'type': 'view', 'layout': 'border', 'spacing': 10, 'padding': 12, 'cornerradius': 14, 'background': TINT,
        'components': [
            {'type': 'view', 'layout': 'border', 'components': [
                row([tab('tabLyrics', 'Lyrics', 'lyrics', '⌘1'), tab('tabQueue', 'Queue', 'queue', '⌘2'),
                     tab('tabInfo', 'Details', 'info', '⌘3')], spacing=4, constraints={'region': 'left'}),
                {'type': 'label', 'id': 'queueCount', 'text': '', 'colour': 'tertiaryLabelColor', 'font': {'size': 11},
                 'constraints': {'region': 'right', 'position': 'right'}},
            ], 'constraints': {'region': 'top'}},
            {'type': 'view', 'layout': 'border', 'components': [lyrics_wrap, queue_pane, info_pane],
             'constraints': {'region': 'centre'}},
        ], 'constraints': {'region': 'centre'}}

status = {'type': 'label', 'id': 'status', 'text': '', 'colour': 'secondaryLabelColor', 'font': {'size': 11},
          'linebreak': 'truncatetail', 'constraints': {'region': 'bottom', 'stretch': 'horizontal'}}

UI = {
    'bundleid': 'local.harshal.cider.panel',
    'variables': {'track': '', 'tab': 'lyrics', 'line': '', 'stamp': '0', 'vol': '', 'auto': '', 'sig': '', 'pace': '1', 'have': ''},
    'pulse': {'interval': 1, 'intervalmode': 'delay', 'src': HELPER, 'args': ['ui', 'poll', *STATE]},
    'window': {
        'title': 'Cider',
        'size': {'width': 860, 'height': 580},
        'root': {'type': 'view', 'layout': 'border', 'padding': 20, 'spacing': 20,
                 'events': [on('preload', run('init', '{var:initial_tab}')),
                            on('launched', {**run('load'), 'async': True})],
                 'components': [player, side, status]},
    },
    'variablesconfig': {
        'cider_token': {'src': 'variable', 'default': '', 'scriptenv': True},
        'initial_tab': {'src': 'args[0]', 'default': 'lyrics'},
    },
}
