import json
import numpy as np
import pytest

from scorestudio.config import Settings
from scorestudio.engine import voicevox as vv
from scorestudio.engine.model import Note, Song, Track, demo_song
from scorestudio.engine.render import render_song
from . import mock_voicevox as mock

SF = Settings().resolve_soundfont()


@pytest.fixture
def server():
    srv, url = mock.start()
    vv.service.configure(url, "", 0)
    vv.service._cache.clear()
    vv.service._teacher_auto = None
    yield url
    srv.shutdown()
    vv.service.configure(vv.DEFAULT_URL, "", 0)


def vocal_song():
    s = Song(tempo=120)
    t = Track(name="ボーカル", voice=3001, voice_name="四国めたん（ソング）", pan=-1.0, volume=1.0)
    for i, p in enumerate([60, 62, 64, 65]):
        t.notes.append(Note(i * 1.0, 1.0, p, 100))
    # 4 秒空けて次のフレーズ
    for i, p in enumerate([67, 69]):
        t.notes.append(Note(12 + i, 1.0, p, 100))
    s.tracks = [t]
    return s


def test_moras_and_assign():
    assert vv.split_moras("きゃりーぱみゅぱみゅ") == ["キャ", "リ", "ー", "パ", "ミュ", "パ", "ミュ"]
    t = Track(voice=1)
    t.notes = [Note(0, 1, 60), Note(0, 1, 64), Note(1, 1, 62), Note(2, 1, 67)]   # 0拍目は和音
    used, extra = vv.assign_lyrics(t, "ドレミファ")
    assert used == 3 and extra == 1
    assert [n.lyric for n in vv.melody_notes(t)] == ["ド", "レ", "ミ"]
    assert next(n for n in t.notes if n.pitch == 60).lyric == ""     # 和音の下の音には付けない
    assert vv.track_lyrics_text(t) == "ドレミ"


def test_chunks():
    s = vocal_song()
    ch = vv.build_chunks(s, s.tracks[0])
    assert len(ch) == 2
    n0 = ch[0]["notes"]
    assert n0[0]["key"] is None and n0[-1]["key"] is None            # 前後は休符
    assert [n["key"] for n in n0[1:-1]] == [60, 62, 64, 65]
    assert all(n["lyric"] == "ラ" for n in n0[1:-1])                  # 歌詞なしは「ラ」
    # 1 拍 = 0.5 秒 = 46.875 フレーム
    assert abs(sum(n["frame_length"] for n in n0[1:-1]) - 4 * 46.875) <= 2
    # 2 つ目のフレーズは 6.0 秒(12拍)の少し前から
    assert abs(ch[1]["start_sec"] - (6.0 - vv.PAD_FRAMES / vv.FRAME_RATE)) < 0.02


def test_first_note_at_zero_gets_padding_and_trim():
    s = vocal_song()
    a = vv.service
    s.tracks[0].notes = [Note(0, 1, 60)]
    ch = vv.build_chunks(s, s.tracks[0])
    assert ch[0]["start_sec"] < 0 and ch[0]["notes"][0]["key"] is None


def test_singers_and_render(server):
    voices = vv.service.voices()
    assert [v["id"] for v in voices] == [3001, 3002]
    assert voices[0]["label"] == "四国めたん（ソング）"
    assert vv.service.teacher_id() == 6000
    s = vocal_song()
    a = render_song(s, SF, 48000)
    assert a.shape[1] == 2
    # 全部左（pan=-1）
    l, r = np.sqrt((a ** 2).mean(0))
    assert l > 0.01 and r < l * 0.05
    # 音の位置: 先頭 2 秒は鳴り、その後 4 秒付近は無音、12拍目(6.0s)から再び鳴る
    sr = 48000
    def rms(t0, t1):
        return float(np.sqrt((a[int(t0 * sr):int(t1 * sr), 0] ** 2).mean()))
    assert rms(0.1, 1.9) > 0.05
    assert rms(3.0, 5.5) < 0.001
    assert rms(6.1, 6.9) > 0.05
    # 周波数（C4=261.6Hz）
    seg = a[int(0.05 * sr):int(0.45 * sr), 0]
    f = np.fft.rfftfreq(len(seg), 1 / sr)
    peak = f[np.argmax(np.abs(np.fft.rfft(seg * np.hanning(len(seg)))))]
    assert abs(peak - 261.6) < 12


def test_cache_and_mix_with_instruments(server):
    s = demo_song()
    s.tracks.append(vocal_song().tracks[0])
    n_before = len(mock.Handler.log)
    a1 = render_song(s, SF, 44100)
    calls1 = len(mock.Handler.log) - n_before
    assert calls1 >= 4                       # フレーズごとに query+synthesis
    a2 = render_song(s, SF, 44100)
    assert len(mock.Handler.log) - n_before == calls1   # 2 回目はキャッシュ
    assert np.abs(a1).max() <= 1.0 and 0.97 < float((a1 ** 2).sum() / (a2 ** 2).sum()) < 1.03
    # 楽器だけ／歌だけ（ステム）
    only = render_song(s, SF, 44100, only_track=len(s.tracks) - 1)
    assert np.abs(only).max() > 0.01


def test_hires_192k_with_voice(server):
    s = vocal_song()
    a = render_song(s, SF, 192000)
    assert 7.0 < len(a) / 192000 < 9.0


def test_errors():
    vv.service.configure("http://127.0.0.1:1", "", 0)
    try:
        with pytest.raises(vv.VoicevoxError):
            vv.service.ensure_running(wait_sec=1)
        s = vocal_song()
        with pytest.raises(vv.VoicevoxError):
            render_song(s, SF, 48000)
    finally:
        vv.service.configure(vv.DEFAULT_URL, "", 0)


def test_credits_and_model_roundtrip():
    s = vocal_song()
    s.tracks[0].notes[0].lyric = "ド"
    assert vv.credits(s) == ["VOICEVOX:四国めたん"]
    s2 = Song.from_dict(json.loads(json.dumps(s.to_dict())))
    assert s2.tracks[0].voice == 3001 and s2.tracks[0].notes[0].lyric == "ド"
    old = {"tracks": [{"name": "x", "notes": [{"start": 0, "length": 1, "pitch": 60}]}]}   # 旧ファイル
    assert Song.from_dict(old).tracks[0].voice == 0


# ---------- AI 連携 ----------
def test_ai_set_lyrics():
    from scorestudio.engine import ai
    s = vocal_song()
    log, errs = ai.apply_actions(s, [{"type": "set_lyrics", "track": 0, "text": "ドレミファソラ"},
                                      {"type": "add_track", "name": "p", "notes": [[0, 1, "C4"]]},
                                      {"type": "set_lyrics", "track": 1, "text": "あ"}])
    assert [n.lyric for n in s.tracks[0].notes] == ["ド", "レ", "ミ", "ファ", "ソ", "ラ"]
    assert any("歌声トラックではありません" in e for e in errs)
    ctx = ai.song_context(s, 0)
    assert ctx["tracks"][0]["lyrics"] == "ドレミファソラ" and "singing_voice" not in ctx["tracks"][1]


# ---------- GUI ----------
def _app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_gui_voice_flow(server, monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QMessageBox
    from scorestudio.gui import dialogs, mainwindow
    from scorestudio.engine.instruments import CATEGORIES
    _app()
    # 1) 楽器ダイアログで歌声を選ぶ
    dlg = dialogs.InstrumentDialog(0, False, None)
    dlg.cats.setCurrentRow(len(CATEGORIES) + 1)
    for _ in range(100):
        QTest.qWait(30)
        if dlg.insts.count() and dlg.insts.item(0).data(256):
            break
    assert [dlg.insts.item(i).text() for i in range(dlg.insts.count())] == \
        ["四国めたん（ソング）", "ずんだもん（ソング）"]
    dlg.insts.setCurrentRow(1)
    assert dlg.is_voice and dlg.voice == (3002, "ずんだもん（ソング）")
    # 2) メインウィンドウでトラック追加→歌詞→書き出しメッセージ
    s = Song()
    s.tracks = [Track(name="ピアノ")]
    w = mainwindow.MainWindow(Settings(), s)
    w.show()
    monkeypatch.setattr(mainwindow.InstrumentDialog, "exec", lambda self: (
        setattr(self, "is_voice", True), setattr(self, "voice", (3002, "ずんだもん（ソング）")), 1)[-1])
    w.add_track()
    QTest.qWait(50)
    t = w.song.tracks[1]
    assert t.voice == 3002 and t.name == "ずんだもん" and w.tracks.rows[1].lyr.isVisibleTo(w)
    for i, p in enumerate([60, 62, 64]):
        t.notes.append(Note(i, 1, p, 100))
    w.commit("音符を追加")
    monkeypatch.setattr(mainwindow.LyricsDialog, "exec", lambda self: 1)
    monkeypatch.setattr(mainwindow.LyricsDialog, "text", lambda self: "きらきら")
    w.edit_lyrics(1)
    assert [n.lyric for n in t.notes] == ["キ", "ラ", "キ"]
    w.undo.undo()
    assert [n.lyric for n in w.song.tracks[1].notes] == ["", "", ""]
    w.undo.redo()
    # 3) 楽器へ戻す
    monkeypatch.setattr(mainwindow.InstrumentDialog, "exec", lambda self: (
        setattr(self, "is_voice", False), setattr(self, "program", 73), setattr(self, "drum", False), 1)[-1])
    w.pick_instrument(1)
    assert w.song.tracks[1].voice == 0 and w.song.tracks[1].program == 73
    w.dirty = False
    w.close()


def test_gui_voice_error_message(monkeypatch):
    from PySide6.QtTest import QTest
    from scorestudio.gui import dialogs
    from scorestudio.engine.instruments import CATEGORIES
    _app()
    vv.service.configure("http://127.0.0.1:1", "", 0)
    try:
        dlg = dialogs.InstrumentDialog(0, False, None)
        dlg.cats.setCurrentRow(len(CATEGORIES) + 1)
        for _ in range(100):
            QTest.qWait(30)
            if dlg.vmsg.text():
                break
        assert "VOICEVOX" in dlg.vmsg.text() and "voicevox.hiroshiba.jp" in dlg.vmsg.text()
    finally:
        vv.service.configure(vv.DEFAULT_URL, "", 0)


def test_notation_with_lyrics():
    from scorestudio.engine.notation import musicxml_string
    s = vocal_song()
    vv.assign_lyrics(s.tracks[0], "ドレミファソラ")
    xml = musicxml_string(s)
    assert "<lyric" in xml and "ミ" in xml
