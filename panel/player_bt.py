"""Bluetooth モードの再生担当。スマホから Bluetooth（A2DP）で届いた音を鳴らす。

音の受け取りと再生は bluez-alsa（bluealsa・bluealsa-aplay）が行い、ここでは次のことだけを行う。
  - スマホへの再生・一時停止・曲送りの指示と、曲名などの取得（BlueZ の MediaPlayer1）
  - 音量の変更（bluez-alsa の PCM の Volume）
  - ペアリングを受け付ける時間の管理と、ペアリングしたスマホの登録（Trusted）
ペアリングの承認は bgm-bt-agent サービス（bt-agent）が行う。
"""
import subprocess
import sys
import time

import dbus

from common import step_volume

BLUEZ = "org.bluez"
BLUEALSA = "org.bluealsa"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
MEDIA_PLAYER = "org.bluez.MediaPlayer1"
PCM = "org.bluealsa.PCM1"

PENDING_SEC = 2.0       # 再生／一時停止を押してから、スマホの返事を待たずに表示を切り替えておく時間（秒）
PAIRING_SEC = 60        # ボタン1 の長押しでペアリングを受け付ける時間（秒）
VOLUME_STEP = 5         # つまみ 1 クリックで変わる音量（0〜100）
VOLUME_MAX = 127        # bluez-alsa の音量の最大値（左右それぞれ 7 ビット）
# スマホから届く再生状態を、表示用の状態（play / pause / stop）に置き換える
STATES = {"playing": "play", "forward-seek": "play", "reverse-seek": "play",
          "paused": "pause", "stopped": "stop"}


def to_percent(raw):
    """bluez-alsa の Volume（上位 8 ビットが左、下位 8 ビットが右。最上位ビットはミュート）を 0〜100 にする。"""
    left = (int(raw) >> 8) & 0x7F
    return round(left * 100 / VOLUME_MAX)


def from_percent(percent):
    level = round(percent * VOLUME_MAX / 100)
    return dbus.UInt16((level << 8) | level)


class BluetoothPlayer:
    def __init__(self, show_overlay):
        self.show_overlay = show_overlay
        self.bus = None
        self.adapter = None
        self.pairing_until = 0.0
        self.player = None      # 再生中のスマホの MediaPlayer1 のパス
        self.status = None      # スマホから届いた再生状態（playing など）
        self.pcm = None         # 音量を変える bluez-alsa の PCM のパス
        self.volume = None
        self.pending, self.pending_until = None, 0.0   # 先に切り替えておく表示（play / pause）

    def start(self):
        # 共有フォルダモードの mpd が音の出口を使わないように止める
        subprocess.run(["systemctl", "--user", "stop", "mpd.service"], check=False)
        self.bus = dbus.SystemBus()
        while self.adapter is None:
            try:
                self.adapter = self._find_adapter()
            except dbus.exceptions.DBusException as e:
                print("bluetooth error:", e, file=sys.stderr, flush=True)
            if self.adapter is None:
                time.sleep(2)
        # 電源を入れる。ペアリングは、ボタン1 を長押ししたときだけ受け付ける
        self._set(BLUEZ, self.adapter, ADAPTER, "Powered", dbus.Boolean(True))
        self._set(BLUEZ, self.adapter, ADAPTER, "Discoverable", dbus.Boolean(False))
        self._set(BLUEZ, self.adapter, ADAPTER, "Pairable", dbus.Boolean(False))

    # ---------- D-Bus
    def _objects(self, service, path):
        manager = dbus.Interface(self.bus.get_object(service, path), OBJECT_MANAGER)
        return manager.GetManagedObjects()

    def _set(self, service, path, interface, name, value):
        props = dbus.Interface(self.bus.get_object(service, path), PROPERTIES)
        props.Set(interface, name, value)

    def _call(self, path, method):
        player = dbus.Interface(self.bus.get_object(BLUEZ, path), MEDIA_PLAYER)
        getattr(player, method)()

    def _find_adapter(self):
        for path, ifaces in self._objects(BLUEZ, "/").items():
            if ADAPTER in ifaces:
                return path
        return None

    # ---------- ペアリング
    def start_pairing(self):
        self._set(BLUEZ, self.adapter, ADAPTER, "PairableTimeout", dbus.UInt32(PAIRING_SEC))
        self._set(BLUEZ, self.adapter, ADAPTER, "DiscoverableTimeout", dbus.UInt32(PAIRING_SEC))
        self._set(BLUEZ, self.adapter, ADAPTER, "Pairable", dbus.Boolean(True))
        self._set(BLUEZ, self.adapter, ADAPTER, "Discoverable", dbus.Boolean(True))
        self.pairing_until = time.monotonic() + PAIRING_SEC

    def stop_pairing(self):
        self.pairing_until = 0.0
        self._set(BLUEZ, self.adapter, ADAPTER, "Discoverable", dbus.Boolean(False))
        self._set(BLUEZ, self.adapter, ADAPTER, "Pairable", dbus.Boolean(False))

    # ---------- 操作
    def handle(self, event):
        try:
            self._handle(event)
        except dbus.exceptions.DBusException as e:
            print("bluetooth error:", e, file=sys.stderr, flush=True)

    def _handle(self, event):
        if event == "hold_play":
            self.start_pairing()
            return
        if event in ("vol_up", "vol_down"):
            if self.pcm is None or self.volume is None:
                return
            vol = step_volume(self.volume, event == "vol_up", VOLUME_STEP)
            self._set(BLUEALSA, self.pcm, PCM, "Volume", from_percent(vol))
            self.volume = vol
            self.show_overlay("VOLUME %9d" % vol)
            return
        if self.player is None:
            return
        if event == "toggle":
            playing = STATES.get(str(self.status)) == "play"
            self._call(self.player, "Pause" if playing else "Play")
            # スマホから新しい状態が届くまで少しかかるため、表示だけ先に切り替える
            self.pending, self.pending_until = ("pause" if playing else "play"), time.monotonic() + PENDING_SEC
        elif event == "next":
            self._call(self.player, "Next")
        elif event == "prev":
            self._call(self.player, "Previous")
        # hold_next（ボタン2 の長押し）は Bluetooth モードでは使わない

    # ---------- 状態
    def poll(self):
        try:
            return self._poll()
        except dbus.exceptions.DBusException as e:
            print("bluetooth error:", e, file=sys.stderr, flush=True)
            self.player = self.pcm = None
            return {"state": None, "title": "BLUETOOTH", "line2": "BT ERROR"}

    def _poll(self):
        objects = self._objects(BLUEZ, "/")
        connected = {}
        for path, ifaces in objects.items():
            dev = ifaces.get(DEVICE)
            if not dev:
                continue
            if dev.get("Paired") and not dev.get("Trusted"):
                # ペアリングしたスマホは、次から自動でつながるように登録する
                self._set(BLUEZ, path, DEVICE, "Trusted", dbus.Boolean(True))
            if dev.get("Connected"):
                connected[path] = dev

        adapter = objects.get(self.adapter, {}).get(ADAPTER, {})
        pairing = ""
        if self.pairing_until:
            left = self.pairing_until - time.monotonic()
            if left <= 0 or not adapter.get("Discoverable"):
                self.stop_pairing()
            else:
                pairing = "PAIRING %7ds" % int(left + 0.999)

        # 曲の情報は、つながっているスマホの MediaPlayer1 から取る
        self.player, track, self.status = None, {}, None
        for path, ifaces in objects.items():
            mp = ifaces.get(MEDIA_PLAYER)
            if mp and mp.get("Device") in connected:
                self.player, track, self.status = path, mp.get("Track", {}), mp.get("Status")
                break

        self.pcm, self.volume = None, None
        if connected:
            for path, ifaces in self._objects(BLUEALSA, "/org/bluealsa").items():
                pcm = ifaces.get(PCM)
                if pcm and pcm.get("Device") in connected and pcm.get("Mode") == "source":
                    self.pcm, self.volume = path, to_percent(pcm.get("Volume", 0))
                    break

        if not connected:
            return {"state": None, "title": "BLUETOOTH", "line2": pairing or "BT WAIT"}
        name = str(next(iter(connected.values())).get("Alias", ""))
        state = STATES.get(str(self.status), "stop") if self.player else "stop"
        if self.pending:
            if state == self.pending or time.monotonic() >= self.pending_until:
                self.pending = None     # スマホの状態が追いついた（または待ちきれなかった）
            else:
                state = self.pending
        return {
            "state": state,
            "title": str(track.get("Title", "")) or name,
            "artist": str(track.get("Artist", "")) if track.get("Title") else "",
            "pos": int(track.get("TrackNumber", 0)),
            "length": int(track.get("NumberOfTracks", 0)),
            "prefix": "BT ",
            "volume": self.volume,
            "line2": pairing or None,
        }
