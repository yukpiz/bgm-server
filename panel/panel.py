#!/usr/bin/env python3
"""bgm-server の操作パネル。LCD への表示と、つまみ・ボタンでの操作を行う。

モード（/etc/bgm-server/bgm.conf の mode）
  share      共有フォルダの曲を mpd で再生する（既定）
  bluetooth  スマホから Bluetooth で届いた音を鳴らす

表示
  1 行目: 曲名 - 歌手名（歌手名がなければ曲名だけ。16 文字を超える場合は横に流す）
  2 行目: 再生状態、何曲目か、音量（例: PLAY  3/12  V80、Bluetooth モードは BT PLY  1/50 V72）
          操作したときは、音量やプレイリスト名を数秒だけ表示する

操作（BCM 番号、すべて GND との間に接続し、内部プルアップを使う）
  つまみ（GPIO5・6）    音量
  ボタン1（GPIO16）     再生/一時停止。Bluetooth モードでは長押しで 60 秒だけペアリングを受け付ける
  ボタン2（GPIO26）     前の曲
  ボタン3（GPIO12）     次の曲。共有フォルダモードでは長押しで次のプレイリスト
"""
import os
import queue
import signal
import sys
import time

from gpiozero import Button, RotaryEncoder

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import to_ascii  # noqa: E402
from lcd import LCD  # noqa: E402

CONFIG_FILE = "/etc/bgm-server/bgm.conf"
MODES = ("share", "bluetooth")
INTERVAL = 0.4          # 表示を更新する間隔（秒）
SCROLL_GAP = "    "     # 流れる曲名の、末尾と先頭のあいだの空白
OVERLAY_SEC = 2.0       # 操作したときの一時表示の長さ（秒）
HOLD_SEC = 0.8          # 長押しと判定する時間（秒）
STATE_LABELS = {"play": "PLAY", "pause": "PAUSE", "stop": "STOP"}
# 曲数が 3 桁のときなど、16 文字に収まらない場合に使う短い表記
SHORT_LABELS = {"play": "PLY", "pause": "PAU", "stop": "STP"}

# 配線はエンコーダーの A＝GPIO5、B＝GPIO6。時計回り（右）で音量が上がるよう、ライブラリには逆に渡す
PIN_ENCODER_A, PIN_ENCODER_B = 6, 5
# ボタン2（左）が前の曲、ボタン3（右）が次の曲
PIN_PLAY, PIN_PREV, PIN_NEXT = 16, 26, 12


def load_mode():
    """設定ファイルの mode を読む。ファイルがない、または値が不正なときは share。"""
    try:
        with open(CONFIG_FILE) as f:
            for line in f:
                key, sep, value = line.split("#", 1)[0].partition("=")
                if sep and key.strip() == "mode":
                    mode = value.strip().lower()
                    if mode in MODES:
                        return mode
                    print("unknown mode:", mode, file=sys.stderr, flush=True)
    except OSError:
        pass
    return "share"


def status_line(st):
    """2 行目の通常表示。曲数は 999 曲まで表示し、それを超えると 999+ にする。"""
    if st.get("line2"):
        return st["line2"]
    state = st.get("state")
    pos, length = st.get("pos", 0), st.get("length", 0)
    volume = st.get("volume")
    vol = "V---" if volume is None else "V%d" % volume
    if length > 999:
        counts = ["999+" if pos > 999 else "%d" % pos]
    elif length > 0 or st.get("always_count"):
        # 収まらないときは詰めて書き、それでも収まらなければ何曲目かだけにする
        counts = ["%2d/%d" % (pos, length), "%d/%d" % (pos, length), "%d" % pos]
    else:
        counts = [""]   # スマホから曲数が届かないとき
    left = ""
    for count in counts:
        for labels in (STATE_LABELS, SHORT_LABELS):
            left = ("%s%s %s" % (st.get("prefix", ""), labels.get(state, "----"), count)).rstrip()
            if len(left) + 1 + len(vol) <= 16:
                return left + " " * (16 - len(left) - len(vol)) + vol
    return left[:15 - len(vol)] + " " + vol


class Panel:
    def __init__(self, mode):
        self.lcd = LCD()
        self.events = queue.Queue()
        self.title, self.offset = "", 0
        self.shown = ["", ""]
        self.overlay, self.overlay_until = "", 0.0
        if mode == "bluetooth":
            from player_bt import BluetoothPlayer
            self.player = BluetoothPlayer(self.show_overlay)
        else:
            from player_mpd import MpdPlayer
            self.player = MpdPlayer(self.show_overlay)
        self._setup_inputs()

    # ---------- 入力
    def _hold_button(self, pin, short_event, hold_event):
        """短く押して離したら short_event、長押しで hold_event を積むボタン。"""
        button = Button(pin, bounce_time=0.03, hold_time=HOLD_SEC)
        state = {"held": False}

        def held():
            state["held"] = True
            self.events.put(hold_event)

        def released():
            if not state["held"]:
                self.events.put(short_event)
            state["held"] = False

        button.when_held = held
        button.when_released = released
        return button

    def _setup_inputs(self):
        # gpiozero のコールバックは別スレッドで呼ばれるため、キューに積んでメインループで処理する
        put = self.events.put
        self.encoder = RotaryEncoder(PIN_ENCODER_A, PIN_ENCODER_B, max_steps=0)
        self.encoder.when_rotated_clockwise = lambda: put("vol_up")
        self.encoder.when_rotated_counter_clockwise = lambda: put("vol_down")
        self.btn_play = self._hold_button(PIN_PLAY, "toggle", "hold_play")
        self.btn_next = self._hold_button(PIN_NEXT, "next", "hold_next")
        self.btn_prev = Button(PIN_PREV, bounce_time=0.03)
        self.btn_prev.when_pressed = lambda: put("prev")

    def show_overlay(self, text):
        self.overlay, self.overlay_until = text, time.monotonic() + OVERLAY_SEC

    # ---------- 表示
    def render(self, st, advance=True):
        title, artist = to_ascii(st.get("title", "")), to_ascii(st.get("artist", ""))
        new_title = (title + " - " + artist if title and artist else title) or st.get("idle_title", "")
        if new_title != self.title:
            self.title, self.offset = new_title, 0
        if len(self.title) <= 16:
            line1 = self.title
        else:
            loop = self.title + SCROLL_GAP
            line1 = (loop * 2)[self.offset:self.offset + 16]
            if advance and st.get("state") == "play":
                self.offset = (self.offset + 1) % len(loop)
        line2 = self.overlay if time.monotonic() < self.overlay_until else status_line(st)
        # 変わった行だけ書き直して、ちらつきを抑える
        for row, text in enumerate((line1, line2)):
            if self.shown[row] != text:
                self.lcd.write(text, row)
                self.shown[row] = text

    # ---------- メインループ
    def run(self):
        self.lcd.write("bgm-server", 0)
        self.lcd.write("connecting...", 1)
        self.player.start()
        next_draw = 0.0
        while True:
            timeout = max(0.0, next_draw - time.monotonic())
            try:
                event = self.events.get(timeout=timeout)
            except queue.Empty:
                event = None
            if event:
                self.player.handle(event)
            due = time.monotonic() >= next_draw
            if event or due:
                st = self.player.poll()
                if st is not None:
                    # 曲名を流すのは一定間隔のときだけ（操作のたびに速く流れないように）
                    self.render(st, advance=due)
                if due:
                    next_draw = time.monotonic() + INTERVAL


def main():
    panel = Panel(load_mode())

    def stop(*_):
        panel.lcd.clear()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    panel.run()


if __name__ == "__main__":
    main()
