"""起動エントリ。  MusicDesigner.exe [曲ファイル]  /  --selftest 出力フォルダ"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def _log_path() -> Path:
    from .config import user_dir
    return user_dir() / "error.log"


def selftest(out: str) -> int:
    """GUI なしで主要機能を検証（CI / 動作確認用）。失敗で 1 を返す。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from .config import Settings
    from .engine.model import demo_song, Song
    from .engine.render import render_song
    from .engine import export as ex
    from .engine.notation import export_musicxml, render_svg_pages, svg_for_qt
    from .engine import audio
    import numpy as np
    outd = Path(out)
    outd.mkdir(parents=True, exist_ok=True)
    ok = True
    log = open(outd / "selftest_result.txt", "w", encoding="utf-8")

    def say(msg):
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    def check(name, cond, info=""):
        nonlocal ok
        say(("[OK]  " if cond else "[NG]  ") + name + (f"  {info}" if info else ""))
        ok &= bool(cond)

    sf2 = Settings().resolve_soundfont()
    check("音源が見つかる", sf2 is not None, str(sf2))
    song = demo_song()
    for sr in (44100, 96000, 192000):
        a = render_song(song, sf2, sr)
        peak = float(np.abs(a).max())
        check(f"レンダリング {sr}Hz", a.shape[1] == 2 and 0.5 < peak <= 1.0, f"peak={peak:.3f}")
    ex.write_wav(outd / "demo_96k24.wav", render_song(song, sf2, 96000), 96000, "24bit")
    ex.write_mp3(outd / "demo.mp3", render_song(song, sf2, 48000), 48000)
    import soundfile as sf
    check("WAV 96k/24bit", sf.info(str(outd / "demo_96k24.wav")).samplerate == 96000)
    check("MP3", (outd / "demo.mp3").stat().st_size > 10000)
    s2 = song.clone()
    s2.tracks = [s2.tracks[0]]
    s2.tracks[0].pan = -1.0
    a = render_song(s2, sf2, 48000)
    rms = np.sqrt((a ** 2).mean(0))
    check("定位（左いっぱい）", rms[0] > rms[1] * 3, f"L={rms[0]:.3f} R={rms[1]:.3f}")
    ex.export_midi(song, outd / "demo.mid")
    s3 = ex.import_midi(outd / "demo.mid")
    check("MIDI 往復", len(s3.tracks) == len(song.tracks) and
          sum(len(t.notes) for t in s3.tracks) == sum(len(t.notes) for t in song.tracks))
    song.save(outd / "demo.mdsong")
    check("曲ファイル往復", Song.load(outd / "demo.mdsong").to_dict() == song.to_dict())
    export_musicxml(song, outd / "demo.musicxml")
    check("MusicXML", (outd / "demo.musicxml").stat().st_size > 1000)
    pages = render_svg_pages(song, 1200)
    check("楽譜 SVG", len(pages) >= 1 and "<path" in pages[0])
    from .engine import ai as ai_engine
    msg, acts = ai_engine.parse_reply('{"message":"ok","actions":[{"type":"set_tempo","bpm":90},'
                                      '{"type":"add_track","name":"t","notes":[[0,1,"C4",90]]}]}')
    s4 = demo_song()
    n0 = len(s4.tracks)
    ai_engine.apply_actions(s4, acts)
    check("AI 編集の解析と適用", msg == "ok" and s4.tempo == 90 and len(s4.tracks) == n0 + 1)
    from .engine import voicevox as vv
    from .engine.model import Note, Track
    check("歌詞の読み（漢字→かな→モーラ）", "".join(vv.split_moras("夜空の星よ")) == "ヨゾラノホシヨ",
          "".join(vv.split_moras("夜空の星よ")))
    vt = Track(voice=1)
    vt.notes = [Note(0, 1, 60), Note(1, 1, 62)]
    vv.assign_lyrics(vt, "きゃ")
    check("歌声の楽譜づくり", vv.build_chunks(demo_song(), vt)[0]["notes"][1]["lyric"] == "キャ")
    from .engine import transcribe as tr
    import numpy as np
    t_ = np.arange(int(1.0 * tr.SR)) / tr.SR
    nn, _ = tr.analyze((np.sin(2 * np.pi * 440 * t_) * 0.5).astype("float32"), tr.SR, "mono", 120)
    check("鼻歌の音高解析", len(nn) == 1 and nn[0].pitch == 69, str([(n.pitch, n.length) for n in nn]))
    try:
        import onnxruntime as ort
        check("楽器分離の部品（onnxruntime）", "CPUExecutionProvider" in ort.get_available_providers())
    except Exception as e:
        check("楽器分離の部品（onnxruntime）", False, str(e))
    try:
        from .engine import notation as _n, scorelayout as _l
        from .engine.model import Note as _N
        d2 = demo_song()
        d2.tracks[0].notes += [_N(16 + i / 3, 1 / 3, 72 + 2 * i) for i in range(3)]
        pg, im, sl = _n.render_editor(d2, 1400)
        lay = _l.parse(pg[0])
        check("五線譜エディタ（位置の読み取り）",
              lay.nmeasures >= 5 and len(lay.elems) > 100 and all(v["notes"] for v in im.values() if v["kind"] == "note"),
              f"{lay.nmeasures}小節/{len(lay.elems)}要素")
    except Exception as e:
        check("五線譜エディタ（位置の読み取り）", False, f"{type(e).__name__}: {e}")
    try:
        from PySide6.QtWidgets import QApplication
        from .engine import omr
        QApplication.instance() or QApplication([])
        png = omr.render_score_png(demo_song(), str(outd / "omr_in.png"))
        rs = omr.recognize(png)
        check("写真の楽譜を読む（OMR）", sum(len(t.notes) for t in rs.tracks) >= 8,
              str(sum(len(t.notes) for t in rs.tracks)))
    except Exception as e:
        check("写真の楽譜を読む（OMR）", False, f"{type(e).__name__}: {e}")
    try:
        from .engine import chords as _C
        d3 = demo_song()
        d3.chords = _C.detect(d3)
        check("コードの自動判定", [c.name for c in d3.chords] == ["C", "F", "C", "G"], " ".join(c.name for c in d3.chords))
        ch, bs = _C.accompaniment(d3, "arpeggio")
        check("コードから伴奏", len(ch) > 20 and len(bs) > 3)
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from .gui import printing as _P
        for kind in ("score", "chart"):
            n = _P.write_pdf(str(outd / f"print_{kind}.pdf"), d3, kind, _P.make_svgs(d3, kind, None, "normal", False))
            check(f"PDF出力（{'楽譜' if kind == 'score' else 'コード譜'}）",
                  n >= 1 and (outd / f"print_{kind}.pdf").read_bytes()[:4] == b"%PDF", f"{n}ページ")
    except Exception as e:
        check("コード・印刷", False, f"{type(e).__name__}: {e}")
    try:
        from .engine import orient
        import numpy as np
        import cv2
        base = cv2.imread(str(outd / "omr_in.png"))
        rot = orient._rotate(np.ascontiguousarray(np.rot90(base)), 12)
        fixed, ang = orient.straighten(rot)
        check("写真の向き・傾きの補正", abs(((ang + 90 + 12) % 360)) < 1.5 or abs(((ang + 90 + 12) % 360) - 360) < 1.5,
              f"{ang:.1f}°")
    except Exception as e:
        check("写真の向き・傾きの補正", False, f"{type(e).__name__}: {e}")
    try:
        from .engine import scanner
        if sys.platform == "win32":
            check("スキャナの部品（WIA）", scanner.available())
    except Exception as e:
        check("スキャナの部品（WIA）", False, str(e))
    devs = audio.list_output_devices()
    say("出力デバイス: " + ", ".join(f"{d['name']} [{d['api']}]" for d in devs[:12]))

    # GUI 起動とスクリーンショット
    from PySide6.QtWidgets import QApplication
    from .gui.theme import STYLESHEET
    from .gui.mainwindow import MainWindow
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)
    w = MainWindow(Settings(), demo_song())
    w.show()
    app.processEvents()
    w.grab().save(str(outd / "screenshot_roll.png"))
    w.tabs.setCurrentWidget(w.score)
    w.refresh_score()
    import time
    t0 = time.time()
    while time.time() - t0 < 60 and not w.score.canvas.pages:
        app.processEvents()
        time.sleep(0.05)
    for _ in range(30):
        app.processEvents()
    check("楽譜タブ表示", len(w.score.canvas.pages) >= 1)
    w.grab().save(str(outd / "screenshot_score.png"))
    try:
        from .gui import tutorial as tu
        bad = []
        for t in tu.topics():
            ov = tu.start(w, t.id)
            for i, st in enumerate(ov.steps):
                ov.show_step(i)
                if st.target is not None and ov.hole is None:
                    bad.append(f"{t.id}#{i}")
                if t.id == "notes" and i == 2:
                    app.processEvents()
                    w.grab().save(str(outd / "screenshot_tutorial.png"))
            ov.close_with("done")
        check("チュートリアル（全トピックで場所を光らせられる）", not bad, " ".join(bad))
    except Exception as e:
        check("チュートリアル（全トピックで場所を光らせられる）", False, f"{type(e).__name__}: {e}")
    w.dirty = False
    w.close()
    say("RESULT: " + ("PASS" if ok else "FAIL"))
    log.close()
    return 0 if ok else 1


def _fix_std_streams():
    """コンソールなし(EXE)では stdout/stderr が None。ライブラリの警告出力で落ちないよう補う。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except Exception:
                pass


def _hang_log_path() -> Path:
    from .config import user_dir
    return user_dir() / "hang.log"


def _start_watchdog(app):
    """画面が8秒以上反応しなくなったら、どこで止まっているかを hang.log に書き出す（原因調べ用）。"""
    import faulthandler
    import threading
    import time
    from PySide6.QtCore import QTimer
    beat = [time.monotonic()]
    tm = QTimer(app)
    tm.timeout.connect(lambda: beat.__setitem__(0, time.monotonic()))
    tm.start(500)
    app._watchdog_timer = tm

    def run():
        dumped = False
        while True:
            time.sleep(2)
            late = time.monotonic() - beat[0]
            if late > 8 and not dumped:
                dumped = True
                try:
                    p = _hang_log_path()
                    if p.exists() and p.stat().st_size > 200_000:
                        p.unlink()
                    with open(p, "a", encoding="utf-8") as f:
                        f.write(f"\n===== 画面が {late:.0f} 秒反応しませんでした {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
                        f.flush()
                        faulthandler.dump_traceback(file=f, all_threads=True)
                except Exception:
                    pass
            elif late < 3:
                dumped = False
    threading.Thread(target=run, name="watchdog", daemon=True).start()


def main():
    _fix_std_streams()
    args = sys.argv[1:]
    if args and args[0] == "--selftest":
        out = args[1] if len(args) > 1 else "selftest_out"
        try:
            code = selftest(out)
        except Exception:
            Path(out).mkdir(parents=True, exist_ok=True)
            (Path(out) / "selftest_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            code = 2
        os._exit(code)
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtGui import QIcon
    from .gui.theme import STYLESHEET
    from .gui.mainwindow import MainWindow
    from .config import APP_TITLE, Settings

    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    app.setStyleSheet(STYLESHEET)

    def excepthook(t, v, tb):
        msg = "".join(traceback.format_exception(t, v, tb))
        try:
            _log_path().write_text(msg, encoding="utf-8")
        except Exception:
            pass
        QMessageBox.critical(None, "エラー", f"予期しないエラーが起きました。\n{v}\n\n記録: {_log_path()}")

    sys.excepthook = excepthook
    from PySide6.QtGui import QIcon
    from .config import app_dir
    ico = app_dir() / "assets" / "icon.png"
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))
    w = MainWindow(Settings.load())
    files = [a for a in args if not a.startswith("-")]
    if files:
        w.open_path(files[0])
    w.show()
    _start_watchdog(app)
    w.maybe_tutorial()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
