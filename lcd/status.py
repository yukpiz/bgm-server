#!/usr/bin/env python3
"""mpd の再生状態を LCD に表示する。

1 行目: 曲名（16 文字を超える場合は横に流す）
2 行目: 再生状態、何曲目か、音量（例: PLAY  1/3   V100）
"""
import os
import signal
import sys
import time

from mpd import MPDClient, ConnectionError as MPDConnectionError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lcd import LCD  # noqa: E402

MPD_HOST = "localhost"
MPD_PORT = 6600
INTERVAL = 0.4       # 表示を更新する間隔（秒）
SCROLL_GAP = "    "  # 流れる曲名の、末尾と先頭のあいだの空白
STATE_LABELS = {"play": "PLAY", "pause": "PAUS", "stop": "STOP"}


def connect():
    """mpd が起動するまで待ってから接続する。"""
    while True:
        try:
            client = MPDClient()
            client.timeout = 5
            client.connect(MPD_HOST, MPD_PORT)
            return client
        except (OSError, MPDConnectionError):
            time.sleep(2)


def song_title(song):
    """曲名タグがあればそれを、なければファイル名（拡張子なし）を返す。"""
    title = song.get("title")
    if isinstance(title, list):
        title = title[0]
    if title:
        return title
    path = song.get("file", "")
    return os.path.splitext(os.path.basename(path))[0] if path else "(no song)"


def status_line(status):
    state = STATE_LABELS.get(status.get("state"), "----")
    length = int(status.get("playlistlength", 0))
    pos = int(status["song"]) + 1 if "song" in status else 0
    volume = status.get("volume", "-1")
    vol = "V---" if volume in ("-1", None) else "V%s" % volume
    left = "%s %2d/%d" % (state, pos, length)
    return left + vol.rjust(16 - len(left))


def main():
    lcd = LCD()
    lcd.write("bgm-server", 0)
    lcd.write("connecting...", 1)

    def stop(*_):
        lcd.clear()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    client = connect()
    title, offset = "", 0
    shown = ["", ""]
    while True:
        try:
            status = client.status()
            song = client.currentsong()
        except (OSError, MPDConnectionError):
            client = connect()
            continue

        new_title = song_title(song) if song else "(no song)"
        if new_title != title:
            title, offset = new_title, 0

        if len(title) <= 16:
            line1 = title
        else:
            loop = title + SCROLL_GAP
            line1 = (loop * 2)[offset:offset + 16]
            if status.get("state") == "play":
                offset = (offset + 1) % len(loop)
        line2 = status_line(status)

        # 変わった行だけ書き直して、ちらつきを抑える
        for row, text in enumerate((line1, line2)):
            if shown[row] != text:
                lcd.write(text, row)
                shown[row] = text
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
