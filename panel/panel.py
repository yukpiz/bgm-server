#!/usr/bin/env python3
"""bgm-server の操作パネル。LCD への表示と、つまみ・ボタンでの操作を行う。

表示
  1 行目: 曲名（16 文字を超える場合は横に流す）
  2 行目: 再生状態、何曲目か、音量（例: PLAY  3/12  V80）
          操作したときは、音量やプレイリスト名を数秒だけ表示する

操作（BCM 番号、すべて GND との間に接続し、内部プルアップを使う）
  つまみ（GPIO5・6）    音量
  ボタン1（GPIO16）     再生/一時停止
  ボタン2（GPIO26）     次の曲。長押しで次のプレイリスト
  ボタン3（GPIO12）     前の曲

プレイリストは、音楽フォルダ直下のフォルダ 1 つにつき 1 つ。
"""
import functools
import os
import queue
import re
import signal
import subprocess
import sys
import time
import unicodedata

from gpiozero import Button, RotaryEncoder
from mpd import MPDClient, CommandError, ConnectionError as MPDConnectionError

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lcd import LCD  # noqa: E402

MPD_HOST = "localhost"
MPD_PORT = 6600
INTERVAL = 0.4          # 表示を更新する間隔（秒）
SCROLL_GAP = "    "     # 流れる曲名の、末尾と先頭のあいだの空白
OVERLAY_SEC = 2.0       # 操作したときの一時表示の長さ（秒）
VOLUME_STEP = 5         # つまみ 1 クリックで変わる音量
HOLD_SEC = 0.8          # 長押しと判定する時間（秒）
RESCAN_SEC = 300        # 音楽フォルダを読み直す間隔（秒）
STATE_FILE = os.path.expanduser("~/.local/state/bgm-server/playlist")
STATE_LABELS = {"play": "PLAY", "pause": "PAUSE", "stop": "STOP"}
# 曲数が 3 桁のときなど、16 文字に収まらない場合に使う短い表記
SHORT_LABELS = {"play": "PLY", "pause": "PAU", "stop": "STP"}

# 配線はエンコーダーの A＝GPIO5、B＝GPIO6。時計回り（右）で音量が上がるよう、ライブラリには逆に渡す
PIN_ENCODER_A, PIN_ENCODER_B = 6, 5
PIN_PLAY, PIN_NEXT, PIN_PREV = 16, 26, 12


def connect():
    """mpd が起動するまで待ってから接続する。"""
    while True:
        try:
            client = MPDClient()
            client.timeout = 10
            client.connect(MPD_HOST, MPD_PORT)
            return client
        except (OSError, MPDConnectionError):
            time.sleep(2)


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


def song_title(song):
    """曲名タグがあればそれを、なければファイル名（拡張子なし）を返す。"""
    title = song.get("title")
    if isinstance(title, list):
        title = title[0]
    if title:
        return title
    path = song.get("file", "")
    return os.path.splitext(os.path.basename(path))[0] if path else ""


def status_line(status):
    """2 行目の通常表示。曲数は 999 曲まで表示し、それを超えると 999+ にする。"""
    state = STATE_LABELS.get(status.get("state"), "----")
    length = int(status.get("playlistlength", 0))
    pos = int(status["song"]) + 1 if "song" in status else 0
    volume = status.get("volume", "-1")
    vol = "V---" if volume in ("-1", None) else "V%s" % volume
    if length > 999:
        count = "999+" if pos > 999 else "%d" % pos
    else:
        count = "%2d/%d" % (pos, length)
    left = "%s %s" % (state, count)
    if len(left) + 1 + len(vol) > 16:
        left = "%s %s" % (SHORT_LABELS.get(status.get("state"), "---"), count)
    return left + " " * max(1, 16 - len(left) - len(vol)) + vol


def load_saved_playlist():
    try:
        with open(STATE_FILE) as f:
            return f.read().strip()
    except OSError:
        return None


def save_playlist(name):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        f.write(name)


class Panel:
    def __init__(self):
        self.lcd = LCD()
        self.events = queue.Queue()
        self.client = None
        self.title, self.offset = "", 0
        self.shown = ["", ""]
        self.overlay, self.overlay_until = "", 0.0
        self.playlist = load_saved_playlist()
        self.next_rescan = time.monotonic() + RESCAN_SEC
        self._setup_inputs()

    # ---------- 入力
    def _setup_inputs(self):
        # gpiozero のコールバックは別スレッドで呼ばれるため、キューに積んでメインループで処理する
        put = self.events.put
        self.encoder = RotaryEncoder(PIN_ENCODER_A, PIN_ENCODER_B, max_steps=0)
        self.encoder.when_rotated_clockwise = lambda: put("vol_up")
        self.encoder.when_rotated_counter_clockwise = lambda: put("vol_down")
        self.btn_play = Button(PIN_PLAY, bounce_time=0.03)
        self.btn_play.when_pressed = lambda: put("toggle")
        self.btn_prev = Button(PIN_PREV, bounce_time=0.03)
        self.btn_prev.when_pressed = lambda: put("prev")
        # ボタン2: 短く押して離したら次の曲、長押しで次のプレイリスト
        self.btn_next = Button(PIN_NEXT, bounce_time=0.03, hold_time=HOLD_SEC)
        self._next_held = False

        def held():
            self._next_held = True
            put("next_playlist")

        def released():
            if not self._next_held:
                put("next")
            self._next_held = False

        self.btn_next.when_held = held
        self.btn_next.when_released = released

    def show_overlay(self, text):
        self.overlay, self.overlay_until = text, time.monotonic() + OVERLAY_SEC

    # ---------- プレイリスト
    def playlists(self):
        """音楽フォルダ直下のフォルダ名の一覧。フォルダがなく曲だけある場合は全曲を 1 つとして扱う。"""
        entries = self.client.lsinfo()
        dirs = sorted(e["directory"] for e in entries if "directory" in e)
        if dirs:
            return dirs
        return [""] if any("file" in e for e in entries) else []

    def load_playlist(self, name, play=True):
        self.client.clear()
        self.client.add(name)
        self.client.repeat(1)
        if play:
            self.client.play(0)
        self.playlist = name
        save_playlist(name)
        self.show_overlay("LIST " + (to_ascii(name) or "ALL"))

    def next_playlist(self):
        names = self.playlists()
        if not names:
            self.show_overlay("NO PLAYLIST")
            return
        i = names.index(self.playlist) + 1 if self.playlist in names else 0
        self.load_playlist(names[i % len(names)])

    def ensure_queue(self, status):
        """再生キューが空なら、前回のプレイリスト（なければ最初のもの）を読み込んで再生する。"""
        if int(status.get("playlistlength", 0)) > 0:
            return
        names = self.playlists()
        if not names:
            return
        name = self.playlist if self.playlist in names else names[0]
        self.load_playlist(name)

    # ---------- 操作
    def handle(self, event, status):
        c = self.client
        if event in ("vol_up", "vol_down"):
            vol = max(0, int(status.get("volume", 0)))
            vol = min(100, max(0, vol + (VOLUME_STEP if event == "vol_up" else -VOLUME_STEP)))
            c.setvol(vol)
            status["volume"] = str(vol)
            self.show_overlay("VOLUME %9d" % vol)
        elif event == "toggle":
            if status.get("state") == "play":
                c.pause(1)
            else:
                c.play()
        elif event == "next":
            c.next()
        elif event == "prev":
            c.previous()
        elif event == "next_playlist":
            c.update()
            self.next_playlist()

    # ---------- 表示
    def render(self, status, song, advance=True):
        length = int(status.get("playlistlength", 0))
        new_title = to_ascii(song_title(song) if song else "") or ("NO MUSIC" if length == 0 else "")
        if new_title != self.title:
            self.title, self.offset = new_title, 0
        if len(self.title) <= 16:
            line1 = self.title
        else:
            loop = self.title + SCROLL_GAP
            line1 = (loop * 2)[self.offset:self.offset + 16]
            if advance and status.get("state") == "play":
                self.offset = (self.offset + 1) % len(loop)
        line2 = self.overlay if time.monotonic() < self.overlay_until else status_line(status)
        # 変わった行だけ書き直して、ちらつきを抑える
        for row, text in enumerate((line1, line2)):
            if self.shown[row] != text:
                self.lcd.write(text, row)
                self.shown[row] = text

    # ---------- メインループ
    def run(self):
        self.lcd.write("bgm-server", 0)
        self.lcd.write("connecting...", 1)
        self.client = connect()
        next_draw = 0.0
        while True:
            try:
                timeout = max(0.0, next_draw - time.monotonic())
                try:
                    event = self.events.get(timeout=timeout)
                except queue.Empty:
                    event = None
                status = self.client.status()
                if event:
                    self.handle(event, status)
                    status = self.client.status()
                if time.monotonic() >= self.next_rescan:
                    # ネットワーク越しの音楽フォルダは自動更新が効かないため、定期的に読み直す
                    self.client.update()
                    self.next_rescan = time.monotonic() + RESCAN_SEC
                if "updating_db" not in status:
                    self.ensure_queue(status)
                due = time.monotonic() >= next_draw
                if event or due:
                    # 曲名を流すのは一定間隔のときだけ（操作のたびに速く流れないように）
                    self.render(status, self.client.currentsong(), advance=due)
                    if due:
                        next_draw = time.monotonic() + INTERVAL
            except (OSError, MPDConnectionError):
                self.client = connect()
            except CommandError as e:
                # 共有フォルダにつながらないときなど。表示だけ出して続ける
                self.show_overlay("ERROR")
                print("mpd error:", e, file=sys.stderr, flush=True)


def main():
    panel = Panel()

    def stop(*_):
        panel.lcd.clear()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    panel.run()


if __name__ == "__main__":
    main()
