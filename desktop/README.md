# Desktop: raise and mark the tapped session's window (GNOME)

![Three Claude Code terminals on a GNOME desktop. Each tap brings one to the front: two rings pulse out from it, then an outline and a tab with the session's title stay, green for done, amber for needs input, pale blue for working](../docs/screenshots/desktop.gif)

Tapping a row brings that session's terminal to the front and outlines it in the
session's state colour, with its title. **+** opens a new session marked the same way.
GNOME 46–50, Wayland or X11.

- `extension/`: a GNOME Shell extension that raises and marks windows (Wayland only
  lets gnome-shell raise windows).
- `agent-control-window`: the helper the hub runs (`raise`, `new`, `check`).
- `install.sh`: installs both for the current user, with the font and the **+** launcher.

## Enable it

On each GNOME machine whose sessions you want raised:

```bash
git clone https://github.com/chrisbeach/claude-agent-control.git ~/claude-agent-control
~/claude-agent-control/desktop/install.sh
```

Log out and back in once, then check:

```bash
~/.local/bin/agent-control-window check
```

On the hub, add to `hub/.env` and restart it (keep the single quotes):

```bash
AGENT_CONTROL_FOCUS_COMMAND='$HOME/.local/bin/agent-control-window raise {pid} --highlight {state} {title}'
```

For machines without GNOME, turn it off per machine, e.g. `AGENT_CONTROL_FOCUS_COMMAND_NAS=`.

### The + button

```bash
AGENT_CONTROL_NEW_SESSION_HOST=devbox
AGENT_CONTROL_NEW_SESSION_LAUNCHER=agent-control-new
```

Opens Ptyxis running `claude` in `~/dev`. For another terminal, re-run
`desktop/install.sh --terminal 'alacritty -e'` (it needs one process per window: kitty,
foot and alacritty work; GNOME Terminal doesn't).

## How it finds the window

It looks for a window owned by the session's parent processes. If none matches (tmux,
or a shared terminal process), it briefly sets a marker in the terminal title and finds
the window by that. A session in a background tab can't be found.

A [background session](https://code.claude.com/docs/en/agent-view) (`claude --bg`,
`/background`, or `←` on an empty prompt) has no window. Tapping one opens a terminal
running `claude attach`, in the same terminal program as **+**; tapping it again raises
that terminal. Closing it leaves the session running; `claude stop <id>` ends it.

## Troubleshooting

| The display says | Fix |
|---|---|
| THE AGENT CONTROL GNOME EXTENSION IS NOT RUNNING | Log out and in, or enable it in the Extensions app. |
| LOG OUT AND BACK IN TO FINISH SETTING UP | The extension was updated. |
| NOBODY IS LOGGED IN TO THE DESKTOP HERE | Log in to that machine's desktop. |
| THE FOCUS COMMAND IS NOT INSTALLED ON \<MACHINE> | Run `install.sh` there. |
| THAT SESSION HAS NO TERMINAL WINDOW | It's a headless `claude -p` run. |
| ITS WINDOW COULD NOT BE SINGLED OUT | Background tab or tmux: select the tab and retry. |

Test by hand: `~/.local/bin/agent-control-window raise <pid> --highlight done 'A TEST'`

## Updating and removing

Update: `git pull`, re-run `desktop/install.sh`, log out and in. Remove:
`desktop/install.sh --uninstall`.

## Security

The extension listens only on your session bus and can only raise and mark windows. See
the main README's [Security](../README.md#security) section.
