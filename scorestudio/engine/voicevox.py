"""VOICEVOX（歌声合成）連携。

VOICEVOX エンジンは HTTP サーバー（既定 127.0.0.1:50021）。
  POST /sing_frame_audio_query?speaker=<ガイド>  … 楽譜(Score) → 音声クエリ
  POST /frame_synthesis?speaker=<歌い手>          … 音声クエリ → WAV
  GET  /singers                                   … 歌い手一覧（type: sing / singing_teacher / frame_decode）
楽譜の先頭は必ず休符。フレームレートは 93.75Hz。歌詞はひらがな/カタカナ 1 モーラ。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

from .model import Note, Song, Track

FRAME_RATE = 93.75
PAD_FRAMES = 15            # 各フレーズの前後の休符
GAP_SPLIT_SEC = 1.5        # これ以上休みがあればフレーズを分ける
MAX_NOTES_PER_CHUNK = 60
DEFAULT_LYRIC = "ラ"
DEFAULT_URL = "http://127.0.0.1:50021"
DOWNLOAD_URL = "https://voicevox.hiroshiba.jp/"


class VoicevoxError(Exception):
    pass


# ================= 歌詞 → モーラ =================
_SMALL = set("ャュョァィゥェォヮ")
_KATA_RANGE = (0x30A1, 0x30F6)


def _to_katakana(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        out.append(chr(o + 0x60) if 0x3041 <= o <= 0x3096 else ch)
    return "".join(out)


def to_kana(text: str) -> str:
    """漢字まじりの歌詞 → ひらがな/カタカナだけにする（pykakasi があれば漢字も読む）。"""
    text = text.replace("\r", "")
    try:
        import pykakasi
        kks = pykakasi.kakasi()
        text = "".join(x["hira"] if x["hira"] else x["orig"] for x in kks.convert(text))
    except Exception:
        pass
    return text


def split_moras(text: str) -> list[str]:
    """歌詞を 1 モーラずつ（カタカナ）に分ける。かな以外（記号・空白・改行）は読み飛ばす。"""
    kata = _to_katakana(to_kana(text))
    moras: list[str] = []
    for ch in kata:
        o = ord(ch)
        if ch in _SMALL and moras:
            moras[-1] += ch
        elif _KATA_RANGE[0] <= o <= _KATA_RANGE[1] or ch in "ー":
            moras.append(ch)
        # それ以外は無視
    return moras


def melody_notes(track: Track) -> list[Note]:
    """歌になる音符（同じ開始位置は最高音のみ、時間順）。"""
    best: dict[float, Note] = {}
    for n in track.notes:
        k = round(n.start, 4)
        if k not in best or n.pitch > best[k].pitch:
            best[k] = n
    return [best[k] for k in sorted(best)]


def assign_lyrics(track: Track, text: str) -> tuple[int, int]:
    """歌詞を音符に順番に割り当てる。戻り値: (割り当てた数, 余った音節数)。"""
    moras = split_moras(text)
    for n in track.notes:
        n.lyric = ""
    notes = melody_notes(track)
    k = 0
    for n in notes:
        if k >= len(moras):
            break
        n.lyric = moras[k]
        k += 1
    return k, max(0, len(moras) - len(notes))


def track_lyrics_text(track: Track) -> str:
    return "".join(n.lyric for n in melody_notes(track))


# ================= 楽譜（Score）づくり =================
def _frame(sec: float) -> int:
    return int(round(sec * FRAME_RATE))


def build_chunks(song: Song, track: Track) -> list[dict]:
    """フレーズごとの Score と、そのフレーズの再生開始時刻(秒)。"""
    notes = melody_notes(track)
    if not notes:
        return []
    # 重なりを切る
    spans = []
    for i, n in enumerate(notes):
        s = song.beats_to_seconds(n.start)
        e = song.beats_to_seconds(n.end)
        if i + 1 < len(notes):
            e = min(e, song.beats_to_seconds(notes[i + 1].start))
        if e - s < 1.0 / FRAME_RATE:
            e = s + 1.0 / FRAME_RATE
        spans.append((s, e, n))
    groups, cur = [], [spans[0]]
    for sp in spans[1:]:
        if sp[0] - cur[-1][1] >= GAP_SPLIT_SEC or len(cur) >= MAX_NOTES_PER_CHUNK:
            groups.append(cur)
            cur = [sp]
        else:
            cur.append(sp)
    groups.append(cur)
    chunks = []
    for g in groups:
        score = [{"key": None, "frame_length": PAD_FRAMES, "lyric": ""}]
        prev_f = _frame(g[0][0])
        for s, e, n in g:
            fs, fe = _frame(s), max(_frame(s) + 1, _frame(e))
            if fs > prev_f:
                score.append({"key": None, "frame_length": fs - prev_f, "lyric": ""})
            score.append({"key": int(n.pitch), "frame_length": fe - fs,
                          "lyric": n.lyric or DEFAULT_LYRIC})
            prev_f = fe
        score.append({"key": None, "frame_length": PAD_FRAMES, "lyric": ""})
        t0 = _frame(g[0][0]) / FRAME_RATE - PAD_FRAMES / FRAME_RATE
        chunks.append({"notes": score, "start_sec": t0})
    return chunks


# ================= 通信 =================
def _req(url: str, body=None, timeout=60, raw=False):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            return b if raw else json.loads(b.decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise VoicevoxError(f"VOICEVOX がエラーを返しました（{e.code}）\n{detail}") from None
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
        raise VoicevoxError(f"VOICEVOX に接続できません: {getattr(e, 'reason', e)}") from None


def find_engine_exe(hint: str = "") -> Path | None:
    cands = []
    if hint:
        cands.append(Path(hint))
    la = os.environ.get("LOCALAPPDATA")
    pf = os.environ.get("ProgramFiles")
    for base in (la and Path(la) / "Programs", pf and Path(pf)):
        if base:
            cands += [base / "VOICEVOX" / "vv-engine" / "run.exe", base / "VOICEVOX" / "run.exe"]
    for c in cands:
        if c.is_file():
            return c
    return None


class Service:
    """VOICEVOX エンジンへの接続を 1 か所にまとめる（設定・自動起動・キャッシュ）。"""

    def __init__(self):
        self.url = DEFAULT_URL
        self.exe_hint = ""
        self.teacher = 0
        self._proc: subprocess.Popen | None = None
        self._cache: dict[str, np.ndarray] = {}
        self._cache_sr: dict[str, int] = {}
        self._lock = threading.Lock()
        self._teacher_auto: int | None = None

    def configure(self, url: str = "", exe: str = "", teacher: int = 0):
        url = (url or DEFAULT_URL).rstrip("/")
        if url != self.url:
            self._teacher_auto = None
        self.url, self.exe_hint, self.teacher = url, exe or "", int(teacher or 0)

    # ---- 接続 ----
    def version(self, timeout=2) -> str | None:
        try:
            v = _req(self.url + "/version", timeout=timeout)
            return str(v)
        except VoicevoxError:
            return None

    def ensure_running(self, wait_sec: int = 90, progress=None, cancel=None) -> None:
        if self.version() is not None:
            return
        exe = find_engine_exe(self.exe_hint)
        if exe is None:
            raise VoicevoxError(
                "VOICEVOX が見つかりません。\n"
                f"VOICEVOX（無料）をインストールして一度起動するか、設定でエンジン(run.exe)の場所を指定してください。\n{DOWNLOAD_URL}")
        if self._proc is None or self._proc.poll() is not None:
            port = urllib.parse.urlparse(self.url).port or 50021
            flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
            try:
                self._proc = subprocess.Popen([str(exe), "--host", "127.0.0.1", "--port", str(port)],
                                              cwd=str(exe.parent), creationflags=flags,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as e:
                raise VoicevoxError(f"VOICEVOX エンジンを起動できません: {e}") from None
        t0 = time.time()
        while time.time() - t0 < wait_sec:
            if cancel is not None and cancel.is_set():
                raise InterruptedError()
            if self.version() is not None:
                return
            if self._proc.poll() is not None:
                raise VoicevoxError("VOICEVOX エンジンがすぐに終了しました。VOICEVOX 本体を起動してから再試行してください。")
            if progress:
                progress(min(0.95, (time.time() - t0) / wait_sec))
            time.sleep(0.5)
        raise VoicevoxError("VOICEVOX エンジンの起動が間に合いませんでした。VOICEVOX 本体を起動してから再試行してください。")

    def shutdown(self):
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        self._proc = None

    # ---- 歌い手 ----
    def singers(self) -> list[dict]:
        """[{id, label, character, type}]"""
        data = _req(self.url + "/singers", timeout=15)
        out = []
        for sp in data:
            for st in sp.get("styles", []):
                out.append({"id": int(st["id"]), "character": sp["name"],
                            "label": f"{sp['name']}（{st['name']}）", "type": st.get("type", "")})
        return out

    def voices(self) -> list[dict]:
        """歌わせる相手として選べるもの（frame_decode）。"""
        return [s for s in self.singers() if s["type"] == "frame_decode"]

    def teacher_id(self) -> int:
        if self.teacher:
            return self.teacher
        if self._teacher_auto is None:
            all_ = self.singers()
            pick = [s for s in all_ if s["type"] == "singing_teacher"] or [s for s in all_ if s["type"] == "sing"]
            if not pick:
                raise VoicevoxError("音程を作るための歌声スタイル（singing_teacher）が見つかりません。VOICEVOX を最新版にしてください。")
            self._teacher_auto = pick[0]["id"]
        return self._teacher_auto

    # ---- 合成 ----
    def synth_chunk(self, notes: list[dict], voice: int) -> tuple[np.ndarray, int]:
        key = hashlib.sha1(json.dumps([notes, voice, self.teacher], sort_keys=True).encode()).hexdigest()
        with self._lock:
            if key in self._cache:
                return self._cache[key], self._cache_sr[key]
        teacher = self.teacher_id()
        q = _req(f"{self.url}/sing_frame_audio_query?speaker={teacher}", {"notes": notes}, timeout=120)
        wav = _req(f"{self.url}/frame_synthesis?speaker={int(voice)}", q, timeout=300, raw=True)
        import soundfile as sf
        a, sr = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
        mono = a.mean(axis=1) if a.shape[1] > 1 else a[:, 0]
        with self._lock:
            if len(self._cache) > 400:
                self._cache.clear()
            self._cache[key], self._cache_sr[key] = mono, sr
        return mono, sr

    def render_track(self, song: Song, track: Track, sr: int, progress=None, cancel=None) -> np.ndarray:
        """歌声トラック → ステレオ float32 (frames, 2)。定位・音量を反映。"""
        from .export import resample
        chunks = build_chunks(song, track)
        if not chunks:
            return np.zeros((0, 2), np.float32)
        self.ensure_running(cancel=cancel)
        end = 0
        parts = []
        for i, c in enumerate(chunks):
            if cancel is not None and cancel.is_set():
                raise InterruptedError()
            mono, msr = self.synth_chunk(c["notes"], track.voice)
            mono = resample(mono[:, None], msr, sr)[:, 0] if msr != sr else mono
            off = int(round(c["start_sec"] * sr))
            if off < 0:
                mono = mono[-off:]
                off = 0
            parts.append((off, mono))
            end = max(end, off + len(mono))
            if progress:
                progress((i + 1) / len(chunks))
        mix = np.zeros(end, np.float32)
        for off, m in parts:
            mix[off:off + len(m)] += m
        ang = (max(-1.0, min(1.0, track.pan)) + 1.0) * np.pi / 4
        g = 0.55 * float(track.volume)
        out = np.stack([mix * np.cos(ang) * g, mix * np.sin(ang) * g], axis=1)
        return out.astype(np.float32)


service = Service()


def credits(song: Song) -> list[str]:
    """使用している歌い手のクレジット表記（例: VOICEVOX:ずんだもん）。"""
    names = []
    for t in song.tracks:
        if t.voice and t.voice_name:
            ch = t.voice_name.split("（")[0]
            c = f"VOICEVOX:{ch}"
            if c not in names:
                names.append(c)
    return names
