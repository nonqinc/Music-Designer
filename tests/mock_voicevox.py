"""VOICEVOX エンジン（歌唱API）の模擬サーバー。公式 README の仕様に沿って応答する。"""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import soundfile as sf

FR = 93.75
SINGERS = [
    {"name": "四国めたん", "speaker_uuid": "a", "version": "1", "styles": [
        {"name": "ノーマル", "id": 6000, "type": "singing_teacher"},
        {"name": "ソング", "id": 3001, "type": "frame_decode"}]},
    {"name": "ずんだもん", "speaker_uuid": "b", "version": "1", "styles": [
        {"name": "ソング", "id": 3002, "type": "frame_decode"},
        {"name": "ノーマル", "id": 3, "type": "talk"}]},
]


class Handler(BaseHTTPRequestHandler):
    log = []

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/version"):
            return self._json("0.99.0-mock")
        if self.path.startswith("/singers"):
            return self._json(SINGERS)
        self._json({"detail": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"null")
        path, _, qs = self.path.partition("?")
        speaker = int(qs.split("speaker=")[1].split("&")[0])
        Handler.log.append((path, speaker, body))
        if path == "/sing_frame_audio_query":
            if speaker not in (6000,):
                return self._json({"detail": "bad teacher style"}, 400)
            notes = body["notes"]
            if notes[0]["key"] is not None:
                return self._json({"detail": "first note must be rest"}, 400)
            for nn in notes:
                if nn["key"] is not None and not (1 <= len(nn["lyric"]) <= 2):
                    return self._json({"detail": "bad lyric"}, 400)
            total = sum(nn["frame_length"] for nn in notes)
            return self._json({"f0": [0.0] * total, "volume": [1.0] * total, "phonemes": [],
                               "volumeScale": 1.0, "outputSamplingRate": 24000, "outputStereo": False,
                               "_pitches": [nn["key"] for nn in notes], "_frames": [nn["frame_length"] for nn in notes]})
        if path == "/frame_synthesis":
            if speaker not in (3001, 3002):
                return self._json({"detail": "bad singer style"}, 400)
            frames = body["_frames"]
            pitches = body["_pitches"]
            sr = 24000
            out = []
            for f, p in zip(frames, pitches):
                nsmp = int(round(f / FR * sr))
                if p is None:
                    out.append(np.zeros(nsmp, np.float32))
                else:
                    t = np.arange(nsmp) / sr
                    out.append((0.5 * np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t)).astype(np.float32))
            a = np.concatenate(out)
            buf = io.BytesIO()
            sf.write(buf, a, sr, format="WAV", subtype="PCM_16")
            b = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        self._json({"detail": "not found"}, 404)


def start():
    Handler.log = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
