#!/usr/bin/env python3
"""SC1602（ST7066U 互換）キャラクター LCD を 4 ビットモードで動かす小さなドライバー。

配線（BCM 番号）: RS=25, E=24, D4=23, D5=17, D6=27, D7=22。R/W は GND。
"""
import signal
import sys
import time

from gpiozero import DigitalOutputDevice

PINS = {"rs": 25, "e": 24, "d4": 23, "d5": 17, "d6": 27, "d7": 22}


class LCD:
    def __init__(self, pins=PINS, cols=16, rows=2):
        self.cols, self.rows = cols, rows
        self.rs = DigitalOutputDevice(pins["rs"])
        self.e = DigitalOutputDevice(pins["e"])
        self.data = [DigitalOutputDevice(pins[k]) for k in ("d4", "d5", "d6", "d7")]
        self._init()

    def _pulse(self):
        self.e.on()
        time.sleep(0.000001)
        self.e.off()
        time.sleep(0.0001)

    def _write4(self, nibble):
        for i, pin in enumerate(self.data):
            pin.value = (nibble >> i) & 1
        self._pulse()

    def _send(self, value, rs):
        self.rs.value = rs
        self._write4(value >> 4)
        self._write4(value & 0x0F)

    def command(self, value):
        self._send(value, 0)
        if value in (0x01, 0x02):  # 画面クリアとホームは時間がかかる
            time.sleep(0.002)

    def _init(self):
        time.sleep(0.05)
        self.rs.off()
        # 8 ビットモードの合図を 3 回送ってから 4 ビットモードへ切り替える
        for wait in (0.005, 0.0002, 0.0002):
            self._write4(0x03)
            time.sleep(wait)
        self._write4(0x02)
        self.command(0x28)  # 4 ビット、2 行、5x8 ドット
        self.command(0x0C)  # 表示 ON、カーソル OFF
        self.command(0x06)  # 書くたびに右へ進む
        self.clear()

    def clear(self):
        self.command(0x01)

    def write(self, text, row=0):
        """指定した行に、16 文字に合わせて書く（足りない分は空白、はみ出しは切る）。"""
        self.command(0x80 | (0x40 * row))
        for ch in text.ljust(self.cols)[: self.cols]:
            code = ord(ch)
            self._send(code if code < 0x80 else ord("?"), 1)


if __name__ == "__main__":
    lcd = LCD()
    lines = sys.argv[1:] or ["Hello, bgm-server", "LCD test OK!"]
    for i, line in enumerate(lines[:2]):
        lcd.write(line, i)
    # 終了すると GPIO が解放されて E が不安定になり、表示が乱れることがあるので待ち続ける
    print("表示しました。Ctrl+C で終了します")
    signal.pause()
