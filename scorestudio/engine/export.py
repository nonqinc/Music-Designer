"""WAV / MP3 / MIDI 書き出しと読み込み。"""
from __future__ import annotations

from math import gcd
from pathlib import Path

import numpy as np

from .model import Note, Song, Track

WAV_FORMATS = {"16bit": "PCM_16", "24bit": "PCM_24", "32bit float": "FLOAT"}


def write_wav(path: str | Path, audio: np.ndarray, sr: int, depth: str = "24bit"):
    import soundfile as sf
    sub = WAV_FORMATS.get(depth, "PCM_24")
    data = audio
    if sub != "FLOAT":
        data = np.clip(audio, -1.0, 1.0)
        if sub == "PCM_16":
            data = _tpdf_dither(data, 16)
    sf.write(str(path), data, sr, subtype=sub, format="WAV")


def _tpdf_dither(x: np.ndarray, bits: int) -> np.ndarray:
    lsb = 1.0 / (2 ** (bits - 1))
    rng = np.random.default_rng(0)
    d = (rng.random(x.shape) - rng.random(x.shape)) * lsb
    return np.clip(x + d, -1.0, 1.0)


def resample(audio: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    if sr_from == sr_to:
        return audio
    from scipy.signal import resample_poly
    g = gcd(sr_from, sr_to)
    return resample_poly(audio, sr_to // g, sr_from // g, axis=0).astype(np.float32)


def write_mp3(path: str | Path, audio: np.ndarray, sr: int, kbps: int = 320):
    import lameenc
    target = sr if sr in (32000, 44100, 48000) else (44100 if sr % 44100 == 0 else 48000)
    a = resample(audio, sr, target)
    pcm = (np.clip(a, -1.0, 1.0) * 32767.0).astype("<i2")
    enc = lameenc.Encoder()
    enc.set_bit_rate(int(kbps))
    enc.set_in_sample_rate(target)
    enc.set_channels(2)
    enc.set_quality(2)
    mp3 = enc.encode(pcm.tobytes()) + enc.flush()
    Path(path).write_bytes(mp3)


# ---------------- MIDI ----------------
def export_midi(song: Song, path: str | Path):
    import mido
    tpb = 480
    mf = mido.MidiFile(ticks_per_beat=tpb, type=1, charset="utf-8")
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("track_name", name=song.title, time=0))
    meta.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(song.tempo), time=0))
    meta.append(mido.MetaMessage("time_signature", numerator=song.beats_per_bar,
                                 denominator=song.beat_unit, time=0))
    now = 0
    for c in sorted(song.chords, key=lambda c: c.start):     # コード名はマーカーとして入れる
        tick = int(round(c.start * tpb))
        meta.append(mido.MetaMessage("marker", text=c.name, time=max(0, tick - now)))
        now = max(now, tick)
    mf.tracks.append(meta)
    mel_ch = [c for c in range(16) if c != 9]
    mi = 0
    for t in song.tracks:
        if t.drum:
            ch = 9
        else:
            ch = mel_ch[mi % len(mel_ch)]
            mi += 1
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=t.name, time=0))
        tr.append(mido.Message("program_change", channel=ch, program=t.program, time=0))
        tr.append(mido.Message("control_change", channel=ch, control=7,
                               value=int(t.volume * 127), time=0))
        tr.append(mido.Message("control_change", channel=ch, control=10,
                               value=int(round((t.pan + 1) * 63.5)), time=0))
        ev = []
        for n in t.notes:
            s = int(round(n.start * tpb))
            e = max(s + 1, int(round(n.end * tpb)))
            ev.append((s, 1, n.pitch, n.velocity))
            ev.append((e, 0, n.pitch, 0))
        ev.sort(key=lambda x: (x[0], x[1]))
        now = 0
        for tick, on, p, v in ev:
            msg = "note_on" if on else "note_off"
            tr.append(mido.Message(msg, channel=ch, note=p, velocity=v, time=tick - now))
            now = tick
        mf.tracks.append(tr)
    mf.save(str(path))


def import_midi(path: str | Path) -> Song:
    import mido
    mf = mido.MidiFile(str(path), charset="latin-1")
    tpb = mf.ticks_per_beat
    song = Song(title=Path(path).stem)
    tracks: dict[tuple[int, int], Track] = {}
    first_tempo = None
    for ti, mt in enumerate(mf.tracks):
        tick = 0
        name = None
        programs = {}
        ccs: dict[tuple[int, int], int] = {}
        active: dict[tuple[int, int], list] = {}
        for msg in mt:
            tick += msg.time
            if msg.type == "track_name":
                name = _fix_text(msg.name)
            elif msg.type == "set_tempo" and first_tempo is None:
                first_tempo = mido.tempo2bpm(msg.tempo)
            elif msg.type == "time_signature":
                song.beats_per_bar, song.beat_unit = msg.numerator, msg.denominator
            elif msg.type == "marker":
                from .chords import is_valid
                txt = _fix_text(msg.text).strip()
                if is_valid(txt):
                    song.set_chord(round(tick / tpb, 4), txt)
            elif msg.type == "key_signature":
                song.key = _key_to_fifths(msg.key)
            elif msg.type == "program_change":
                programs[msg.channel] = msg.program
            elif msg.type == "control_change" and msg.control in (7, 10):
                ccs[(msg.channel, msg.control)] = msg.value
                for (tk, chn), trk in tracks.items():
                    if tk == ti and chn == msg.channel:
                        _apply_cc(trk, msg.control, msg.value)
            elif msg.type in ("note_on", "note_off"):
                k = (msg.channel, msg.note)
                if msg.type == "note_on" and msg.velocity > 0:
                    active.setdefault(k, []).append((tick, msg.velocity))
                else:
                    st = active.get(k)
                    if st:
                        s, v = st.pop(0)
                        key = (ti, msg.channel)
                        if key not in tracks:
                            drum = msg.channel == 9
                            prog = programs.get(msg.channel, 0)
                            tracks[key] = Track(name=name or f"トラック{len(tracks)+1}",
                                                program=prog, drum=drum)
                            tracks[key].pan = 99.0  # 未設定の印
                            for c in (7, 10):
                                if (msg.channel, c) in ccs:
                                    _apply_cc(tracks[key], c, ccs[(msg.channel, c)])
                        tracks[key].program = programs.get(msg.channel, tracks[key].program)
                        tracks[key].notes.append(Note(s / tpb, max(1, tick - s) / tpb, msg.note, v))
    if first_tempo:
        song.tempo = round(first_tempo, 2)
    song.tracks = list(tracks.values())
    n = len(song.tracks)
    for i, t in enumerate(song.tracks):
        t.sort()
        if t.pan == 99.0:
            t.pan = round(-0.5 + i / (n - 1), 2) if (n > 1 and not t.drum) else 0.0
    return song


def _key_to_fifths(k: str) -> int:
    order = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5, "F#": 6, "C#": 7,
             "F": -1, "Bb": -2, "Eb": -3, "Ab": -4, "Db": -5, "Gb": -6, "Cb": -7}
    base = k.replace("m", "") if k.endswith("m") else k
    f = order.get(base, 0)
    if k.endswith("m"):
        f -= 3
    return f


def _fix_text(t: str) -> str:
    raw = t.encode("latin-1", errors="ignore")
    for enc in ("utf-8", "cp932"):
        try:
            return raw.decode(enc).strip("\x00 ")
        except UnicodeDecodeError:
            pass
    return t


def _apply_cc(t: Track, cc: int, v: int):
    if cc == 7:
        t.volume = round(v / 127, 2)
    elif cc == 10:
        t.pan = round(v / 63.5 - 1.0, 2)
