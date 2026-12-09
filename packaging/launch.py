"""Entry point of the installed app.

It lives outside the contexthelper package on purpose: PyInstaller puts the folder of the entry script on the
module path, and from inside the package contexthelper/secrets.py would hide the standard secrets module (the
websocket library of live text needs secrets.token_bytes).
"""
import sys

from contexthelper.app import main

if __name__ == "__main__":
    sys.exit(main())
