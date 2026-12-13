# Alfred Workflows

A collection of Alfred workflows by [Harshal Ranjhani](https://harshalranjhani.in).

## Workflows

| Workflow | Description | Location |
| --- | --- | --- |
| [Night Shift](alfred-night-shift/) | Toggle macOS Night Shift and adjust colour temperature from Alfred. | Included in this repository |
| [Meetings](alfred-meetings/) | List upcoming meetings, join calls with one key, and get reminded before they start. | Included in this repository |
| [Cider](alfred-cider/) | Control the Cider Apple Music client: playback, volume, seek, queue, synced lyrics, and a now-playing panel. | Included in this repository |
| [PR Review](alfred-pr-review/) | Review GitHub pull requests from Alfred with T3 Code. | Included in this repository |
| [SSH Manager](https://github.com/harshalranjhani/alfred-ssh-manager) | Alfred SSH Manager workflow. | Git submodule: [`alfred-ssh-manager/`](alfred-ssh-manager/) |

## Install

For Night Shift, [download the workflow](alfred-night-shift/dist/Night%20Shift.alfredworkflow?raw=true), open it, and choose **Import** in Alfred. See the [Night Shift README](alfred-night-shift/README.md) for commands and requirements.

For Meetings, [download the workflow](alfred-meetings/dist/Meetings.alfredworkflow?raw=true), open it, and choose **Import** in Alfred. See the [Meetings README](alfred-meetings/README.md) for commands, reminders and requirements.

For Cider, [download the workflow](alfred-cider/dist/Cider.alfredworkflow?raw=true), open it, and choose **Import** in Alfred. Then paste a Cider API token into the workflow configuration. See the [Cider README](alfred-cider/README.md) for commands and the Alfred 6 player panel.

For PR Review, [download the workflow](alfred-pr-review/dist/PR%20Review.alfredworkflow?raw=true) and choose **Import** in Alfred 6. See the [PR Review README](alfred-pr-review/README.md) for setup.

For SSH Manager, follow the installation instructions in its [repository](https://github.com/harshalranjhani/alfred-ssh-manager).

## Repository layout

Workflows hosted here each live in their own folder at the repository root, with their source, documentation, and packaged workflow together. SSH Manager is linked as a Git submodule at the root, so it also appears in the GitHub file list. Its source is maintained in its own repository.

To clone this collection with submodule contents:

```sh
git clone --recurse-submodules https://github.com/harshalranjhani/alfred-workflows.git
```

For an existing clone, run `git submodule update --init --recursive`.
