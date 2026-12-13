# Cider for Alfred

Control [Cider](https://cider.sh), the Apple Music client, from Alfred. Play, pause, skip, change the volume, seek, manage the queue, follow synced lyrics, and add tracks to your library. This covers every command in the [Raycast Cider extension](https://github.com/raycast/extensions/tree/main/extensions/cider), and Alfred 6 adds a now-playing panel.

## Install

1. Download and open [Cider.alfredworkflow](dist/Cider.alfredworkflow?raw=true) and choose **Import** in Alfred.
2. In Cider, open **Settings → Connectivity → Manage External Application Access**, create a token, and paste it into the workflow's **Cider API Token** field. If you turned off **Require API Tokens** in Cider, leave the field empty.
3. Open Alfred and type `cider`.

The list and actions need Alfred 5 or 6 with Powerpack. The player panel needs Alfred 6. The package includes a universal Apple Silicon / Intel helper. You don't need Homebrew, Node, Python or any runtime downloads.

## Commands

| Alfred input | Shows | Return |
| --- | --- | --- |
| `cider` | Current track with artwork and time, then every command | On the track, opens the player panel. On a command, runs it |
| `cider next`, `cider fav`, … | Commands matching what you type | Runs the command |
| `cider vol 40` | Volume. Also `vol +10`, `vol -10`, or `vol ` for presets | Sets the volume |
| `cider seek 1:30` | Seek. Also `seek 90`, `seek +15`, `seek -10` | Jumps within the track |
| `cider queue` | The queue with artwork. Played, current and upcoming tracks are marked | Plays the track |
| `cider lyrics` | Synced lyrics. The current line is marked and the list updates as the song plays | Jumps to the line |

On the track card, ⌘↩ plays or pauses and ⌥↩ opens the panel on Details. ⌘C copies the Apple Music link. In `cider queue`, ⌘↩ removes a track, ⌥↩ moves it up and ⌃↩ moves it down. Clear Queue is at the bottom. In `cider lyrics`, ⌘C copies a line.

Commands: Play/Pause, Next Track, Previous Track, Volume, Seek, Shuffle, Repeat, Autoplay, Add to Library, Favorite Track, Stop Playback, Queue, Synced Lyrics, and Now Playing.

## Player panel (Alfred 6)

Choose the track card, **Queue**, **Synced Lyrics** or **Now Playing**. A window opens with the artwork, title, progress, and playback, volume, library, favorite, autoplay and stop controls. The right side has three tabs:

- **Lyrics** follows the song line by line. Double-click a line to jump to it.
- **Queue** lists every track with artwork, scrolled to the current one. You can play, move or remove a track, or clear the queue.
- **Details** shows genre, release date, audio quality, tempo, composer and an Apple Music link.

The panel stays in sync with Cider while open and reconnects when Cider starts.

| Shortcut | Action |
| --- | --- |
| Space | Play/Pause |
| ⌘← / ⌘→ | Previous / Next track |
| ⌘↓ / ⌘↑ | Volume −10% / +10% |
| ⌘S / ⌘R | Shuffle / Repeat |
| ⌘L / ⌘F / ⌘A | Add to Library / Favorite / Autoplay |
| ⌘. | Stop |
| ⌘1 / ⌘2 / ⌘3 | Lyrics / Queue / Details |
| ⌘C | Copy the highlighted lyric |

## Hotkeys

The canvas has four hotkey triggers with no keys set: Play/Pause, Next Track, Previous Track and Open Player. Double-click one in Alfred → Workflows → Cider to assign a key. To turn off the confirmation after each action, clear **Notifications** in the workflow configuration. Errors are always shown.

## How it works

Cider runs a local API at `http://localhost:10767`. The workflow sends the token as the `apptoken` header and uses the same endpoints as the Raycast extension: `/api/v1/playback/*` for playback, queue, volume, rating and autoplay. Shuffle and repeat use the same API. Lyrics come from `/api/v2/lyrics/<id>`, with a fallback to the older `/api/v1/lyrics/<id>`. Nothing leaves your Mac except artwork downloads from Apple's image CDN. Artwork and lyrics are cached in `~/Library/Caches/local.harshal.cider` (at most 300 images).

Queue actions include the track ID, so a stale list can't move or remove the wrong track. If the queue changed, the workflow asks you to open it again.

The panel is built to open fast and stay light:

- **Opening** reads only the player state and the cache, so the window never waits on a download. Artwork, lyrics and queue thumbnails that aren't cached yet load in the background right after the window appears.
- **While open**, the panel refreshes every second while music plays, every 3 seconds when paused and every 5 seconds when Cider is closed. Each refresh makes two local requests (now playing and play state). Volume and autoplay are read every 5 seconds. Only what changed is redrawn, usually just the progress bar and the current lyric line.
- **On a new track**, the panel shows the title at once. If the artwork or lyrics need downloading, a detached helper fetches them, so the progress bar never stalls on a slow lyrics lookup.
- **Closed**, the panel uses nothing. It closes when it loses focus or when you press Esc.

## Build and check

Apple Command Line Tools and Python 3 are needed only to rebuild:

```sh
python3 build.py
python3 tests/check.py
```

- `src/cider.m` is the helper. It serves the Script Filter (`cider filter`), runs actions (`cider run`) and answers the panel (`cider ui`).
- `src/panel.py` defines the Alfred 6 panel. `build.py` writes it to `workflow/Cider.alfredui/ui.json`.
- `src/icons.swift` renders the icons from SF Symbols.
- `build.py` compiles and ad-hoc signs the helper, then packages the workflow.
- `tests/check.py` runs the helper against a fake Cider server, so it never touches your playback.

Verified locally on macOS 26.5.1 with Cider 4.0.25 and Alfred 6:

- The list, queue and lyrics read live data.
- ↩ on the track card opens the panel.
- The panel opens on all three tabs, follows lyrics and selects the queue.
- Panel shortcuts (volume −10% / +10%) work.
- A volume action run through Alfred changed Cider's volume.

To avoid disturbing playback, the live test didn't press skip, stop or the queue edit actions. The fake-server tests cover those. Not exercised: Intel execution, and the import dialog from a fresh download.

Created by [Harshal Ranjhani](https://harshalranjhani.in).
