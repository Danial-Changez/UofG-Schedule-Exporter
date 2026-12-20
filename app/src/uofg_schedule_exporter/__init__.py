# Paths the modules share. app/res holds the Google client file, sign-in token,
# saved calendar ids and the exported .ics file. The term dates and the colours
# come from the extension folder beside app/.
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[2]
RES_DIR = APP_DIR / "res"
EXTENSION_DIR = APP_DIR.parent / "extension"
