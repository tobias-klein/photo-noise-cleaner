import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all


root = Path(SPECPATH).resolve().parents[2]
datas = []
binaries = []
hiddenimports = ["denoise_gui", "denoise_worker"]
for package in ("PySide6", "cv2", "numpy", "piqa", "torch", "torchvision", "yaml"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

analysis = Analysis(
    [str(root / "src/windows_launcher.py")],
    pathex=[
        str(root / "src"),
        str(root / "nind-denoise/src"),
        str(root / "nind-denoise/src/nind_denoise"),
    ],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="PhotoNoiseCleaner",
    icon=os.environ["PHOTO_NOISE_WINDOWS_ICON"],
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    analysis.binaries,
    analysis.datas,
    name="PhotoNoiseCleaner",
)
