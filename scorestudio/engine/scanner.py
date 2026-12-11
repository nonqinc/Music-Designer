"""スキャナから読み取る（Windows 標準の WIA。Canon・EPSON・brother など多くの家庭用複合機に対応）。"""
from __future__ import annotations

import sys

WIA_FORMAT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
SCANNER = 1
INTENT_GRAY, INTENT_COLOR = 2, 1
MAX_QUALITY = 131072
NO_DEVICE = -2145320939        # 0x80210015 WIA_S_NO_DEVICE_AVAILABLE


def available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import win32com.client  # noqa: F401
        return True
    except Exception:
        return False


def scan_page(path: str, color: bool = False) -> str | None:
    """スキャナの画面を出して 1 ページ読み取り、PNG で保存。やめたら None。"""
    if not available():
        raise RuntimeError("この環境ではスキャナを使えません（Windows のみ対応）。")
    import pythoncom
    import pywintypes
    import win32com.client
    pythoncom.CoInitialize()
    try:
        dlg = win32com.client.Dispatch("WIA.CommonDialog")
        img = dlg.ShowAcquireImage(SCANNER, INTENT_COLOR if color else INTENT_GRAY, MAX_QUALITY,
                                   WIA_FORMAT_PNG, False, True, False)
    except pywintypes.com_error as e:
        code = e.hresult if hasattr(e, "hresult") else (e.args[0] if e.args else 0)
        if code == NO_DEVICE or "0x80210015" in str(e):
            raise RuntimeError("スキャナが見つかりません。電源と接続（USB・Wi-Fi）を確認してください。")
        raise RuntimeError(f"スキャナを使えませんでした（{e}）")
    if img is None:
        return None
    import os
    if os.path.exists(path):
        os.remove(path)
    img.SaveFile(path)
    return path
