"""共有フォルダモードの再生担当。mpd で共有フォルダの曲を再生する。

プレイリストは、音楽フォルダ直下のフォルダ 1 つにつき 1 つ。
"""
import os
import subprocess
import sys
import time

from mpd import MPDClient, CommandError, ConnectionError as MPDConnectionError

from common import step_volume, to_ascii

MPD_HOST = "localhost"
MPD_PORT = 6600
RESCAN_SEC = 300        # 音楽フォルダを読み直す間隔（秒）。再生中は読み直さない
RECOVER_SEC = 10        # 出力エラーで止まったときに再生し直す最短の間隔（秒）
STATE_FILE = os.path.expanduser("~/.local/state/bgm-server/playlist")
VOLUME_STEP = 5         # つまみ 1 クリックで変わる音量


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


def song_title(song):
    """曲名タグがあればそれを、なければファイル名（拡張子なし）を返す。"""
    title = song.get("title")
    if isinstance(title, list):
        title = title[0]
    if title:
        return title
    path = song.get("file", "")
    return os.path.splitext(os.path.basename(path))[0] if path else ""


def song_artist(song):
    """歌手名タグ。複数あるときは「, 」でつなぐ。"""
    artist = song.get("artist", "")
    return ", ".join(artist) if isinstance(artist, list) else artist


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


class MpdPlayer:
    def __init__(self, show_overlay):
        self.show_overlay = show_overlay
        self.client = None
        self.playlist = load_saved_playlist()
        self.next_rescan = time.monotonic() + RESCAN_SEC
        self.next_recover = 0.0

    def start(self):
        # ペアリング済みのスマホが Bluetooth でつながって、音の出口を取り合わないように電源を切る
        try:
            subprocess.run(["bluetoothctl", "power", "off"], capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
        # Bluetooth モードで止めた mpd を起動する（起動済みなら何もしない）
        subprocess.run(["systemctl", "--user", "start", "mpd.service"], check=False)
        self.client = connect()

    def _guard(self, func, *args):
        """mpd との通信エラーを処理する。切れたらつなぎ直し、None を返す。"""
        try:
            return func(*args)
        except (OSError, MPDConnectionError):
            self.client = connect()
        except CommandError as e:
            # 共有フォルダにつながらないときなど。表示だけ出して続ける
            self.show_overlay("ERROR")
            print("mpd error:", e, file=sys.stderr, flush=True)
        return None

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
        """再生キューが空なら、前回のプレイリスト（なければ最初のもの）を読み込んで再生する。読み込んだら True。"""
        if int(status.get("playlistlength", 0)) > 0:
            return False
        names = self.playlists()
        if not names:
            return False
        name = self.playlist if self.playlist in names else names[0]
        self.load_playlist(name)
        return True

    # ---------- 操作
    def handle(self, event):
        self._guard(self._handle, event)

    def _handle(self, event):
        c = self.client
        status = c.status()
        if event in ("vol_up", "vol_down"):
            vol = step_volume(max(0, int(status.get("volume", 0))), event == "vol_up", VOLUME_STEP)
            c.setvol(vol)
            self.show_overlay("VOLUME %9d" % vol)
        elif event == "toggle":
            if status.get("state") == "play":
                # 前のエラーが残っていると、自分で止めたのに再生し直されてしまうので消しておく
                c.clearerror()
                c.pause(1)
            else:
                c.play()
        elif event == "next":
            c.next()
        elif event == "prev":
            c.previous()
        elif event == "hold_next":
            c.update()
            self.next_playlist()
        # hold_play（ボタン1 の長押し）は共有フォルダモードでは使わない

    # ---------- 状態
    def poll(self):
        """表示用の状態を返す。mpd とつながっていないときは None。"""
        return self._guard(self._poll)

    def _poll(self):
        c = self.client
        status = c.status()
        now = time.monotonic()
        if status.get("state") == "pause" and "error" in status and now >= self.next_recover:
            # 曲の読み込みが間に合わず音の出口が切れると、mpd は一時停止したままになるので再生し直す
            print("mpd error, resuming:", status["error"], file=sys.stderr, flush=True)
            c.clearerror()
            c.play()
            self.next_recover = now + RECOVER_SEC
            status = c.status()
        if now >= self.next_rescan and status.get("state") != "play":
            # ネットワーク越しの音楽フォルダは自動更新が効かないため、定期的に読み直す。
            # 再生中に読み直すと、再生中の曲の読み込みが詰まって止まることがあるので、止まっているときだけ行う
            c.update()
            self.next_rescan = now + RESCAN_SEC
        if "updating_db" not in status and self.ensure_queue(status):
            status = c.status()
        song = c.currentsong()
        length = int(status.get("playlistlength", 0))
        volume = status.get("volume", "-1")
        return {
            "state": status.get("state"),
            "title": song_title(song) if song else "",
            "artist": song_artist(song) if song else "",
            "idle_title": "NO MUSIC" if length == 0 else "",
            "pos": int(status["song"]) + 1 if "song" in status else 0,
            "length": length,
            "always_count": True,
            "volume": None if volume in ("-1", None) else int(volume),
        }
