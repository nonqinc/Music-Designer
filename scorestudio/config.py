"""設定の保存・読み込みとパス解決。"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, asdict, field
from pathlib import Path

APP_NAME = "MusicDesigner"
APP_TITLE = "Music Designer"
VERSION = "0.1.0"

SAMPLE_RATES = [44100, 48000, 88200, 96000, 176400, 192000]


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[1]


def exe_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return app_dir()


def user_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_soundfonts() -> list[Path]:
    dirs = [exe_dir() / "soundfonts", app_dir() / "soundfonts", user_dir() / "soundfonts",
            Path("/usr/share/sounds/sf2"), Path("/usr/share/soundfonts")]
    seen, res = set(), []
    for d in dirs:
        if d.is_dir():
            for f in sorted(d.glob("*.sf[23]")):
                r = f.resolve()
                if r not in seen and r.is_file():
                    seen.add(r)
                    res.append(f)
    res.sort(key=lambda p: -p.stat().st_size)  # 大きい（高品質）順
    return res


@dataclass
class Settings:
    device_name: str = ""        # 出力デバイス名（空=既定）
    device_api: str = ""
    sample_rate: int = 48000
    exclusive: bool = False      # WASAPI 排他モード
    blocksize: int = 512
    soundfont: str = ""
    wav_depth: str = "24bit"
    mp3_kbps: int = 320
    last_dir: str = ""
    octave: int = 4
    recent: list = field(default_factory=list)
    ai_provider: str = "claude"
    ai_keys: dict = field(default_factory=dict)     # {"claude": "...", ...}（この PC の設定フォルダにのみ保存）
    ai_models: dict = field(default_factory=dict)   # {"claude": "claude-sonnet-5-5", ...}
    ai_model_lists: dict = field(default_factory=dict)   # 取得したモデル一覧（次に開いたときも出す）
    ai_panel: bool = True
    voicevox_url: str = "http://127.0.0.1:50021"
    voicevox_exe: str = ""        # run.exe の場所（空=自動で探す）
    voicevox_teacher: int = 0     # 音程ガイド用スタイルID（0=自動）
    midi_in: str = ""             # MIDIキーボード（空=使わない）
    mic_name: str = ""            # 録音に使うマイク（空=既定）
    tutorial_seen: bool = False   # 初回のチュートリアルを出した
    tutorial_startup: bool = False  # 起動のたびにチュートリアルの案内を出す

    @classmethod
    def load(cls) -> "Settings":
        p = user_dir() / "settings.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        except Exception:
            return cls()

    def save(self):
        try:
            (user_dir() / "settings.json").write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    def resolve_soundfont(self) -> str | None:
        if self.soundfont and Path(self.soundfont).is_file():
            return self.soundfont
        sfs = find_soundfonts()
        return str(sfs[0]) if sfs else None
