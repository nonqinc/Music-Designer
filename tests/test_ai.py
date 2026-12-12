import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

from scorestudio.engine import ai
from scorestudio.engine.model import Song, Track, demo_song


def test_parse_pitch():
    assert ai.parse_pitch("C4") == 60
    assert ai.parse_pitch("c#4") == 61
    assert ai.parse_pitch("Bb3") == 58
    assert ai.parse_pitch("A0") == 21
    assert ai.parse_pitch(36) == 36
    assert ai.parse_pitch("38") == 38
    with pytest.raises(ValueError):
        ai.parse_pitch("H4")


def test_parse_reply_variants():
    good = '{"message":"できました","actions":[{"type":"set_tempo","bpm":90}]}'
    assert ai.parse_reply(good) == ("できました", [{"type": "set_tempo", "bpm": 90}])
    fenced = "```json\n" + good + "\n```"
    assert ai.parse_reply(fenced)[1][0]["bpm"] == 90
    chatty = "了解です。\n" + good + "\n以上です"
    assert ai.parse_reply(chatty)[0] == "できました"
    msg, acts = ai.parse_reply("ただの文章です")
    assert msg == "ただの文章です" and acts == []
    assert ai.parse_reply("")[1] == []


def test_apply_all_actions():
    s = Song(tempo=120)
    s.tracks = [Track(name="ピアノ")]
    acts = [
        {"type": "set_tempo", "bpm": 90},
        {"type": "set_time_signature", "beats": 3, "unit": 4},
        {"type": "set_key", "fifths": 2},
        {"type": "add_track", "name": "ベース", "program": 33, "pan": 0.3,
         "notes": [[0, 1, "C2", 100], [1, 1, "G2", 90], ["x", 1, "C2"], [0, -1, "C2"]]},
        {"type": "add_track", "name": "ドラム", "drum": True, "notes": [[0, 0.25, 36, 100], [1, 0.25, 38]]},
        {"type": "add_notes", "track": 0, "notes": [[0, 1, "E4", 80], [1, 1, "G4", 80], [8, 1, "C5", 80]]},
        {"type": "set_notes", "track": 0, "from_beat": 0, "to_beat": 4, "notes": [[0, 2, "C4", 90]]},
        {"type": "edit_track", "track": 1, "volume": 5, "pan": -3, "mute": True},
        {"type": "remove_notes", "track": 0, "pitch_min": "C5"},
        {"type": "bogus"},
        {"type": "edit_track", "track": 99, "volume": 1},
    ]
    log, errs = ai.apply_actions(s, acts)
    assert s.tempo == 90 and (s.beats_per_bar, s.beat_unit) == (3, 4) and s.key == 2
    assert len(s.tracks) == 3
    bass = s.tracks[1]
    assert len(bass.notes) == 2 and bass.notes[0].pitch == 36 and bass.program == 33
    assert bass.volume == 1.0 and bass.pan == -1.0 and bass.mute is True   # 範囲外は丸める
    assert s.tracks[2].drum and len(s.tracks[2].notes) == 2
    assert [(n.start, n.pitch) for n in s.tracks[0].notes] == [(0.0, 60)]   # 置換＋C5削除
    assert any("bogus" in e for e in errs) and any("99" in e for e in errs)
    assert any("不正な音符" in e for e in errs)
    assert log


def test_delete_track_and_limits():
    s = demo_song()
    n = len(s.tracks)
    log, errs = ai.apply_actions(s, [{"type": "delete_track", "track": 0},
                                      {"type": "edit_track", "track": 1, "name": "X"}])
    # 削除は最後に実行されるので、edit は元の index 1 に効く
    assert len(s.tracks) == n - 1 and s.tracks[0].name == "X"
    s2 = Song()
    s2.tracks = [Track() for _ in range(ai.MAX_TRACKS)]
    log, errs = ai.apply_actions(s2, [{"type": "add_track", "name": "多すぎ"}])
    assert len(s2.tracks) == ai.MAX_TRACKS and errs


def test_context_and_truncation():
    s = demo_song()
    c = ai.song_context(s, 0)
    assert c["tracks"][0]["notes"][0][2] == "C4"
    assert c["tracks"][4]["drum"] and isinstance(c["tracks"][4]["notes"][0][2], int)
    json.dumps(c, ensure_ascii=False)
    c2 = ai.song_context(s, 0, note_limit=30)
    assert isinstance(c2["tracks"][0]["notes"], list)
    assert isinstance(c2["tracks"][1]["notes"], str)   # 選択外は省略


def _fake(monkeypatch, reply_by_provider):
    calls = []

    def fake_http(url, headers, body=None, timeout=0):
        calls.append((url, headers, body))
        if "anthropic" in url:
            return {"content": [{"type": "text", "text": reply_by_provider}]}
        if "generativelanguage" in url:
            return {"candidates": [{"content": {"parts": [{"text": reply_by_provider}]}}]}
        return {"choices": [{"message": {"content": reply_by_provider}}]}
    monkeypatch.setattr(ai, "_http", fake_http)
    return calls


@pytest.mark.parametrize("prov", ["claude", "gemini", "openai"])
def test_ask_each_provider(monkeypatch, prov):
    reply = json.dumps({"message": "テンポを下げました",
                        "actions": [{"type": "set_tempo", "bpm": 80}]}, ensure_ascii=False)
    calls = _fake(monkeypatch, reply)
    s = demo_song()
    msg, acts, raw = ai.ask(prov, "KEY", "", [], s, 0, "ゆっくりに")
    assert msg == "テンポを下げました" and acts[0]["bpm"] == 80
    url, headers, body = calls[0]
    assert "KEY" in json.dumps(headers) and "KEY" not in url
    sent = json.dumps(body, ensure_ascii=False)
    assert "ゆっくりに" in sent and "現在の曲データ" in sent


def test_openai_retry_without_response_format(monkeypatch):
    n = {"c": 0}

    def fake_http(url, headers, body=None, timeout=0):
        n["c"] += 1
        if "response_format" in (body or {}):
            raise ai.AIError("Unsupported parameter: response_format")
        return {"choices": [{"message": {"content": '{"message":"ok","actions":[]}'}}]}
    monkeypatch.setattr(ai, "_http", fake_http)
    assert ai.ask("openai", "k", "m", [], Song(), 0, "hi")[0] == "ok" and n["c"] == 2


def test_no_key_and_http_errors():
    with pytest.raises(ai.AIError):
        ai.complete("claude", "", "", "s", [])
    assert "APIキー" in ai._explain_http(401, '{"error":{"message":"bad key"}}')
    assert "モデル" in ai._explain_http(404, "{}")
    assert "上限" in ai._explain_http(429, "{}")


def test_list_models(monkeypatch):
    def fake(url, headers, body=None, timeout=0):
        if "anthropic" in url:
            return {"data": [{"id": "claude-a"}, {"id": "claude-b"}]}
        if "generativelanguage" in url:
            return {"models": [{"name": "models/gemini-x", "supportedGenerationMethods": ["generateContent"]},
                               {"name": "models/embedding-1", "supportedGenerationMethods": ["embedContent"]}]}
        return {"data": [{"id": "gpt-5"}, {"id": "text-embedding-3"}, {"id": "gpt-4o-realtime"}, {"id": "o3"}]}
    monkeypatch.setattr(ai, "_http", fake)
    assert ai.list_models("claude", "k") == ["claude-a", "claude-b"]
    assert ai.list_models("gemini", "k") == ["gemini-x"]
    assert ai.list_models("openai", "k") == ["o3", "gpt-5"]


# ---- GUI 連携 ----
def test_panel_applies_and_undo(monkeypatch):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from scorestudio.config import Settings
    from scorestudio.gui.mainwindow import MainWindow
    app = QApplication.instance() or QApplication([])
    st = Settings()
    st.ai_keys = {"claude": "KEY"}
    st.ai_provider = "claude"
    s = Song()
    s.tracks = [Track(name="ピアノ")]
    w = MainWindow(st, s)
    w.show()
    reply = json.dumps({"message": "ベースを足しました", "actions": [
        {"type": "add_track", "name": "ベース", "program": 33, "notes": [[0, 1, "C2", 100]]},
        {"type": "set_tempo", "bpm": 100}]}, ensure_ascii=False)
    _fake(monkeypatch, reply)
    w.ai_panel.input.setPlainText("ベースを足して")
    w.ai_panel.send()
    for _ in range(100):
        QTest.qWait(50)
        if not w.ai_panel.busy:
            break
    assert len(w.song.tracks) == 2 and w.song.tempo == 100
    assert w.tracks.current == 1 and len(w.tracks.rows) == 2
    assert w.tempo.value() == 100
    assert "ベースを足しました" in w.ai_panel.log.toPlainText()
    w.undo.undo()                       # 1 回で全部戻る
    assert len(w.song.tracks) == 1 and w.song.tempo == 120
    assert len(w.tracks.rows) == 1
    w.dirty = False
    w.close()


def test_panel_without_key_asks_settings(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from scorestudio.config import Settings
    from scorestudio.gui import aipanel
    app = QApplication.instance() or QApplication([])
    st = Settings()
    st.ai_keys = {}
    asked = []
    p = aipanel.AiPanel(st, lambda: (Song(), 0), lambda a: ([], []))
    p.open_settings.connect(lambda: asked.append(1))
    p.input.setPlainText("こんにちは")
    p.send()
    assert asked and not p.busy


def test_worker_callbacks_run_on_gui_thread():
    import threading
    from PySide6.QtCore import QObject
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from scorestudio.gui import workers
    app = QApplication.instance() or QApplication([])
    holder = QObject()
    got = {}

    def job(progress=None, cancel=None):
        got["worker"] = threading.get_ident()
        progress(0.5)
        return 42

    workers.start(holder, job, on_done=lambda r: got.update(done=(r, threading.get_ident())),
                  on_progress=lambda f: got.update(prog=threading.get_ident()))
    for _ in range(60):
        QTest.qWait(20)
        if "done" in got and "prog" in got:
            break
    main = threading.get_ident()
    assert got["done"] == (42, main) and got["prog"] == main and got["worker"] != main


GEMINI_LIST = ["gemini-2.5-flash", "gemini-2.5-flash-preview-tts", "gemini-3.8-flash", "gemini-3.6-flash",
               "gemini-3.5-flash-lite", "gemini-3.1-pro-preview", "gemini-3.8-flash-tts", "gemini-3.1-flash-live",
               "gemini-2.5-flash-image", "gemini-embedding-001", "gemini-flash-latest", "gemini-3.8-live"]


def test_gemini_list_keeps_only_text_models_best_first():
    got = ai.filter_models("gemini", GEMINI_LIST)
    assert got[0] == "gemini-3.8-flash"
    assert not any(w in m for m in got for w in ("tts", "live", "image", "embedding"))
    assert got.index("gemini-3.6-flash") < got.index("gemini-3.5-flash-lite") < got.index("gemini-2.5-flash")
    assert ai.filter_models("claude", ["a", "b"]) == ["a", "b"]


def test_gemini_auto_switches_when_model_unusable(monkeypatch):
    """選んだモデルが 404（廃止）や 400（音声専用）のとき、使える最新モデルに自動で切り替える。"""
    ai.USED.clear()
    tried = []

    def fake(url, headers, body=None, timeout=0):
        if url.endswith("/models?pageSize=200"):
            return {"models": [{"name": "models/" + m, "supportedGenerationMethods": ["generateContent"]}
                               for m in GEMINI_LIST]}
        model = url.split("/models/")[1].split(":")[0]
        tried.append(model)
        if model == "gemini-2.5-flash":
            raise ai.AIError(ai._explain_http(404, '{"error":{"message":"no longer available to new users"}}'))
        return {"candidates": [{"content": {"parts": [{"text": '{"message":"ok","actions":[]}'}]}}]}
    monkeypatch.setattr(ai, "_http", fake)
    out = ai.complete("gemini", "k", "gemini-2.5-flash", "sys", [{"role": "user", "content": "hi"}])
    assert "ok" in out and tried == ["gemini-2.5-flash", "gemini-3.8-flash"]
    assert ai.USED["gemini"] == "gemini-3.8-flash"
    # キーの誤りなどは切り替えずにそのまま知らせる
    def bad(url, headers, body=None, timeout=0):
        raise ai.AIError(ai._explain_http(401, "{}"))
    monkeypatch.setattr(ai, "_http", bad)
    with pytest.raises(ai.AIError):
        ai.complete("gemini", "k", "gemini-3.8-flash", "s", [{"role": "user", "content": "x"}])


def test_settings_dialog_remembers_model_list(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from scorestudio.config import Settings
    from scorestudio.gui.aipanel import AiSettingsDialog
    QApplication.instance() or QApplication([])
    st = Settings()
    st.ai_models["gemini"] = "gemini-2.5-flash-preview-tts"      # 音声専用モデルが選ばれていた
    st.ai_model_lists["gemini"] = list(GEMINI_LIST)
    d = AiSettingsDialog(st)
    items = [d.models["gemini"].itemText(i) for i in range(d.models["gemini"].count())]
    assert "gemini-3.8-flash" in items and len(items) > 3          # 開き直しても一覧が出る
    d.lists["gemini"] = ["gemini-3.8-flash", "gemini-3.6-flash"]
    d.models["gemini"].setCurrentText("gemini-3.6-flash")
    d.accept()
    assert st.ai_models["gemini"] == "gemini-3.6-flash"
    assert st.ai_model_lists["gemini"] == ["gemini-3.8-flash", "gemini-3.6-flash"]


def test_usable_models_keeps_only_working_ones(monkeypatch):
    ai.USED.clear()

    def fake(url, headers, body=None, timeout=0):
        m = url.split("/models/")[1].split(":")[0]
        if m == "gemini-2.5-flash":
            raise ai.AIError(ai._explain_http(404, '{"error":{"message":"no longer available to new users"}}'))
        if m == "gemini-3.1-pro-preview":
            raise ai.AIError(ai._explain_http(429, "{}"))          # 混み合い＝使えるので残す
        if m == "gemini-3.6-flash":
            raise ai.AIError(ai._explain_http(400, '{"error":{"message":"modalities not supported"}}'))
        return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}
    monkeypatch.setattr(ai, "_http", fake)
    ids = ai.filter_models("gemini", GEMINI_LIST)
    got = ai.usable_models("gemini", "k", ids)
    assert "gemini-2.5-flash" not in got and "gemini-3.6-flash" not in got
    assert "gemini-3.8-flash" in got and "gemini-3.1-pro-preview" in got
    assert got == [m for m in ids if m in got]                     # おすすめ順のまま


def test_settings_dialog_fetch_shows_only_usable(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from scorestudio.config import Settings
    from scorestudio.gui.aipanel import AiSettingsDialog
    from .conftest import pump
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(ai, "list_models", lambda k, key: list(GEMINI_LIST))
    monkeypatch.setattr(ai, "usable_models", lambda k, key, ids, limit=12: ["gemini-3.8-flash", "gemini-3.5-flash-lite"])
    st = Settings()
    d = AiSettingsDialog(st)
    d.keys["gemini"].setText("KEY")
    d._fetch("gemini")
    import time
    end = time.time() + 5
    while "✔" not in d.stat["gemini"].text() and time.time() < end:
        pump(30)
    items = [d.models["gemini"].itemText(i) for i in range(d.models["gemini"].count())]
    assert items == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert d.models["gemini"].currentText() == "gemini-3.8-flash"
    d.accept()
    assert st.ai_model_lists["gemini"] == items
