# Density Brain CLI

Version 0.1.0.

Copyright 2026 Density Systems. Licensed under the [Apache License, Version 2.0](LICENSE).

`brain` is a terminal client. Screens and files stay on this computer. Sign in at https://densitysystems.tech. A signed-in chat is sent to https://mcp.densitylabs.tech/mcp.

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
