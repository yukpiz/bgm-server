"""再生担当（共有フォルダ・Bluetooth）で共通して使う処理。"""
import functools
import os
import re
import subprocess
import unicodedata

# 漢字の読みを補う辞書（任意。setup.sh が config/kakasi-dict.txt を EUC-JP に変換して置く）
KAKASI_DICT = os.path.expanduser("~/.local/share/bgm-server/kakasi-dict")


@functools.lru_cache(maxsize=256)
def to_ascii(text):
    """LCD は英数字しか表示できないため、日本語をローマ字にする（例: 東京タワー → toukyoutawa）。"""
    text = unicodedata.normalize("NFKC", text)  # 全角の英数字・記号を半角にそろえる
    if not text.isascii():
        cmd = ["kakasi", "-i", "utf8", "-o", "utf8", "-Ja", "-Ha", "-Ka", "-Ea"]
        if os.path.exists(KAKASI_DICT):
            cmd.append(KAKASI_DICT)
        try:
            text = subprocess.run(cmd, input=text.encode(), capture_output=True,
                                  timeout=5, check=True).stdout.decode().strip()
        except (OSError, subprocess.SubprocessError):
            pass
        text = text.replace("^", "")  # 伸ばし棒（ワールド → wa^rudo）は省く
    text = "".join(ch if ch.isascii() else "?" for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def step_volume(volume, up, step):
    """音量を step の倍数にそろえながら 1 段階上げ下げする（例: step 5 で 72 → 75 / 70）。"""
    volume = (volume // step + 1) * step if up else (-(-volume // step) - 1) * step
    return min(100, max(0, volume))
