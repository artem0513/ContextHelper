# Third-party notices

ContextHelper itself is licensed under the MIT License (see `LICENSE`).

The Windows installer and the macOS app bundle also contain the third-party components listed below. Each
remains under its own license. The versions are the ones pinned for the 0.5.2 builds.

| Component | Version | License | Source |
|---|---|---|---|
| Python runtime | 3.13 | PSF License Agreement | https://www.python.org/ |
| Qt for Python: PySide6, PySide6-Essentials, PySide6-Addons, shiboken6 | 6.12.1 | LGPL-3.0-only (also offered under GPL-2.0/3.0) | https://code.qt.io/cgit/pyside/pyside-setup.git |
| Qt libraries (bundled by PySide6) | 6.12 | LGPL-3.0-only | https://download.qt.io/official_releases/qt/ |
| NumPy (and its bundled libraries) | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | https://github.com/numpy/numpy |
| ONNX Runtime | 1.32.0 | MIT | https://github.com/microsoft/onnxruntime |
| flatbuffers (ONNX Runtime dependency) | 25.12.19 | Apache-2.0 | https://github.com/google/flatbuffers |
| protobuf (ONNX Runtime dependency) | 7.36.2 | BSD-3-Clause | https://github.com/protocolbuffers/protobuf |
| packaging (ONNX Runtime dependency) | 26.4 | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |
| SoundCard | 0.4.6 | BSD-3-Clause | https://github.com/bastibe/SoundCard |
| cffi (SoundCard dependency) | 2.1.1 | MIT-0 | https://github.com/python-cffi/cffi |
| pycparser (cffi dependency) | 3.12 | BSD-3-Clause | https://github.com/eliben/pycparser |
| websockets | 17.4 | BSD-3-Clause | https://github.com/python-websockets/websockets |
| certifi (macOS build only) | 2026.11.20 | MPL-2.0 | https://github.com/certifi/python-certifi |
| Silero VAD model (`contexthelper/models/silero_vad.onnx`) | from silero-vad 6.3 | MIT, see `contexthelper/models/LICENSE-silero-vad.txt` | https://github.com/snakers4/silero-vad |
| WeSpeaker CAM++ speaker model trained on VoxCeleb (`contexthelper/models/wespeaker_en_voxceleb_CAM++.onnx`, ONNX export by sherpa-onnx) | sherpa-onnx release "speaker-recongition-models" | CC BY 4.0, see `contexthelper/models/LICENSE-wespeaker-campplus.txt` | https://github.com/wenet-e2e/wespeaker |
| Lucide icons (`contexthelper/ui/icons/*.svg`, from lucide-react) | 0.468.0 | ISC, see `contexthelper/ui/icons/LICENSE-lucide.txt` | https://github.com/lucide-icons/lucide |
| PyInstaller bootloader | 6.22.3 | GPL-2.0-or-later with the PyInstaller bootloader exception | https://github.com/pyinstaller/pyinstaller |

## Qt / PySide6 (LGPL-3.0)
Qt and PySide6 are used unmodified and are shipped as separate dynamic libraries next to the application
(Windows: the installation folder; macOS: `ContextHelper.app/Contents/Frameworks`). You may replace them
with your own builds of the same versions. The full license texts are at
https://www.gnu.org/licenses/lgpl-3.0.html and https://www.gnu.org/licenses/gpl-3.0.html; the corresponding
source code is available from the links in the table. On request we will provide a copy of that source.

## PyInstaller bootloader
The bootloader that starts the bundled application is distributed under the GPL with an exception that allows
it to be used with programs under any license: https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt

## Build-only tools (not shipped)
Pillow (MIT-CMU) converts the icon at build time, Inno Setup builds the Windows installer, and pytest runs the
tests. None of them is included in the installers.

## Services used at run time (not bundled)
- OpenAI speech-to-text API (`gpt-transcribe`), with your own OpenAI API key, for speech recognition only.
- Claude Code CLI, installed separately and signed in with your own Claude subscription.
