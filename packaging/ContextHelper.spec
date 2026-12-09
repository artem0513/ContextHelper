import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, SPECPATH)

from contexthelper.version import VERSION
from make_icon import NAME, PNG, convert

MAC = sys.platform == "darwin"
ICO, ICNS = convert(PNG, ROOT / "build" / "icon")
BUNDLE_ID = "io.github.artem0513.contexthelper"
MIN_MACOS = "14.0"
QT_UNUSED = ["Qt3DAnimation", "Qt3DCore", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender", "QtBluetooth",
             "QtCanvasPainter", "QtCharts", "QtDataVisualization", "QtDesigner", "QtGraphs", "QtGraphsWidgets",
             "QtHelp", "QtHttpServer", "QtLocation", "QtMultimedia", "QtMultimediaWidgets", "QtNetwork",
             "QtNetworkAuth", "QtNfc", "QtOpenGL", "QtOpenGLWidgets", "QtPdf", "QtPdfWidgets", "QtPositioning",
             "QtQml", "QtQuick", "QtQuick3D", "QtQuickControls2", "QtQuickTest", "QtQuickWidgets", "QtRemoteObjects",
             "QtScxml", "QtSensors", "QtSerialBus", "QtSerialPort", "QtSpatialAudio", "QtSql", "QtStateMachine",
             "QtSvgWidgets", "QtTest", "QtTextToSpeech", "QtUiTools", "QtWebChannel", "QtWebEngineCore",
             "QtWebEngineQuick", "QtWebEngineWidgets", "QtWebSockets", "QtWebView", "QtXml"]
EXCLUDES = [f"PySide6.{module}" for module in QT_UNUSED] + ["setuptools", "tkinter"]
QT_FOLDERS_UNUSED = {"generic", "networkinformation", "platforminputcontexts", "qmltooling", "tls", "translations"}
QT_NAMES_UNUSED = ("network", "opengl32sw", "pdf", "qml", "quick", "virtualkeyboard")
QT_OPENSSL = {"libcrypto-3-x64.dll", "libssl-3-x64.dll"}
CA_BUNDLE = collect_data_files("certifi", includes=["cacert.pem"]) if MAC else []
RUNTIME_HOOKS = [str(ROOT / "packaging" / "rthook_certifi.py")] if MAC else []


def needed(entry) -> bool:
    parts = [part.lower() for part in Path(entry[0]).parts]
    if parts[-1] in QT_OPENSSL:
        return False
    if parts[0] != "pyside6":
        return True
    return not QT_FOLDERS_UNUSED.intersection(parts) and not any(name in part for part in parts
                                                                  for name in QT_NAMES_UNUSED)


a = Analysis(
    [str(ROOT / "contexthelper" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=collect_dynamic_libs("onnxruntime"),
    datas=[(str(ROOT / "contexthelper" / "models"), "contexthelper/models"),
           (str(ROOT / "contexthelper" / "ui" / "icons"), "contexthelper/ui/icons"), (str(ROOT / "LICENSE"), "."),
           (str(ROOT / "THIRD_PARTY_NOTICES.md"), ".")] + collect_data_files("soundcard") + CA_BUNDLE,
    hiddenimports=["soundcard", "websockets.sync.client"],
    excludes=EXCLUDES,
    runtime_hooks=RUNTIME_HOOKS,
    noarchive=False,
)
a.binaries = [entry for entry in a.binaries if needed(entry)]
a.datas = [entry for entry in a.datas if needed(entry)]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    icon=str(ICNS if MAC else ICO),
    upx=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
if MAC:
    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=str(ICNS),
        bundle_identifier=BUNDLE_ID,
        version=VERSION,
        info_plist={
            "CFBundleName": NAME,
            "CFBundleDisplayName": NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": MIN_MACOS,
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": f"{NAME} listens to your microphone and the call sound (BlackHole) "
                                            "to transcribe the call and suggest what to say.",
        },
    )
