"""楽譜の写真・スキャン画像の向きを直す（横向き・逆さま・傾き）。

1. 五線（長い横線）がいちばん水平になる角度を探す（-45〜+45 度、90 度回転も含む）
2. 音部記号や調号がある「段の左端」は黒が多い → 右端の方が黒ければ逆さまと判断して 180 度回す
"""
from __future__ import annotations

import numpy as np


def _gray(img: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def _ink(gray: np.ndarray) -> np.ndarray:
    import cv2
    g = cv2.GaussianBlur(gray, (3, 3), 0)
    b = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    return b


def _rotate(img: np.ndarray, angle: float, fill=255) -> np.ndarray:
    """反時計回りに angle 度。はみ出さないよう広げる。"""
    import cv2
    if abs(angle) < 1e-3:
        return img
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    c, s = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * s + w * c), int(h * c + w * s)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    border = (fill, fill, fill) if img.ndim == 3 else fill
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=border)


def _line_score(ink: np.ndarray, length: int) -> float:
    """長い横線（五線）になっている黒の割合。五線が水平なほど大きい。"""
    import cv2
    opened = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (length, 1)))
    return float(opened.sum()) / (float(ink.sum()) + 1.0)


def _small(ink: np.ndarray, target: int = 700) -> np.ndarray:
    import cv2
    h, w = ink.shape[:2]
    k = target / max(h, w)
    if k >= 1:
        return ink
    return cv2.resize(ink, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)


def find_angle(img: np.ndarray) -> float:
    """五線が水平になる回転角（度, 反時計回り）。90 度回転も含めて探す。"""
    ink = _small(_ink(_gray(img)))
    L = max(15, max(ink.shape) // 14)
    best, bs = 0.0, -1.0
    # 粗く → 細かく
    for a in list(np.arange(-90, 90, 3.0)):
        sc = _line_score(_rotate(ink, a, 0), L)
        if sc > bs:
            best, bs = float(a), sc
    # 細かい角度は、大きめの画像と長い横線で比べる（わずかな傾きでも線が切れて差が出る）
    big = _small(_ink(_gray(img)), 1600)
    L2 = max(40, max(big.shape) // 5)
    for step, span in ((0.5, 3.0), (0.1, 0.5), (0.03, 0.12)):
        c = best
        bs = _line_score(_rotate(big, c, 0), L2)
        for a in np.arange(c - span, c + span + 1e-9, step):
            sc = _line_score(_rotate(big, a, 0), L2)
            if sc > bs:
                best, bs = float(a), sc
    return round(best, 2)


def upside_down(img: np.ndarray) -> bool:
    """水平にした画像が逆さまかどうか（段の左端に音部記号・調号があるはず）。"""
    import cv2
    ink = _ink(_gray(img))
    h, w = ink.shape
    # 五線の行（横に長い線）を探す
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 8), 1)))
    rs = horiz.sum(axis=1)
    if rs.max() <= 0:
        return False
    rows = np.where(rs > rs.max() * 0.3)[0]
    if len(rows) < 5:
        return False
    cols = np.where(horiz[rows].sum(axis=0) > 0)[0]
    if len(cols) < 10:
        return False
    x0, x1 = int(cols.min()), int(cols.max())
    span = x1 - x0
    band = max(8, int(span * 0.12))
    y0, y1 = int(rows.min()), int(rows.max())
    # 線の間隔（横線の量の自己相関がいちばん強くなるずれ）→ 縦線（小節線・終止線）を取り除く大きさ
    prof = horiz.sum(axis=1).astype(np.float64)
    prof -= prof.mean()
    ac = np.correlate(prof, prof, "full")[len(prof) - 1:]
    lo, hi = 4, max(6, min(len(ac) - 1, h // 4))
    gap = float(lo + int(np.argmax(ac[lo:hi]))) if hi > lo else 10.0
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                            cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(8, int(gap * 3.6)))))
    body = (ink & ~horiz & ~vert)[y0:y1 + 1]          # 五線と小節線は数えない
    left = float(body[:, x0:x0 + band].sum())
    right = float(body[:, x1 - band:x1].sum())
    # 楽譜の上側に題名、下側にページ番号…はあてにならないので、左右の濃さだけで判断
    return right > left * 1.6


def paper_only(img: np.ndarray) -> np.ndarray:
    """机など紙の外側を紙の色で塗りつぶす（紙のふちの線を五線と間違えないように）。"""
    try:
        from homr.autocrop import autocrop
        out = autocrop(img)
        return out if out is not None and out.size else img
    except Exception:
        return img


def straighten(img: np.ndarray) -> tuple[np.ndarray, float]:
    """向きを直した画像と、回した角度を返す。"""
    a = find_angle(img)
    out = _rotate(img, a)
    if upside_down(out):
        out = _rotate(out, 180)
        a += 180
    return out, a


def straighten_file(src: str, dst: str) -> float:
    import cv2
    data = np.fromfile(src, dtype=np.uint8)          # 日本語のパスでも読めるように
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("画像を読めませんでした")
    img = paper_only(img)
    out, a = straighten(img)
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise RuntimeError("画像を保存できませんでした")
    buf.tofile(dst)
    return a
