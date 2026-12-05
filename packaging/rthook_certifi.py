import os
import sys
from pathlib import Path

CA_BUNDLE = Path(sys._MEIPASS) / "certifi" / "cacert.pem"
if CA_BUNDLE.is_file():
    os.environ.setdefault("SSL_CERT_FILE", str(CA_BUNDLE))
