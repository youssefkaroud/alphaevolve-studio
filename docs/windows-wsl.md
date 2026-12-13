# Windows through WSL

AlphaEvolve Studio is a Linux program. On Windows it runs inside WSL 2, which
is a Linux kernel, so the workbench, its tests and the isolation backends
behave as they do on a Linux host. This note lists what to install, what is
different once it is installed, and what has not been tried.

## What to install

| Need | What it is for | Where |
| --- | --- | --- |
| WSL 2 with a distribution | the Linux environment | `wsl --install` in PowerShell, then `wsl --set-default-version 2` |
| Python 3.11 or newer | the workbench and its tests | the distribution's package manager |
| A JDK 17 | the web workbench and the score sidecar | the distribution's `openjdk-17-jdk`, or Temurin |
| Docker Desktop with WSL integration | candidate execution | Docker Desktop, Settings, Resources, WSL integration |
| `wslu` (optional) | `wslview`, which opens a local page in the Windows browser | the distribution's package manager |

WSL 1 is not enough. It has no user namespaces, so neither isolation backend
can run there.

## Install the workbench

Keep the checkout in the Linux filesystem. A Windows drive mounted under
`/mnt` keeps no file modes, so the 0600 key file and the 0700 ledger directory
are not private there. It is also a 9P network mount, and SQLite documents
that its WAL journal does not work over a network filesystem.

```bash
mkdir -p ~/src && cd ~/src
git clone https://github.com/youssefkaroud/alphaevolve-studio.git
cd alphaevolve-studio
git config core.autocrlf input
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-studio.txt
python3 studio.py validate
python3 -m pytest tests -q
```

`.gitattributes` pins every text file to LF, so the shell launchers keep
working even when the repository was first cloned with Windows Git.

## What is different

- **Opening a page.** A distribution has no browser. WSL forwards localhost,
  so the workbench at `http://127.0.0.1:8765` and the key page's address open
  in the Windows browser. `./run_local_studio.sh` and
  `python3 tools/secret_entry_server.py` open it by themselves, through
  `wslview`, `cmd.exe` or `powershell.exe`, whichever is installed. `--no-open`
  starts the server or the page without opening anything, and over SSH nothing
  is opened and the address is printed.
- **Docker.** With Docker Desktop's integration the `docker` command inside the
  distribution talks to the Windows daemon, and the containers are Linux
  containers on the WSL kernel. The namespace backend works on WSL 2 as well.
- **The gate.** `python3 studio.py doctor` prints the WSL version, whether the
  checkout is on a Windows drive, and what is still missing. It reports; it
  does not change a gate.
- **The terminal.** Windows Terminal renders the dashboard's plain text as any
  other terminal does, and hidden input works there.

## What has not been tried

No CI runner is a WSL machine, and this note was written on a Linux host. The
detection code is unit-tested against recorded kernel releases, mount tables
and program lookups in `tests/test_studio_platform.py`. The behaviour of WSL
itself that this note describes has not been observed on Windows hardware by
this project. Native Windows, without WSL, is not supported: the launchers are
Bash scripts, and the isolation backends need Linux namespaces or Docker.
