"""Things on this computer: a clipboard, an editor, a bell, a shell and a browser.

`chat.notify` lives on `notify.SETTINGS` so the loader finds one copy.
"""

from .browser import open as open_url
from .clipboard import copy
from .editor import edit
from .notify import done
from .shell import from_key, run

__all__ = ["copy", "done", "edit", "from_key", "open_url", "run"]
