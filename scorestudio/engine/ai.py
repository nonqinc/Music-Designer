"""AI アシスタント（Claude / Gemini / ChatGPT）。API キー方式。

AI は「曲データ(JSON)」を受け取り、「編集アクション(JSON)」を返す。
アクションは検証してから曲に適用する（範囲外の値は丸め、不正なものは無視）。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from .instruments import GM_JA, instrument_name, note_label
from .model import Note, Song, Track

PROVIDERS = {
    "claude": {"label": "Claude", "model": "claude-sonnet-5-5",
               "key_url": "https://console.anthropic.com/settings/keys"},
    "gemini": {"label": "Gemini", "model": "gemini-flash-latest",
               "key_url": "https://aistudio.google.com/apikey"},
    "openai": {"label": "ChatGPT", "model": "gpt-5",
               "key_url": "https://platform.openai.com/api-keys"},
}

TIMEOUT = 300
MAX_TRACKS = 24
MAX_NOTES_PER_ACTION = 4000
CONTEXT_NOTE_LIMIT = 1500

NOTE_BASE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


class AIError(Exception):
    pass


# =============== 通信 ===============
def _http(url: str, headers: dict, body: dict | None = None, timeout: int = TIMEOUT) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers},
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise AIError(_explain_http(e.code, raw)) from None
    except urllib.error.URLError as e:
        raise AIError(f"ネットワークに接続できません（{e.reason}）") from None
    except TimeoutError:
        raise AIError("応答がありませんでした（時間切れ）") from None


def _explain_http(code: int, raw: str) -> str:
    detail = raw[:300]
    try:
        j = json.loads(raw)
        err = j.get("error", j)
        detail = err.get("message") if isinstance(err, dict) else str(err)
    except Exception:
        pass
    if code in (401, 403):
        return f"APIキーが正しくない、または権限がありません（{code}）\n{detail}"
    if code == 404:
        return f"モデル名が見つかりません（404）。設定でモデルを選び直してください。\n{detail}"
    if code == 429:
        return f"利用上限に達しました（429）。しばらく待つか、料金プランを確認してください。\n{detail}"
    if code >= 500:
        return f"AI側のサーバーが混み合っています（{code}）。少し待って再試行してください。"
    return f"エラー（{code}）: {detail}"


USED: dict[str, str] = {}      # 自動で切り替えた場合に、実際に使ったモデル（provider → model）

_GEMINI_BAD = re.compile(r"(tts|image|imagen|live|audio|embedding|aqa|veo|lyria|robotics|computer-use|"
                         r"transcribe|omni|deep-research|antigravity|native|learnlm|banana|vision|gemma)", re.I)


def _gemini_rank(name: str):
    """新しい版が先、安定版が先、軽量版は後ろ。"""
    nums = tuple(-int(x) if x.isdigit() else 0 for x in re.findall(r"\d+", name.split("-latest")[0])[:3])
    return (nums or (0,), "preview" in name or "exp" in name, "lite" in name, "latest" in name, name)


def filter_models(provider: str, ids: list[str]) -> list[str]:
    """文章を作れるモデルだけにして、おすすめ順に並べる（音声読み上げ・画像・ライブ用などは除く）。"""
    if provider != "gemini":
        return list(ids)
    ok = [i for i in ids if i.startswith("gemini") and not _GEMINI_BAD.search(i)]
    return sorted(dict.fromkeys(ok), key=_gemini_rank)


_FALLBACK_ERR = re.compile(r"（404）|no longer available|not found|modalit|not supported", re.I)


def complete(provider: str, api_key: str, model: str, system: str, messages: list[dict]) -> str:
    """messages = [{role: user|assistant, content: str}, ...] → 返答テキスト。
    Gemini でモデルが使えない（廃止・新規利用不可・音声専用など）ときは、使える最新のモデルへ自動で切り替える。"""
    try:
        return _complete_once(provider, api_key, model, system, messages)
    except AIError as e:
        if provider != "gemini" or not _FALLBACK_ERR.search(str(e)):
            raise
        try:
            alts = [m for m in list_models(provider, api_key) if m != (model or "")]
        except AIError:
            raise e
        last = e
        for alt in alts[:3]:
            try:
                out = _complete_once(provider, api_key, alt, system, messages)
                USED[provider] = alt
                return out
            except AIError as e2:
                last = e2
                if not _FALLBACK_ERR.search(str(e2)):
                    break
        raise last


def _complete_once(provider: str, api_key: str, model: str, system: str, messages: list[dict],
                   timeout: int = TIMEOUT) -> str:
    if not api_key:
        raise AIError("APIキーが未設定です。⚙ から設定してください。")
    model = model or PROVIDERS[provider]["model"]
    if provider == "claude":
        j = _http("https://api.anthropic.com/v1/messages",
                  {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                  {"model": model, "max_tokens": 12000, "system": system, "messages": messages},
                  timeout)
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
    if provider == "gemini":
        contents = [{"role": "user" if m["role"] == "user" else "model",
                     "parts": [{"text": m["content"]}]} for m in messages]
        j = _http(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                  {"x-goog-api-key": api_key},
                  {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                   "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 16000}},
                  timeout)
        cands = j.get("candidates") or []
        if not cands:
            fb = j.get("promptFeedback", {})
            raise AIError(f"Gemini から返答がありませんでした {fb}")
        parts = cands[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)
    if provider == "openai":
        msgs = [{"role": "system", "content": system}] + messages
        hdr = {"Authorization": f"Bearer {api_key}"}
        body = {"model": model, "messages": msgs, "response_format": {"type": "json_object"}}
        try:
            j = _http("https://api.openai.com/v1/chat/completions", hdr, body, timeout)
        except AIError as e:
            if "response_format" not in str(e):
                raise
            body.pop("response_format")
            j = _http("https://api.openai.com/v1/chat/completions", hdr, body, timeout)
        return j["choices"][0]["message"].get("content") or ""
    raise AIError(f"未対応のAIです: {provider}")


def list_models(provider: str, api_key: str) -> list[str]:
    if not api_key:
        raise AIError("APIキーを入力してください")
    if provider == "claude":
        j = _http("https://api.anthropic.com/v1/models?limit=100",
                  {"x-api-key": api_key, "anthropic-version": "2023-06-01"}, None, 30)
        return [m["id"] for m in j.get("data", [])]
    if provider == "gemini":
        j = _http("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                  {"x-goog-api-key": api_key}, None, 30)
        ids = [m["name"].split("/", 1)[-1] for m in j.get("models", [])
               if "generateContent" in m.get("supportedGenerationMethods", [])]
        return filter_models("gemini", ids)
    if provider == "openai":
        j = _http("https://api.openai.com/v1/models", {"Authorization": f"Bearer {api_key}"}, None, 30)
        ids = [m["id"] for m in j.get("data", [])]
        keep = [i for i in ids if re.match(r"^(gpt-|o\d)", i)
                and not re.search(r"(audio|realtime|tts|transcribe|image|embedding|search|instruct)", i)]
        return sorted(keep, reverse=True)
    raise AIError("未対応のAIです")


def usable_models(provider: str, api_key: str, ids: list[str], limit: int = 12) -> list[str]:
    """一覧の中から、実際に使えるモデルだけを選ぶ（ごく短い質問を1回ずつ送って確かめる）。
    404・400・403 などで断られたものは除く。混み合い（429）・一時的な障害は「使える」として残す。"""
    from concurrent.futures import ThreadPoolExecutor
    cand = list(ids)[:limit]

    def ok(m: str) -> bool:
        try:
            _complete_once(provider, api_key, m, "Reply with the single word: ok",
                           [{"role": "user", "content": "ok"}], timeout=40)
            return True
        except AIError as e:
            t = str(e)
            return "（429）" in t or "混み合" in t or "通信" in t
        except Exception:
            return False

    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(ok, cand))
    return [m for m, g in zip(cand, res) if g]


# =============== 曲 → AI に渡すデータ ===============
def pitch_str(p: int, drum: bool) -> str | int:
    return int(p) if drum else note_label(int(p))


def parse_pitch(v) -> int:
    if isinstance(v, bool):
        raise ValueError("pitch")
    if isinstance(v, (int, float)):
        return int(round(v))
    s = str(v).strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    m = re.fullmatch(r"([A-Ga-g])([#♯b♭]?)(-?\d+)", s)
    if not m:
        raise ValueError(f"音名が読めません: {s}")
    base = NOTE_BASE[m.group(1).upper()]
    acc = {"#": 1, "♯": 1, "b": -1, "♭": -1, "": 0}[m.group(2)]
    return (int(m.group(3)) + 1) * 12 + base + acc


def song_context(song: Song, current_track: int = 0, note_limit: int = CONTEXT_NOTE_LIMIT) -> dict:
    total = sum(len(t.notes) for t in song.tracks)
    full = total <= note_limit
    tracks = []
    for i, t in enumerate(song.tracks):
        d = {"index": i, "name": t.name, "instrument": instrument_name(t.program, t.drum),
             "program": t.program, "drum": t.drum, "volume": round(t.volume, 2), "pan": round(t.pan, 2),
             "mute": t.mute, "solo": t.solo, "note_count": len(t.notes)}
        if t.voice:
            d["singing_voice"] = t.voice_name or True
            d["lyrics"] = "".join(n.lyric for n in sorted(t.notes, key=lambda n: n.start) if n.lyric)
        if t.notes:
            ps = [n.pitch for n in t.notes]
            d["range"] = [pitch_str(min(ps), t.drum), pitch_str(max(ps), t.drum)]
            if full or i == current_track:
                ns = sorted(t.notes, key=lambda n: (n.start, n.pitch))[:note_limit]
                d["notes"] = [[round(n.start, 3), round(n.length, 3), pitch_str(n.pitch, t.drum), n.velocity]
                              for n in ns]
                if len(t.notes) > len(ns):
                    d["notes_truncated"] = True
            else:
                d["notes"] = "（量が多いため省略。必要なら edit 対象のトラックを選んでもらってください）"
        tracks.append(d)
    return {"title": song.title, "tempo_bpm": song.tempo,
            "time_signature": f"{song.beats_per_bar}/{song.beat_unit}",
            "key_fifths": song.key, "bar_length_beats": song.bar_length,
            "length_bars": song.length_bars(1) if total else 0,
            "selected_track_index": current_track,
            "chords": [[round(c.start, 3), c.name] for c in sorted(song.chords, key=lambda c: c.start)],
            "tracks": tracks}


SYSTEM_PROMPT = """あなたは作曲アプリ「Music Designer」に常駐する、親切で腕のよい作曲・編曲アシスタントです。
ユーザー（音楽の素人の場合もあります）の依頼に応じて、曲データを直接編集します。

# 出力形式（厳守）
必ず次の JSON オブジェクト 1 つだけを返してください。前後に説明文やコードブロックは付けないこと。
{"message": "ユーザーへの返事（日本語・簡潔に。何をしたか／聞きたいことを書く）",
 "actions": [ ...編集アクション... ]}
編集が不要な質問（相談・解説）には actions を空配列 [] にして message だけ返します。

# 曲データの見方
- 時間の単位は「拍」。四分音符 = 1.0 拍。小節の先頭は 小節番号×bar_length_beats（1小節目は 0）。
- notes は [開始拍, 長さ拍, 音高, ベロシティ]。音高は "C4"（=MIDI 60）形式の音名、またはMIDI番号。ドラムは番号。
- program は GM 音色番号 0〜127（0=ピアノ, 24=ナイロンギター, 33=フィンガーベース, 40=バイオリン, 48=ストリングス,
  56=トランペット, 65=アルトサックス, 73=フルート, 80=シンセリード 等）。drum=true のトラックは GM ドラムマップ
  （36=バスドラム, 38=スネア, 42=クローズハイハット, 46=オープンハイハット, 49=クラッシュ, 51=ライド,
  41/43/45/47/48/50=タム, 39=クラップ, 54=タンバリン）。
- pan は -1.0（左）〜 +1.0（右）、volume は 0.0〜1.0。

# アクション一覧
{"type":"set_tempo","bpm":120}
{"type":"set_time_signature","beats":4,"unit":4}
{"type":"set_key","fifths":0}                      ← 調号（♯の数が正、♭の数が負。ハ長調=0, ト長調=1, ヘ長調=-1）
{"type":"set_title","title":"曲名"}
{"type":"add_track","name":"ベース","program":33,"drum":false,"volume":0.8,"pan":0.0,"notes":[[0,1,"C2",95],...]}
{"type":"edit_track","track":1,"name":"..","program":..,"volume":..,"pan":..,"mute":..,"solo":..}  ← 変えたい項目だけ
{"type":"set_notes","track":1,"from_beat":0,"to_beat":16,"notes":[...]}   ← 指定範囲(開始拍が from 以上 to 未満)の音を全部置き換え。範囲省略=全体
{"type":"add_notes","track":1,"notes":[...]}
{"type":"remove_notes","track":1,"from_beat":0,"to_beat":8,"pitch_min":60,"pitch_max":72}   ← 範囲・音域は省略可
{"type":"delete_track","track":2}
{"type":"set_lyrics","track":1,"text":"きらきらひかる おそらのほしよ"}   ← 歌声トラック(singing_voice がある track)専用。歌詞を音符に 1 音ずつ順番に割り当てる
{"type":"set_chords","chords":[[0,"C"],[4,"Am7"],[8,"F"],[12,"G7"]],"replace":true}   ← コード名（拍, コード名）。replace=false なら指定した拍だけ書き換え。コード譜・五線譜の上に表示される
track は曲データの index。新規に追加した直後のトラックを同じ返答内で編集したい場合は add_track に notes を含めてください。

# 作曲のルール
- 曲の調（key_fifths）と拍子に合った音を使う。特に指定がなければ 8 小節または 16 小節のまとまりで作る。
- メロディは歌いやすい音域（C4〜C6 付近）、2〜4 小節ごとにフレーズを区切り、最後は安定した音（主音・属音）に解決させる。
- 伴奏は和音を同時発音（同じ開始拍に複数音）で表現。ベースは根音中心、ドラムは 4 つ打ちや 8 ビートなど定番から。
- ベロシティは 60〜110 で強弱を付ける。同じ音高が重ならないようにする。
- 1 回の返答で出す音符の合計は 800 個程度までにする（長い曲は区切って作り、続きを作るか聞く）。
- 歌声トラック（singing_voice）には、メロディの音符を置いたうえで set_lyrics で歌詞を付ける。歌詞はひらがな（漢字も可）で、
  1 音符 = 1 音（「きゃ」「しゅ」は 1 音）。歌詞の音数とメロディの音符数を合わせる。歌声トラックは add_track では作れない（ユーザーが追加する）。
- 既存のトラックはユーザーが明示しない限り消さない。依頼の範囲だけを変更する。
- 曖昧な依頼（例:「いい感じにして」）は、無難な解釈で実行し、message で何をしたか伝える。判断材料が全く足りない時だけ、actions を空にして質問する。
- message は日本語で、専門用語は噛み砕く。長くしない。
"""


# =============== 返答の解析 ===============
def parse_reply(text: str) -> tuple[str, list[dict]]:
    t = (text or "").strip()
    if not t:
        return "（AIから空の返答でした）", []
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    cands = [t]
    i, j = t.find("{"), t.rfind("}")
    if 0 <= i < j:
        cands.append(t[i:j + 1])
    for c in cands:
        try:
            d = json.loads(c)
        except Exception:
            continue
        if isinstance(d, dict):
            msg = str(d.get("message", "")).strip()
            acts = d.get("actions", [])
            if not isinstance(acts, list):
                acts = []
            return msg, [a for a in acts if isinstance(a, dict)]
    return text.strip(), []


# =============== アクション適用 ===============
def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _make_notes(raw, drum: bool) -> tuple[list[Note], int]:
    if not isinstance(raw, list):
        return [], 0
    out, bad = [], 0
    for item in raw[:MAX_NOTES_PER_ACTION]:
        try:
            if isinstance(item, dict):
                s, l, p = item["start"], item["length"], item["pitch"]
                v = item.get("velocity", 96)
            else:
                s, l, p = item[0], item[1], item[2]
                v = item[3] if len(item) > 3 else 96
            s, l = float(s), float(l)
            p = _clamp(parse_pitch(p), 0, 127)
            v = int(_clamp(int(v), 1, 127))
            if s < 0 or l <= 0 or s > 20000:
                raise ValueError
            out.append(Note(round(s, 4), round(min(l, 64.0), 4), p, v))
        except Exception:
            bad += 1
    return out, bad + max(0, len(raw) - MAX_NOTES_PER_ACTION)


def _track(song: Song, a: dict) -> Track:
    i = int(a["track"])
    if not 0 <= i < len(song.tracks):
        raise ValueError(f"トラック {i} がありません")
    return song.tracks[i]


def apply_actions(song: Song, actions: list[dict]) -> tuple[list[str], list[str]]:
    """曲を直接書き換える。戻り値: (変更の要約, 無視したものの理由)"""
    log, errs = [], []
    deletes: list[int] = []
    for a in actions:
        typ = a.get("type")
        try:
            if typ == "set_tempo":
                bpm = _clamp(float(a["bpm"]), 20, 300)
                log.append(f"テンポ {song.tempo:g} → {bpm:g}")
                song.tempo = bpm
            elif typ == "set_time_signature":
                b, u = int(a["beats"]), int(a["unit"])
                if not (1 <= b <= 16 and u in (2, 4, 8, 16)):
                    raise ValueError("拍子が不正です")
                song.beats_per_bar, song.beat_unit = b, u
                log.append(f"拍子 {b}/{u}")
            elif typ == "set_key":
                k = int(_clamp(int(a["fifths"]), -7, 7))
                song.key = k
                log.append(f"調号 {'♯' if k > 0 else '♭' if k < 0 else 'なし'}{abs(k) or ''}")
            elif typ == "set_title":
                song.title = str(a["title"])[:80]
                log.append(f"曲名「{song.title}」")
            elif typ == "add_track":
                if len(song.tracks) >= MAX_TRACKS:
                    raise ValueError(f"楽器は最大 {MAX_TRACKS} 個までです")
                drum = bool(a.get("drum", False))
                prog = int(_clamp(int(a.get("program", 0)), 0, 127))
                t = Track(name=str(a.get("name") or instrument_name(prog, drum))[:40],
                          program=0 if drum else prog, drum=drum,
                          volume=float(_clamp(float(a.get("volume", 0.8)), 0, 1)),
                          pan=float(_clamp(float(a.get("pan", 0.0)), -1, 1)))
                t.notes, bad = _make_notes(a.get("notes", []), drum)
                t.sort()
                song.tracks.append(t)
                log.append(f"楽器「{t.name}」を追加（{len(t.notes)}音）")
                if bad:
                    errs.append(f"「{t.name}」の不正な音符 {bad} 個を無視")
            elif typ == "edit_track":
                t = _track(song, a)
                ch = []
                if "name" in a:
                    t.name = str(a["name"])[:40]; ch.append("名前")
                if "program" in a and not t.drum:
                    t.program = int(_clamp(int(a["program"]), 0, 127)); ch.append("楽器")
                if "volume" in a:
                    t.volume = float(_clamp(float(a["volume"]), 0, 1)); ch.append("音量")
                if "pan" in a:
                    t.pan = float(_clamp(float(a["pan"]), -1, 1)); ch.append("定位")
                if "mute" in a:
                    t.mute = bool(a["mute"]); ch.append("ミュート")
                if "solo" in a:
                    t.solo = bool(a["solo"]); ch.append("ソロ")
                if ch:
                    log.append(f"「{t.name}」の{'・'.join(ch)}を変更")
            elif typ in ("set_notes", "add_notes"):
                t = _track(song, a)
                new, bad = _make_notes(a.get("notes", []), t.drum)
                if typ == "set_notes":
                    lo = float(a.get("from_beat", 0))
                    hi = float(a.get("to_beat", 1e9))
                    before = len(t.notes)
                    t.notes = [n for n in t.notes if not (lo <= n.start < hi)]
                    removed = before - len(t.notes)
                    t.notes += new
                    log.append(f"「{t.name}」の音を差し替え（{removed}音 → {len(new)}音）")
                else:
                    t.notes += new
                    log.append(f"「{t.name}」に {len(new)} 音を追加")
                t.sort()
                if bad:
                    errs.append(f"「{t.name}」の不正な音符 {bad} 個を無視")
            elif typ == "remove_notes":
                t = _track(song, a)
                lo, hi = float(a.get("from_beat", 0)), float(a.get("to_beat", 1e9))
                pl = parse_pitch(a["pitch_min"]) if "pitch_min" in a else 0
                ph = parse_pitch(a["pitch_max"]) if "pitch_max" in a else 127
                before = len(t.notes)
                t.notes = [n for n in t.notes
                           if not (lo <= n.start < hi and pl <= n.pitch <= ph)]
                log.append(f"「{t.name}」の {before - len(t.notes)} 音を削除")
            elif typ == "set_lyrics":
                t = _track(song, a)
                if not t.voice:
                    raise ValueError(f"「{t.name}」は歌声トラックではありません")
                from . import voicevox
                used, extra = voicevox.assign_lyrics(t, str(a.get("text", "")))
                log.append(f"「{t.name}」に歌詞を設定（{used}音）")
                if extra:
                    errs.append(f"歌詞が {extra} 音分あまりました（音符が足りません）")
            elif typ == "set_chords":
                from . import chords as C
                items = a.get("chords") or []
                if a.get("replace", True):
                    song.chords = []
                ok_n = 0
                for it in items:
                    at, name = (it[0], it[1]) if isinstance(it, (list, tuple)) else (it.get("at", it.get("start")), it.get("name"))
                    name = str(name or "").strip()
                    if name and not C.is_valid(name):
                        errs.append(f"コード名「{name}」を読めませんでした")
                        continue
                    song.set_chord(float(at), C.normalize(name, song.key) if name else "")
                    ok_n += 1
                log.append(f"コードを {ok_n} 個設定")
            elif typ == "delete_track":
                _track(song, a)
                deletes.append(int(a["track"]))
            else:
                errs.append(f"未対応の操作: {typ}")
        except Exception as e:
            errs.append(f"{typ}: {e}")
    for i in sorted(set(deletes), reverse=True):
        if 0 <= i < len(song.tracks):
            log.append(f"楽器「{song.tracks[i].name}」を削除")
            del song.tracks[i]
    return log, errs


# =============== 1 ターンの実行 ===============
def build_user_message(song: Song, current_track: int, request: str) -> str:
    ctx = json.dumps(song_context(song, current_track), ensure_ascii=False, separators=(",", ":"))
    return f"【現在の曲データ】\n{ctx}\n\n【依頼】\n{request}"


def ask(provider: str, api_key: str, model: str, history: list[dict],
        song: Song, current_track: int, request: str) -> tuple[str, list[dict], str]:
    """history = 過去のやり取り（テキストのみ）。戻り値: (message, actions, raw)"""
    msgs = list(history[-16:]) + [{"role": "user",
                                   "content": build_user_message(song, current_track, request)}]
    raw = complete(provider, api_key, model, SYSTEM_PROMPT, msgs)
    msg, actions = parse_reply(raw)
    return msg, actions, raw
