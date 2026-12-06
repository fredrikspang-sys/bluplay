# bluplay

**A minimalistic terminal music player for BluOS streamers — browse your local music library by folder/album, play the streaming services the player is signed in to (YouTube Music, Qobuz, TuneIn, Radio Paradise, …), and manage the play queue. No settings menus.**

bluplay is a small, dependency-free C program that talks to a BluOS player (Bluesound, NAD, ...) over its
HTTP API on your LAN. It is aimed at people who keep their music as files on a NAS or network share that
the player indexes, and who want to pick albums and tracks from a keyboard-driven terminal UI.

**Platforms:** Linux and macOS (any POSIX system with a C99 compiler and a UTF-8 terminal). Tested on Slackware Linux 15.0. Windows is not supported natively; use WSL.

## Screenshot

![bluplay library and queue](docs/screenshot.png)

## Features

- Starts with a flat A–Z list of all albums in the player's library; go up to browse by Artists, Songs, folders etc.
- Two panes: library (left) and play queue (right); `Tab` switches between them
- Play now, add to the end of the queue, play a whole album or folder
- Queue editing: remove one track, a range (Shift+arrows or `v` select mode), or clear the queue — removals show instantly and are synced in the background
- Transport: play/pause, next, previous, seek ±10 s, volume in dB
- Type-ahead jump (`g` + letter) and substring filter (`/`)
- Library search (`f`): artists, albums, songs and composers matching a text, via the player's own search
- Shows the stream format of the playing track (e.g. `FLAC 24 bit 96 kHz`) and a progress bar in the (reverse-video) now-playing lines
- Random mode that keeps the queue topped up with random tracks or albums from the whole library
- Library reindex with progress (`I`, or `bluplay --reindex`)
- Network shares: list, add and remove the NAS/PC folders the player indexes (`N`, or `bluplay --shares` to list);
  BluOS sends share passwords unencrypted on the local network, and bluplay never stores them
- Play files from the shell: `bluplay FILE|DIR...` queues files that live in the player's library share, or serves other local files to the player over HTTP
- Scriptable: `--status`, `--queue`, `--reindex`, `--shares`, `--discover`
- Simple multi-room grouping (`G`, or `--group` / `--ungroup`)
- Finds the player automatically with mDNS/DNS-SD
- Live updates via BluOS long-polling; handles resizes, slow links and terminals that cannot send Shift+arrows
- One C file, no dependencies beyond libc: no ncurses, no libcurl, no XML library

## Requirements

- A BluOS player on the same network (tested on a NAD C390DD with BluOS 4.16; see [Tested hardware](#tested-hardware))
- A POSIX system (Linux, macOS, *BSD should work) with a C compiler (C99/gnu11) and `make`
- A UTF-8 terminal (xterm, GNOME Terminal, Konsole, iTerm2, Terminal.app, tmux/screen, the Linux console)
- Optional: `avahi-browse` (Linux) as a discovery fallback; Python 3 + [`pyte`](https://pypi.org/project/pyte/) to run the tests

bluplay draws the UI itself with termios and standard ANSI/VT100 escape sequences, so it does **not** need
ncurses or any other library.

## Install

Every [GitHub release](https://github.com/fredrikspang-sys/bluplay/releases) has ready-made x86_64 packages
and a `SHA256SUMS` file (check with `sha256sum -c --ignore-missing SHA256SUMS`). Replace `VER` with the
version, e.g. `0.4.0`. The prebuilt binaries only need glibc; release 0.1.1 needs glibc 2.33 or newer (Slackware 15,
Debian 12, Ubuntu 22.04, Fedora 34 or later); otherwise build from source (below).

| Format | Install |
|---|---|
| Slackware 15 (`bluplay-VER-x86_64-1_SBo.txz`) | `installpkg bluplay-VER-x86_64-1_SBo.txz` (as root; remove with `removepkg bluplay`) |
| Slackware, built from source | the SlackBuild in [`slackbuild/bluplay/`](slackbuild/bluplay): put `bluplay-VER.tar.gz` next to it, run `./bluplay.SlackBuild` as root, then `installpkg /tmp/bluplay-VER-*.txz` |
| Debian / Ubuntu (`bluplay_VER-1_amd64.deb`) | `sudo apt install ./bluplay_VER-1_amd64.deb` |
| Fedora / RHEL / openSUSE (`bluplay-VER-1.x86_64.rpm`) | `sudo dnf install ./bluplay-VER-1.x86_64.rpm` (or `zypper install`) |
| Any x86_64 Linux (`bluplay-VER-linux-x86_64.tar.gz`) | `tar xzf bluplay-VER-linux-x86_64.tar.gz && install -m 755 bluplay-VER-linux-x86_64/bluplay ~/.local/bin/` |
| Source (`bluplay-VER.tar.gz`) | `tar xzf bluplay-VER.tar.gz && cd bluplay-VER && make && sudo make install` |

## Build and install

```sh
make                         # builds ./bluplay
sudo make install            # installs /usr/local/bin/bluplay
make install PREFIX=$HOME/.local   # or install for your user only (no root)
make install DESTDIR=/tmp/pkg PREFIX=/usr   # staged install (bin + README/LICENSE in share/doc/bluplay)
```

Packages needed to build, per system:

| System | Install |
|---|---|
| Slackware | a full install already has `gcc` and `make` (series `d`) |
| Debian / Ubuntu / Raspberry Pi OS | `sudo apt install build-essential` |
| Arch Linux | `sudo pacman -S --needed base-devel` |
| Fedora | `sudo dnf install gcc make` |
| macOS | `xcode-select --install` (Command Line Tools); Homebrew is not needed |

No ncurses development package is required on any of them.

Other make targets: `make san` (AddressSanitizer + UBSan build, `./bluplay-san`), `make test`, `make test-san`,
`make uninstall`, `make clean`.

## Usage

```sh
bluplay                          # full-screen player (finds the player via mDNS)
bluplay --host 192.0.2.10        # use a specific player (IP or host name, optionally :PORT)
bluplay ~/Music/Some\ Album      # play a folder now, then open the player
bluplay --status                 # one line of player status
bluplay --queue                  # print the play queue
bluplay --reindex                # rescan the player's library, with progress
bluplay --shares                 # list the network shares the player indexes
bluplay --discover               # list BluOS players found on the network
bluplay --seek 90                # jump to 1:30 in the current track (--seek +30 / -30: relative)
bluplay --group 192.0.2.11       # add that player to this player's group (--ungroup removes it)
bluplay --help
```

## Configuration

Settings are read from, in increasing priority:

1. the config file `~/.config/bluplay/config` (or `$XDG_CONFIG_HOME/bluplay/config`, or the file given by `-c FILE` / `BLUPLAY_CONFIG`)
2. environment variables `BLUPLAY_*`
3. command-line flags

If no player host is set anywhere, bluplay looks for one on the network (see [Discovery](#player-discovery)).

The album list is cached in `~/.cache/bluplay/` (or `$XDG_CACHE_HOME/bluplay/`), one file per player, so a normal start does not re-read the whole library. It is reloaded automatically when the player's album sections or their counts change, and `u` in the album list always reloads it; deleting the file is always safe.

The config file is plain `key = value`, one per line; `#` starts a comment; values may be quoted.

```ini
# ~/.config/bluplay/config
host = 192.0.2.10            # player IP or host name (port can be given as host:port)
port = 11000                 # BluOS HTTP API port (default 11000)

# Optional: lets "bluplay FILE..." queue files from your library share as library tracks
# and lets bluplay read bit depth/sample rate from the files.
library_root = ~/Music       # where the share with your music is mounted on this computer
player_root  = /var/mnt/NAS-Music   # the same folder as the player names it (see below)

db_offset = 0                # added to the volume shown in dB (e.g. to match an amplifier's display)
random = off                 # track | album | off: start with random mode on
shuffle = off                # on | off: set the player's shuffle at start (leave out = unchanged)
repeat = off                 # off | queue | track: set the player's repeat at start (leave out = unchanged)
sleep_fade = on              # on | off | SECONDS: fade out + pause when the sleep timer ends and the player keeps playing
sleep_end = pause            # pause | stop: how playback is ended at sleep zero (stop = /Stop instead of /Pause)
discovery = on               # set to off to never search the network
discovery_timeout = 2        # seconds to wait for mDNS answers
```

| Setting | Flag | Environment | Default |
|---|---|---|---|
| `host` | `-H`, `--host HOST[:PORT]` | `BLUPLAY_HOST` | discovered |
| `port` | `-p`, `--port PORT` | `BLUPLAY_PORT` | `11000` |
| `library_root` | `-L`, `--library-root DIR` | `BLUPLAY_LIBRARY_ROOT` | none |
| `player_root` | `-P`, `--player-root PATH` | `BLUPLAY_PLAYER_ROOT` | none |
| `shares` | | `BLUPLAY_SHARES` | none |
| `db_offset` | `--db-offset DB` | `BLUPLAY_DB_OFFSET` | `0` |
| `random` | `--random [album]` | `BLUPLAY_RANDOM` | off |
| `shuffle` | `--shuffle [on\|off]` | `BLUPLAY_SHUFFLE` | unchanged |
| `repeat` | `--repeat off\|queue\|track` | `BLUPLAY_REPEAT` | unchanged |
| `sleep_fade` | `--sleep-fade on\|off\|SECS`, `--no-sleep-fade` | `BLUPLAY_SLEEP_FADE` | on (24 s) |
| `sleep_end` | `--sleep-end pause\|stop` | `BLUPLAY_SLEEP_END` | `pause` |
| `discovery` | `--no-discover` | `BLUPLAY_DISCOVERY` | on |
| `discovery_timeout` | | | `2` |
| config file | `-c`, `--config FILE` | `BLUPLAY_CONFIG` | `~/.config/bluplay/config` |

**Sleep at zero.** Some BluOS firmware (seen on a NAD with BluOS 4.18) counts the sleep timer down to zero and
then keeps playing. While bluplay is open it watches the countdown: if the player has not paused by itself about
3 s after the timer ends, bluplay lowers the volume in 16 steps over 24 s (`sleep_fade = SECONDS` changes the
length, 2-300) down to 0, sends a plain pause, waits until the player has stopped (at most 10 s) and then sets the
volume back to where it was. Players that fade and pause themselves are left alone. With a fixed volume, mute on,
or `sleep_fade = off` it only pauses. Space, `S`, `z`, `+`/`-`, `m` or quitting during the fade stop it and restore
the volume at once; a lost connection stops it too (bluplay tries once to set the volume back). With
`sleep_end = stop` bluplay sends stop instead of pause (in all of these cases) and restores the volume the same
way once playback has stopped.

**Library root and player root.** The player reads your music from a network share and reports each track as
a path in its own namespace. To find `player_root`, play a track from your library and run `bluplay --status`:
the `file=` field shows the player's path, e.g. `file=/var/mnt/NAS-Music/Artist/Album/01 Song.flac` for a file
that you see locally as `~/Music/Artist/Album/01 Song.flac`; then `library_root = ~/Music` and
`player_root = /var/mnt/NAS-Music`. Several mappings can be given with
`shares = /local/dir1=/player/path1;/local/dir2=/player/path2`. Without a mapping, browsing and playback work
normally; `bluplay FILE...` then serves the files to the player over HTTP instead (one at a time, from the
computer running bluplay, only while bluplay runs).

## Player discovery

When no host is configured, bluplay sends an mDNS (multicast DNS / DNS-SD) query for the service types
`_musc._tcp`, `_musp._tcp` and `_musz._tcp` to `224.0.0.251:5353` and collects answers for about 2 seconds.
This is implemented directly in C (a one-shot "legacy unicast" query, RFC 6762 §6.7), so it needs no
Avahi or Bonjour libraries. If nothing answers and `avahi-browse` is installed, bluplay asks Avahi as a fallback.

- One player found: it is used, and its name and address are printed.
- Several found: in the full-screen player you are asked to pick one (Enter = the first). In non-interactive
  modes (`--status`, `--queue`, file playback) the first one is used and named on stderr. `_musc` players
  are listed before `_musp` and `_musz`.
- None found: the full-screen player starts anyway, shows `Waiting for player… (searching the network every 5 s)`
  and repeats the search in the background (keys keep working) until a player answers, then connects.
  Non-interactive modes (`--status`, `--queue`, `--reindex`, file playback) still exit with a message
  explaining how to set the host.

## Player turned off / unreachable

bluplay does not need the player to be on when it starts. If the configured (or discovered) player does not
answer, the full-screen player starts anyway and shows `Waiting for player HOST… (retrying every 4 s)`. It
probes `/Status` at most every 4 seconds (short, non-blocking requests, no busy loop). As soon as the player
answers it shows `Connected to HOST`, loads the library (and the Albums view) if that had failed, and
everything works normally. The same applies if the player drops out later (e.g. the amp is switched off):
bluplay keeps retrying every 4 seconds and picks up again when it is back. Typical use: start bluplay, then
power on the amp.

`bluplay --discover` lists everything found, as `address:port<TAB>name<TAB>service`. Discovery only works
when multicast reaches your computer: same LAN/VLAN as the player, UDP 5353 allowed by the firewall, and no
VPN capturing the traffic. Setting `host` avoids the delay and these requirements.

## Multi-room grouping

Press `G` in the player: bluplay searches the network (mDNS, as above) and shows the other players in the
bottom line, `[x]` marking those already in this player's group (read from `/SyncStatus`). Press `1`-`9` to
add or remove that player; any other key closes the list. The player bluplay controls is the group master
(BluOS `/AddSlave` and `/RemoveSlave`), so playback, queue and volume commands go to it and the grouped
players follow. From a shell: `bluplay --group IP[:PORT]` and `bluplay --ungroup IP[:PORT]`.

## Streaming services

The library root lists every cloud or radio service the player reports in `/Services` (YouTube Music, Qobuz,
TuneIn, Radio Paradise, and others once they are signed in or enabled on the player). Enter opens that
service's home (`/ui/browseMenuGroup?service=…`); shelves, albums and playlists open the same way as YouTube
Music; Enter plays a track or station, `a` queues, `A` plays now, `h` goes back, and `f` searches the current
service when it offers search (YouTube Music uses Top Results; Radio Paradise has no search).

A service opens as the player's own home: titled sections, each with its first items and a `View All (N)` entry
(a shelf of covers shows four), songs with their duration, round covers marked `artist`, and `More...` where the
player offers a next page. bluplay sends the official app's `/ui` headers (`x-sovi-ui-schema-version`,
`x-sovi-schema-version`, `x-sovi-tz`, `x-sovi-ui-context`); without them the player answers only a flat list of
section links. `f` searches the current service with the player's own `/ui/Search` (Enter starts it, Esc cancels it
while it runs; a "context canceled" answer from the player is retried once), and shows the result in the same titled
sections. The service's catalog search (for YouTube Music `/RadioBrowse?c=topresults`) is used only when `/ui/Search`
is missing, fails or finds nothing.

The services are listed in the player's own order. `/Services` does not say whether an account service such as
Qobuz is signed in, so those are marked `not verified`: Enter then offers **s** to sign in (a QR and URL of the
player's own sign-in page, to open on a phone) or **b** to browse anyway. Radio services and YouTube Music (which
only appears when signed in) are not marked. Spotify is marked `play from the Spotify app`: BluOS plays it only
through Spotify Connect, so there is nothing to browse.

`C` (or `bluplay --add-service`) shows a QR and URL of the player's Music Services page, where services are added
and signed in to, on a phone on the same Wi-Fi (no BluOS app). The screen closes by itself when the player's list
of services changes and the library root is read again. `--add-service` prints the URL (and the QR on a large
terminal), waits up to five minutes for the list to change and then prints the services.

If YouTube Music is not signed in, the root shows **Sign in to YouTube Music** and the URL
`http://<player>/credentials?service=YTM&noheader=1&schemaVersion=36` (open it in a browser; Esc
cancels; the same page signs out). `F` loves the playing track when `/Status` offers it. `bluplay --ytm-login` starts a short-lived listener, prints a LAN URL and QR, and waits until the player is signed in (open the URL on a phone on the same Wi-Fi; the BluOS app is not required). After Google, the phone may say it cannot open a link — that is expected, and the player is already signed in. If already signed in, `--ytm-login` only says so. The QR needs a fairly large terminal.

## Keybindings

Global (both panes):

| Key | Action |
|---|---|
| `Tab` | switch focus between library and queue |
| `j` / `Down`, `k` / `Up` | move down / up |
| `PgDn` / `PgUp` | move 15 rows |
| `Home` / `End` | first / last row |
| `Space` | pause / play |
| `n` | next track |
| `p` | restart the track; press twice for the previous track (BluOS `/Back`) |
| `+` or `=` / `-` | volume up / down 2 dB |
| `,` / `.` | seek back / forward 10 s (tracks with a known length; not radio/streams) |
| `s` | shuffle on/off (player shuffles the current queue's play order) |
| `r` | repeat: off -> queue -> track -> off |
| `m` | mute on/off (the volume level is kept; `MUTED` in the top line) |
| `C` | add a streaming service: QR + URL of the player's Music Services page |
| `F` | love the playing YouTube Music track, when the player offers a love action |
| `S` | stop (`Space` starts again) |
| `z` | sleep timer: off -> 15 -> 30 -> 45 -> 60 -> 90 min -> off (`sleep Nm` in the top line); see *Sleep at zero* below |
| `P` | presets: list the player's presets, `1`-`9` plays one |
| `w` | save the queue as a playlist on the player (asks for a name) |
| `L` | saved playlists: `Enter` loads one (replaces the queue, asks y/n), `d` deletes one (asks y/n), `Esc` closes |
| `R` | random mode on/off |
| `I` | reindex the player's library (asks y/n) |
| `N` | network shares: `space` marks, `d` removes (asks y/n), `a` adds one (`\\server\share`, user name, password), `I` reindexes, `Esc` closes |
| `G` | group players: list others on the network, `1`-`9` adds/removes one (see [Multi-room grouping](#multi-room-grouping)) |
| `?` | help screen (any key closes it) |
| `Esc` | cancel selection |
| `q`, `Ctrl-C` | quit |

Library pane:

| Key | Action |
|---|---|
| `Enter`, `l`, `Right` | open folder/album (the album list is kept in memory and re-opens instantly; other folders are fetched when opened); on a track: play it now |
| `h`, `Backspace`, `Left` | clear the filter, or go up one level |
| `a` | add the selected item (track, album or folder) to the end of the queue |
| `A` | play the selected item now (inserted after the current track; the queue is kept) |
| `g` + letter | jump to the first entry starting with that letter; `g` + `0` or `#`: first entry not starting with a letter; `Esc` cancels |
| `/` | filter by substring (type, then `Enter`; `Esc` cancels) |
| `f` | search the library (or the current service, if it has its own search): type, then `Enter`; the results (Artists, Albums, Songs, Composers) open as a new level where `Enter`, `a`, `A` and `h` work as usual; empty text or `Esc` cancels |
| `u` | update: fetch the current list again from the player (the album list too; it is also refetched automatically after indexing) |

Queue pane:

| Key | Action |
|---|---|
| `Enter` | play the selected track |
| `d`, `Delete` | remove the selected track (or, with a selection, the selected tracks after y/n) |
| `D` | clear the whole queue (or remove the selection), after y/n |
| `Shift`+`Up`/`Down`/`PgUp`/`PgDn`/`Home`/`End` | select a range from the anchor |
| `J` / `K` | move the selected track down / up one place |
| `v` | toggle select mode (for terminals that do not send Shift+arrows): move to extend, `v` or `Esc` ends |

Confirmation prompts accept `y`/`Y`; any other key cancels.

## Tested hardware

- NAD C390DD with the BluOS module, BluOS 4.16

Other BluOS 3/4 players (Bluesound Node, Powernode, Vault, NAD M10/M33, ...) use the same API and are
expected to work, but have not been tested. Reports are welcome.

## Limitations

- Local library plus the streaming services the player is signed in to (YouTube Music sign-in happens in a browser, on the player). No player settings (presets can only be played, with `P`).
- IPv4 only.
- Grouping is basic: the player bluplay controls is always the group master, and at most 9 other players are listed.
- Some modern terminal emoji/wide characters may be measured incorrectly (bluplay has its own small
  character-width table).
- Files outside the library share are served over HTTP one at a time and cannot be placed in the player's queue.
- The bundled tests use a fake player; behaviour with real devices beyond the tested model is unverified.

## Release packaging

`make dist` makes the source tarball `bluplay-VERSION.tar.gz` from `HEAD`. `scripts/release.sh [VERSION]`
builds every release file into `dist/` from tag `vVERSION`: source tarball, prebuilt tarball, `.deb` and `.rpm`
(with [nfpm](https://nfpm.goreleaser.com)), the Slackware `.txz` (with the SlackBuild) and `SHA256SUMS`. It also
updates `slackbuild/bluplay/bluplay.info` (VERSION, DOWNLOAD, MD5SUM); `--upload` attaches the files to the existing
GitHub release with `gh`. Pushing a `v*` tag runs `.github/workflows/release.yml`, which does the same in a Debian 11
container and attaches the files to the release.

## Disclaimer

bluplay is an independent project. It is not affiliated with, endorsed by or supported by Bluesound, NAD
Electronics or Lenbrook Industries. BluOS, Bluesound and NAD are trademarks of their respective owners. It uses
the player's documented/observable local HTTP API; use at your own risk.

bluplay is unrelated to the "bluplayer" Bluetooth audio project.

## License

MIT — see [LICENSE](LICENSE).
