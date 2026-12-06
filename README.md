# bluplay

**A minimalistic terminal music player for BluOS streamers — browse your local music library, play the streaming services the player is signed in to (YouTube Music, Qobuz, TIDAL, TuneIn, …), and manage the play queue.**

One C file, libc only (no ncurses, no libcurl, no XML library). Linux and macOS; Windows via WSL. Tested on Slackware 15.0 and a NAD C390DD with BluOS 4.16.

## Screenshot

![bluplay library and queue](docs/screenshot.png)

## Features

- Starts with a flat A–Z list of all albums; go up for Artists, Songs, folders
- Jump (`g` + letter), filter (`/`), and search (`f`) the library or the current streaming service (Esc cancels)
- Streaming services with the same sectioned home as the official app
- Random mode that keeps the queue topped up from the library
- Network shares (`N` / `--shares`): BluOS sends share passwords unencrypted on the local network; bluplay never stores them
- `bluplay FILE|DIR...` queues library-share files, or serves other local files to the player over HTTP
- Scriptable: `--status`, `--queue`, `--reindex`, `--shares`, `--discover`, `--add-service`, `--ytm-login`
- Multi-room grouping (`G` / `--group`); the player bluplay controls is the group master

Press `?` for keys.

## Install

[GitHub releases](https://github.com/fredrikspang-sys/bluplay/releases) have x86_64 packages and `SHA256SUMS` (check with `sha256sum -c --ignore-missing SHA256SUMS`). Replace `VER` with the version, e.g. `0.5.0`.

| Format | Install |
|---|---|
| Slackware 15 (`bluplay-VER-x86_64-1_SBo.txz`) | `installpkg bluplay-VER-x86_64-1_SBo.txz` (as root; remove with `removepkg bluplay`) |
| Slackware, built from source | the SlackBuild in [`slackbuild/bluplay/`](slackbuild/bluplay): put `bluplay-VER.tar.gz` next to it, run `./bluplay.SlackBuild` as root, then `installpkg /tmp/bluplay-VER-*.txz` |
| Debian / Ubuntu (`bluplay_VER-1_amd64.deb`) | `sudo apt install ./bluplay_VER-1_amd64.deb` |
| Fedora / RHEL / openSUSE (`bluplay-VER-1.x86_64.rpm`) | `sudo dnf install ./bluplay-VER-1.x86_64.rpm` (or `zypper install`) |
| Any x86_64 Linux (`bluplay-VER-linux-x86_64.tar.gz`) | `tar xzf bluplay-VER-linux-x86_64.tar.gz && install -m 755 bluplay-VER-linux-x86_64/bluplay ~/.local/bin/` |
| Source (`bluplay-VER.tar.gz`) | `tar xzf bluplay-VER.tar.gz && cd bluplay-VER && make && sudo make install` |

Needs `gcc` and `make`. No ncurses.

```sh
make
sudo make install                  # /usr/local/bin/bluplay
make install PREFIX=$HOME/.local   # user install, no root
```

## Usage

```sh
bluplay                          # finds the player on the LAN
bluplay --host 192.0.2.10
bluplay ~/Music/Some\ Album
bluplay --add-service            # QR + URL of the player's Music Services page
bluplay --ytm-login              # sign in to YouTube Music from a phone
bluplay --help
```

If discovery fails (for example a VPN), set `--host`. The player can be off when bluplay starts.

Config is `~/.config/bluplay/config` (or `-c FILE`), overridden by `BLUPLAY_*` and flags.

To have `bluplay FILE...` queue files as library tracks, set `library_root` to where the share is mounted and `player_root` to the same folder as the player names it (`file=` in `bluplay --status`).

`C` or `--add-service` opens the player's Music Services page (phone on the same Wi-Fi; no BluOS app). `--ytm-login` prints a LAN URL and QR and waits until YouTube Music is signed in. After Google, the phone may say it cannot open a link — that is expected, and the player is already signed in.

## Limitations

- No player settings (presets can be played with `P`). IPv4 only.
- Grouping lists at most 9 other players.
- Files outside the library share are served one at a time and cannot go in the player's queue.

## Disclaimer

bluplay is an independent project. It is not affiliated with, endorsed by or supported by Bluesound, NAD
Electronics or Lenbrook Industries. BluOS, Bluesound and NAD are trademarks of their respective owners. It uses
the player's documented/observable local HTTP API; use at your own risk.

bluplay is unrelated to the "bluplayer" Bluetooth audio project.

## License

MIT — see [LICENSE](LICENSE).
