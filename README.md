<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/distrohopper-wordmark-dark.svg">
    <img src="docs/assets/distrohopper-wordmark.svg" alt="DistroHOPper" width="440">
  </picture>
</p>

<p align="center"><strong>Change Linux distribution without starting from scratch.</strong></p>

DistroHOPper backs up your apps, settings, keys and files and brings them to another distribution or computer: it translates package names, moves profiles between Flatpak, Snap and native versions, merges shell files and tells you what still needs to be done manually. Back up to a disk or an SSH server, or transfer directly between computers, with a preview before every restore.

<p align="center"><img src="docs/assets/screenshot-overview.png" alt="DistroHOPper overview: latest backup, scheduled backups and computer details" width="820"></p>

This is version 3 of the program originally called Migrazione Linux: one engine for the graphical interface, terminal and scheduled backups.

## Getting started

Download **DistroHOPper-x86_64.AppImage** from [Releases](https://github.com/Bl4ckk98/DistroHOPper/releases). Python and Qt are included, and it also works on immutable systems. It requires Linux x86_64 with glibc 2.34 or newer; see [Building the executable](#building-the-executable) for distribution compatibility.

```sh
chmod +x DistroHOPper-x86_64.AppImage
./DistroHOPper-x86_64.AppImage
```

If FUSE is unavailable, run `./DistroHOPper-x86_64.AppImage --appimage-extract-and-run`. To check the download, put `SHA256SUMS` in the same folder and run `sha256sum -c SHA256SUMS`. These are development builds; each release identifies its source commit.

Running from source requires Python 3.11 or later:

```sh
python3 -m venv --clear .venv
.venv/bin/python -m pip install '.[gui]'
.venv/bin/distrohopper
```

Create the environment with the Python installation of the system where you will run it. A `.venv` created inside a Flatpak editor (such as VS Code from Flathub) uses a different Python and cannot find its packages from the host terminal, causing errors such as `No module named PyInstaller`. In that case, recreate it with `--clear` from a host terminal.

To add the program to your applications menu, run `distrohopper menu install`, or use **Settings → Applications menu**. With the AppImage, run `./DistroHOPper-x86_64.AppImage menu install`. Keep the file in a permanent location before installing the menu entry or enabling scheduled backups: both refer to that file.

Without a desktop session, the command displays help. `distrohopper gui` explicitly opens the window. Run the program as a regular user: it asks for the administrator password when an option requires system changes.

You can also use the portable executable produced by `tools/build-portable.sh`, without installing Python or PySide6 on the destination computer. When you make a local backup from the portable program, the executable is saved in a folder beside the backup, with the suffix `.program`, together with restic if available. When running as an AppImage, the complete AppImage is saved. The system tools listed below are still required for their respective features. Check [build compatibility](docs/development.md) before moving the ELF executable to another system.

## Your first backup

1. Open **Back up** and choose a disk, folder or SSH server.
2. Select individual apps and folders; expand a personal folder to select only certain subfolders, at any depth. The inspector explains each item, and the total shows how much space is needed.
3. If you use restic, choose the repository password. With a mirror backup, you can encrypt keys and system data separately.
4. Review the summary. You can save your choices as a job and repeat the backup daily, weekly or monthly.
5. Start the backup. The steps, messages and log show what is happening. The report remains in **History** and can be exported as HTML or JSON.

A backup on another disk also protects against formatting the source disk. A folder on the same disk does not provide that protection.

## Building the executable

On any distribution, including immutable systems (Bazzite, Silverblue, Kinoite, Aurora, Bluefin), with podman or Docker:

```sh
tools/build-portable.sh
./dist/distrohopper
```

The build runs in an AlmaLinux 9 container and installs nothing on the host. The first run downloads about 400 MB, cached in `~/.cache/distrohopper-build` for later builds. The resulting `dist/distrohopper` works on distributions with glibc 2.34 or newer: Ubuntu 22.04 and later, Debian 12, Fedora, RHEL 9, Arch, CachyOS and openSUSE Tumbleweed. It does not work on Debian 11 or openSUSE Leap 15.

To include restic in the executable, run `DISTROHOPPER_RESTIC=/path/to/restic tools/build-portable.sh`.

Without a container, using the system Python:

```sh
tools/build-portable.sh --native
```

This is faster, but the executable requires a glibc version at least as recent as the build system's. Other build modes and checks are covered in the [development guide](docs/development.md).

To build the AppImage, with `curl` and `sha256sum` available:

```sh
tools/build-appimage.sh                 # build in AlmaLinux 9, then package
# Or, after building dist/distrohopper:
tools/build-appimage.sh --skip-build
# Or build and package with the system Python (same glibc restriction as above):
tools/build-appimage.sh --native
```

The outputs are `dist/DistroHOPper-x86_64.AppImage` and `dist/SHA256SUMS`. The script downloads pinned versions of appimagetool and the AppImage runtime, verifies their SHA256 checksums and caches them in `~/.cache/distrohopper-build/appimage` (under `$XDG_CACHE_HOME` when set). Packaging does not require FUSE. AppImage builds currently support x86_64 only.

## Automatic releases

The [Validate and release workflow](.github/workflows/test.yml) runs on every push to any branch or tag. It also checks pull requests and can be started manually from **Actions → Validate and release → Run workflow**.

1. Run lint, formatting checks and the test suite, then build the Python distributions.
2. If validation passes, build the portable executable in AlmaLinux 9 and package it as an AppImage.
3. Check that the packaged CLI, helper and offscreen GUI start, without requiring FUSE.
4. Publish a GitHub **prerelease** with the AppImage, `SHA256SUMS`, source commit and build log link.

Each run gets a unique tag, such as `build-42-1-abcdef0`: workflow run number, attempt number and abbreviated commit hash. A rerun creates its own release. Releases are kept separately, so a newer push does not overwrite an older build. These development builds do not replace a stable release as GitHub's **Latest** release.

Pull requests and branch or tag deletions do not publish releases. If validation, packaging or the startup check fails, no release is published. A push containing several commits produces one release for its final commit. The workflow uses GitHub's automatic `GITHUB_TOKEN` with `contents: write` for the release job; no personal access token or extra repository secret is needed. It becomes active once these changes are committed and pushed to GitHub, provided GitHub Actions and workflow write permissions are allowed for the repository.

<p align="center"><img src="docs/assets/screenshot-content.png" alt="Choosing backup content, with sizes and an explanation of each item" width="820"></p>

## Choosing a backup format

| Format | When to use it | Protection and versions |
| --- | --- | --- |
| Mirror, using rsync | Linux file systems and browsable folders | Ordinary data is unencrypted; changed or deleted files are kept for the last 3 runs that changed them |
| restic repository | NTFS, exFAT, SSH or full encryption | Fully encrypted, deduplicated and incremental; choose which version to restore |
| Direct transfer | Two computers on the same network | TLS connection with a one-time code; the received backup is an unencrypted local mirror |

**Automatic** chooses a mirror on Linux file systems and restic on other file systems. Over SSH, it prefers restic when available. FAT32 is not supported.

The program cannot recover your restic password. Scheduling encrypted repositories requires saving it in the session keyring. The GUI does not fall back to a plain-text password file. Without a keyring, you can run backups manually; the internal API permits a private password file only with the caller's explicit consent.

## Restoring

On the new system, open **Restore**, choose the backup and unlock it if needed. With restic, you can choose a version. The program compares the backup with the current system and suggests compatible programs, profiles and settings.

**Preview** shows the operations without applying them. Close browsers and other apps before the actual restore. Replaced home files remain in the history and can be put back with **Undo this restore**. Undo covers replaced home files: it does not uninstall packages, revert administrative settings or remove files created by the restore.

Imported schedules are disabled after a restore. Enable them again once you have checked the new system.

## Network transfer

On the new computer, choose **Transfer → Receive here**. On the old one, choose **Send this computer**, select the recipient and enter the displayed code. Then choose the content to send. The recipient keeps a local backup that you can restore later.

Automatic discovery requires UDP port 47811; receiving uses TCP port 47810 or the available port shown in the interface. You can enter the address manually. The program does not change the firewall. The default destination is `~/.local/share/distrohopper/received/`.

## What gets transferred

Home settings, Flatpak data, browser and app profiles, shell configuration and dotfiles, personal folders, Steam saves and libraries, SSH and GPG keys, keyrings, Wi-Fi and VPN settings, containers and volumes, lists of packages and tools, and selected system settings. Availability depends on what is installed and the permissions granted.

**AppImages.** These are included with their containing folder (such as `~/Applications`, `~/AppImages` or `~/.local/bin`), their settings with app settings, and their menu and autostart entries with `~/.local/share` and `~/.config`. Paths are updated if the home directory changes location. The backup warns when an AppImage is in an excluded folder. During a restore, it suggests the FUSE 2 library, which most AppImages require and some distributions do not install by default (`fuse2` on Arch and CachyOS).

A client such as Nextcloud can remain signed in: accounts and synced folders are stored in `~/.config/Nextcloud`, the access token in KDE Wallet or GNOME Keyring, and the sync state in the synced folder itself. To preserve this state, select three items: settings, keys and passwords (with the same login password, the wallet unlocks automatically), and the synced folder. Without the folder, the client downloads it again from the server; without the wallet, it asks you to sign in again.

Package tables distinguish Fedora, Arch, Debian and openSUSE, and also detect image-based Fedora systems.

Desktop settings travel with the settings section: KDE Plasma (`~/.config`, `~/.local/share/plasma`, `~/.local/state`), GNOME, Cinnamon and MATE (dconf, reloaded during restore), Xfce, LXQt, Hyprland and Sway (their folders in `~/.config`), and user themes, icons and fonts. Among system settings, the restore also offers the desktop and login screen keyboard layout, the user's login screen picture, and your modified SDDM, GDM and LightDM configurations. These last configurations are not selected by default because themes and options differ between distributions. If the new system uses another desktop, the restore points this out: the settings are transferred but take effect after installing that desktop. Package names and known profiles are translated using [extensible tables](docs/architecture.md). This does not make all drivers or configuration formats interchangeable: the report lists any operations that must be completed manually.

On btrfs, you can freeze the home directory with a read-only snapshot. On other file systems, close apps that write data during the backup. A snapshot does not include the contents of nested subvolumes.

## Feature requirements

| Tool | Feature |
| --- | --- |
| rsync | Writing mirrors; also required on the server for an SSH mirror |
| restic ≥ 0.16 | Encrypted repositories; downloadable from Settings with SHA256 verification |
| openssh-client | SSH destinations, using a key and an already verified host |
| openssl | Temporary certificate for direct transfer |
| gpg | Separate encryption of sensitive mirror data |
| btrfs-progs | btrfs snapshots |
| polkit / pkexec or sudo | Selected administrative operations |
| secret-tool and a Secret Service keyring | Passwords for encrypted scheduled jobs |
| systemd user services | Scheduling; other features do not require timers |

Flatpak, podman, Docker, Homebrew and other managers are needed only for their respective categories.

The interface is available in English and Italian and follows the system language. You can choose it in **Settings → Language**; language and theme changes take effect immediately, without restarting. If an operation is running, the change takes effect when it finishes.

## Terminal

```sh
distrohopper inventory --fast
distrohopper backup --to /path/to/disk --backend mirror --no-secrets
distrohopper backup --to ssh://user@server/srv/backups --backend restic --password-file /path/to/password
distrohopper copies /path/to/disk
distrohopper preview --from /path/to/disk
distrohopper restore --from /path/to/disk
distrohopper verify --from /path/to/disk --read-percent 5
distrohopper jobs list
distrohopper history
distrohopper receive
```

Use `--select SECTION/ITEM` and `--exclude SECTION/ITEM` to change the selection; `inventory` displays the identifiers. `--no-secrets` excludes sensitive categories. For restic, `restore --snapshot-id ID` chooses a metadata snapshot. Each command provides details with `--help`.

## Guides and verification

- [Architecture and customisation](docs/architecture.md)
- [Development, builds and checks](docs/development.md)
- [Recovered work and validation limits](docs/handoff.md)
- [Verification results](docs/verification.md)

Version 2 backups are recognised by reading their manifest as data, without executing it. Restoring v2 backups is not implemented in v3.

The Overpass and Overpass Mono fonts are distributed under their [SIL Open Font License](src/distrohopper/gui/fonts/OFL-Overpass.txt).
