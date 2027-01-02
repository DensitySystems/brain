# Density Brain CLI

Version 0.3.7.

Copyright 2026 Density Systems. Licensed under the [Apache License, Version 2.0](LICENSE).

`brain` is a terminal client. Sign in at https://densitysystems.tech. A signed-in chat is sent to https://mcp.densitylabs.tech/mcp. Threads are kept on this computer. When a folder is open, its file names and the files Brain reads are sent with the chat.

Python 3.11 or newer is required. On Windows the installer also adds the window library.

## Install on Linux

From this folder:

```sh
sh install/install.sh
```

The command is `~/.local/bin/brain`. If that folder is not on PATH, add it, then open a new terminal.

## Install on Windows

From this folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

The command is `%LOCALAPPDATA%\Brain\brain.cmd`. That folder is added to your user PATH. Open a new terminal, then run `brain`.

## Use

```sh
brain                                 # the screen
brain -C ~/site                       # with a folder; Brain asks before it changes a file
brain login                           # sign in with an 8-digit code
brain check                           # Account Centre and the hub, and why a path failed
brain ask "what is a mutex?"          # one answer, then exit
git diff | brain ask "review this"
brain ask --code "a bash loop" > x.sh # only the code
eval "$(brain completion bash)"       # tab completion; also zsh and fish
```

`brain --help` lists the rest. F1 lists the keys. To remove it, run the installer with `--uninstall` (Windows: `-Uninstall`).

If sign-in cannot connect, the screen names the reason: name not found, certificate not trusted, connection refused or blocked, or timed out. When the certificate is refused, it also names the issuer it was shown. If no code was made, it says so and does not ask for one. `brain check` prints one line for Account Centre and one line for the hub. It sends no key and no code. Certificate checking stays on, including the hostname. The program trusts the public root list, and on Windows the roots Windows has already stored, so a store that lacks the site's root can still check the site.

With no sign-in, the first thing Brain does is ask the hub to say hello, and it sends no key. The hub address is https://mcp.densitylabs.tech/mcp (a hello is also read at `/hello` on that host). Until that hello comes back, Brain says the hub is not answering hellos yet and signs in through https://densitysystems.tech. When the hub does answer, sign-in tries the hub first and Account Centre after it, with no setting to change.
