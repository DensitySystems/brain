# Density Brain CLI

Version 0.1.0.

Copyright 2026 Density Systems. Licensed under the [Apache License, Version 2.0](LICENSE).

Density Brain is a terminal client. The command is `brain`. It opens on an animated home screen. From there you sign in, start a thread, return to an old thread, or open a project.

The client stays on this computer for its own screens, threads, and files. A signed-in chat is sent to Density Brain through the public hub. This repository is that client. It does not include the hub.

It needs a real terminal. `brain --preview` prints the home picture and the home hints, then stops. If you start it somewhere that is not a terminal, it prints that same picture and tells you to open a terminal.

## Requirements

- Python 3.11 or newer
- A terminal large enough to draw the home screen
- On Windows, PowerShell 5.1 or newer, and the window library the installer adds

Opening a project leaves Brain and runs `grok` in that folder. That step needs `grok` on your PATH. Chat does not.

## Install on Linux

From this folder:

```sh
sh install/install.sh
```

The program is copied to `~/.local/lib/brain`. The command is `~/.local/bin/brain`. If that bin folder is not on your PATH, add it, then open a new terminal. Running the installer again replaces the program and leaves your sign-in and threads in place.

`PREFIX` chooses a different install root. `PREFIX=/usr/local sh install/install.sh` needs permission to write there.

## Install on Windows

From this folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

The program is copied to `%LOCALAPPDATA%\Brain`. A `brain.cmd` launcher is placed there and that folder is added to your user PATH. Open a new terminal before you run `brain`. Running the installer again replaces the program and leaves your sign-in and threads in place.

## Run

```sh
brain
```

Make the window large enough to work in. If it is too small, Brain only says `Window is too small`.

## Home screen

Blue rain falls behind a blue brain. The word Density is drawn in gold over the brain. A gold badge toward the lower left reads:

```
Density Brain CLI v0.1.0
densitysystems.tech
github.com/densitysystems/
```

The badge is text, not a button. It is on the home screen and on the lists. It is not on the chat screen, and it is not on the sign-in cards.

Hotkeys stay along the bottom:

```
^N  new thread     ^R  old thread     ^P  open project
```

`^` means Ctrl. On the last line you type. Enter starts a thread when the line has text. Enter on an empty line does nothing.

When this device is signed out, the last line starts with `[ sign in ]`. Tab, or the left and right arrows, moves between that label and the typing line. Enter on `[ sign in ]` opens the sign-in card.

## Sign in

A new thread needs a sign-in. Sending a line while signed out needs one. Reading old threads and opening a project do not.

The card offers an 8-digit code, or an API key and client ID. For the code, sign in at Account Centre on https://densitysystems.tech, open Secrets, then OAuth, and enter the code Brain shows. Either choice signs this device in. The sign-in ends after 7 days without use. Opening Brain so that it can reach the site counts as use. Sending a line counts as use.

There is no sign-out key. Remove the device file in the app home to sign this device out the next time Brain looks.

## How the client reaches Brain

Sign-in is checked with Account Centre at https://densitysystems.tech. After the device is signed in, a chat line is sent to the hub at https://mcp.densitylabs.tech/mcp. The sign-in is what lets an answer through. The client does not print the device key.

`BRAIN_ACCOUNT_ORIGIN` can name another http or https site for Account Centre. If the value is not an http or https address, Brain keeps https://densitysystems.tech.

An answer may read and write files in the folder where the program is installed. It does not run commands, use the web, or start other agents.

## App home

Brain keeps its own home, separate from the install folder.

| System | Home |
| --- | --- |
| Linux | `~/.config/brain` |
| Windows | `%USERPROFILE%\.config\brain` |

That home holds `config.toml`, the device file `cli-device.json`, the thread logs, and the seed files. `config.toml` names the hub address above. The seeds are the instructions a thread starts from. They are written the first time they are missing, and they are not shown in the chat. Edit them to change the next answer.

`BRAIN_HOME` moves the whole home.

## Chat and old threads

Ctrl+N starts a blank thread. Your lines sit in a blue block. Answers sit in a quieter block. Neither block is named. While an answer is on the way the canvas shows `...`.

Ctrl+R lists only this app's threads, newest first, up to 40. The top row is `..`, which returns home. The title of a thread is the first line you sent.

Ctrl+P lists project folders under `~/agentic/projects` and, on Windows, under `%USERPROFILE%\agentic\projects`. Enter opens the highlighted project in `grok` and leaves Brain.

Ctrl+C or Ctrl+Q quits. A reply that has not finished is not kept. Lines already sent are kept.

## Remove

On Linux, delete `~/.local/bin/brain` and `~/.local/lib/brain`. On Windows, delete `%LOCALAPPDATA%\Brain` and remove that folder from your user PATH. The app home is left in place until you delete it yourself.
