# Music Designer

譜面を作って、たくさんの楽器で演奏できる Windows 用作曲アプリです。

## 使い方（インストール不要）

1. [Releases](../../releases/latest) から `MusicDesigner-win64.zip` をダウンロード
2. 好きな場所に展開
3. `MusicDesigner.exe` をダブルクリック

> 初回に「Windows によって PC が保護されました」と出たら「詳細情報 → 実行」を押してください（署名なしのため）。

## できること（第1段階）

| 機能 | 内容 |
|---|---|
| 譜面づくり | ピアノロールをクリックして音符を置く／画面の鍵盤・PCキーで順番に入力（和音も可） |
| 楽譜表示 | 五線譜で表示（ドラム譜にも対応） |
| 楽器 | 128 音色＋ドラムセット 8 種。楽器はいくつでも追加可能 |
| ミキサー | 楽器ごとに音量・定位（左右）・ミュート・ソロ |
| 再生 | 出力デバイスを選択（WASAPI／ASIO／排他モード）、44.1〜192kHz |
| 書き出し | WAV（16/24/32bit float、〜192kHz）、MP3 320kbps、楽器ごとの WAV、MIDI、MusicXML |
| 読み込み | MIDI ファイル（ドラッグ＆ドロップ可） |

### 操作のコツ
- **クリック**で音符を置く、**ドラッグ**で移動、**右端ドラッグ**で長さ、**右クリック**で削除
- **スペース**で再生／停止、小節番号の帯をクリックで再生位置
- **Ctrl+ホイール**で拡大縮小、**Ctrl+Z**で元に戻す
- 「⌨ 鍵盤で入力」ON → `A W S E D F T G Y H U J K` がドレミ…

## AI作曲アシスタント（常駐）
画面右側のチャット欄に話しかけるだけで、曲を作ったり直したりできます。
「切ない雰囲気のピアノ曲を16小節で」「ベースを足して」「サビを盛り上げて」「もう少しゆっくりに」など。
- **Claude / Gemini / ChatGPT** に対応（⚙ で APIキーを設定。1つだけでOK）
- AIの編集は **Ctrl+Z 1回で元に戻せます**
- APIキーはこのPCの設定フォルダ（`%APPDATA%\\MusicDesigner`）にだけ保存されます
- API の利用料は各社の料金体系に従います（claude.ai 等の月額プランとは別。Gemini は無料枠あり）

## 歌声（VOICEVOX 連携）
メロディに歌詞を付けて、VOICEVOX の声で歌わせられます。
1. [VOICEVOX](https://voicevox.hiroshiba.jp/)（無料）をインストール
2. 「＋楽器を追加」→ **🎤 歌声（VOICEVOX）** → 歌わせたい声を選ぶ（VOICEVOX は自動で起動します）
3. メロディの音符を置き、「📝 歌詞を入れる」で歌詞を貼り付け（漢字もOK。1音符=1音で順番に割り当て）
4. 再生・書き出し（定位や音量も他の楽器と同じように調整できます）

※ 書き出した歌声を公開するときは、使った声のクレジット表記（例：`VOICEVOX:ずんだもん`）が必要です。
※ AIアシスタントに「歌詞をつけて」と頼むこともできます。

## 今後の予定
- 第2段階：鼻歌・マイク・MIDIキーボード・生ピアノ録音から譜面を作成
- 第3段階：音楽ファイルを楽器別に分離して譜面化
- 第4段階：写真・PDF の楽譜を読み取り

## 音質について
- 内部は 32bit 浮動小数点で処理。88.2kHz 以上は 2 倍レートで生成し高品位にアップサンプリング
- 標準音源は MuseScore General（MIT ライセンス）。設定から好きな SoundFont(.sf2) に変更可能

## 開発者向け
```
pip install -r requirements.txt
python main.py                 # 起動
python main.py --selftest out  # 自己テスト
python -m pytest tests
```
Windows 用 EXE は GitHub Actions（`.github/workflows/build.yml`）で自動ビルドされます。

使用ライブラリ: FluidSynth (LGPL), PySide6/Qt (LGPL), Verovio (LGPL), music21 (BSD), NumPy/SciPy (BSD), PortAudio/sounddevice (MIT), libsndfile (LGPL), LAME (LGPL), mido (MIT)
