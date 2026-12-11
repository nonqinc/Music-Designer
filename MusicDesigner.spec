# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 設定（Windows 用 onedir ビルド）
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_dynamic_libs

root = Path(SPECPATH)

datas = [(str(root / "assets"), "assets")]
datas += collect_data_files("verovio")
datas += collect_data_files("pykakasi")
datas += collect_data_files("homr")
datas += collect_data_files("rapidocr")
# music21: コーパス（大容量の曲データ）は除外
datas += [d for d in collect_data_files("music21") if "corpus" not in d[0].replace("\\", "/")]

binaries = []
fs_bin = root / "fluidsynth" / "bin"
if fs_bin.is_dir():
    for f in fs_bin.iterdir():
        if f.suffix.lower() == ".dll":
            binaries.append((str(f), "fluidsynth/bin"))
binaries += collect_dynamic_libs("lameenc")

hidden = collect_submodules("music21", filter=lambda n: ".corpus" not in n and ".test" not in n)
hidden += collect_submodules("pykakasi")
hidden += collect_submodules("onnxruntime")
hidden += collect_submodules("homr")
hidden += collect_submodules("rapidocr")
hidden += ["win32com", "win32com.client", "pythoncom", "pywintypes"] if os.name == "nt" else []
hidden += ["cv2", "pypdfium2", "omegaconf", "colorlog", "pyclipper", "shapely"]
binaries += collect_dynamic_libs("onnxruntime")
hidden += ["scipy.signal", "lameenc", "soundfile", "sounddevice", "mido", "verovio", "mido.backends.rtmidi", "rtmidi"]

a = Analysis(
    ["main.py"],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "PyQt5", "PyQt6", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MusicDesigner",
    icon=str(root / "assets" / "icon.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="MusicDesigner", upx=False)
