#!/usr/bin/env bash
# Raspberry Pi 上で実行するセットアップ（何度実行しても同じ結果になる）
set -euo pipefail
cd ~/bgm-server

# 必要なパッケージ
if ! command -v mpd >/dev/null || ! command -v mpc >/dev/null || ! command -v mount.cifs >/dev/null \
    || ! command -v kakasi >/dev/null || ! command -v bluealsa-aplay >/dev/null || ! command -v bt-agent >/dev/null \
    || ! python3 -c "import mpd, dbus" 2>/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    mpd mpc python3-mpd python3-gpiozero python3-dbus cifs-utils kakasi bluez bluez-alsa-utils bluez-tools
fi

# モードの設定（なければ共有フォルダモードにする。切り替えは scripts/set-mode.sh）
sudo install -d -m 755 /etc/bgm-server
if [ ! -f /etc/bgm-server/bgm.conf ]; then
  printf '# bgm-server のモード（share: 共有フォルダ / bluetooth: Bluetooth スピーカー）\nmode = share\n' \
    | sudo tee /etc/bgm-server/bgm.conf >/dev/null
fi

# Wi-Fi の省電力を切る。有効のままだと通信がときどき止まり、共有フォルダの曲が読み込めずに再生が止まる
sudo install -m 644 config/networkmanager-wifi-powersave.conf /etc/NetworkManager/conf.d/60-bgm-server-wifi-powersave.conf
sudo systemctl reload NetworkManager || true
sudo iwconfig wlan0 power off 2>/dev/null || true

# Bluetooth モードの準備。bluealsa は音を受け取る役だけにし、左右を混ぜた出口から鳴らす
sudo rfkill unblock bluetooth || true
sudo install -m 644 config/asound-bgm.conf /etc/alsa/conf.d/60-bgm-server.conf
sudo install -d -m 755 /etc/systemd/system/bluealsa.service.d /etc/systemd/system/bluealsa-aplay.service.d
sudo install -m 644 systemd/bluealsa.override.conf /etc/systemd/system/bluealsa.service.d/bgm-server.conf
sudo install -m 644 systemd/bluealsa-aplay.override.conf /etc/systemd/system/bluealsa-aplay.service.d/bgm-server.conf
sudo install -m 644 systemd/bgm-bt-agent.service /etc/systemd/system/
# MAX98357A のクロックを止めないよう、無音を流し続けるサービス（config/asound-bgm.conf の bgm_dmix を使う）
sudo install -m 644 systemd/bgm-silence.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable bgm-silence.service bluealsa.service bluealsa-aplay.service bgm-bt-agent.service
sudo systemctl restart bgm-silence.service bluealsa.service bluealsa-aplay.service bgm-bt-agent.service

# mpd はシステム全体のサービスではなく、このユーザーのサービスとして動かす
sudo systemctl disable --now mpd.service mpd.socket 2>/dev/null || true
# ログインしていなくても、起動時にユーザーのサービスを立ち上げる
sudo loginctl enable-linger "$USER"

# 音楽フォルダのマウント先（共有フォルダの設定は scripts/setup-share.sh で行う）
sudo install -d -m 755 /mnt/bgm-music
mkdir -p ~/.local/share/mpd/playlists ~/.local/state/bgm-server ~/.config/mpd ~/.config/systemd/user
ln -sf ~/bgm-server/config/mpd.conf ~/.config/mpd/mpd.conf

# 曲名をローマ字にするときの読みの辞書（任意。kakasi は EUC-JP の辞書しか読めないため変換して置く）
mkdir -p ~/.local/share/bgm-server
if [ -f ~/bgm-server/config/kakasi-dict.txt ]; then
  iconv -f utf-8 -t euc-jp ~/bgm-server/config/kakasi-dict.txt > ~/.local/share/bgm-server/kakasi-dict
fi

# 以前の LCD 表示サービス（bgm-lcd）は操作パネル（bgm-panel）に置き換えた
if [ -f ~/.config/systemd/user/bgm-lcd.service ]; then
  systemctl --user disable --now bgm-lcd.service || true
  rm -f ~/.config/systemd/user/bgm-lcd.service
fi
cp ~/bgm-server/systemd/bgm-panel.service ~/.config/systemd/user/

systemctl --user daemon-reload
# mpd は起動時に自動では立ち上げず、操作パネルがモードに合わせて起動・停止する
systemctl --user disable mpd.service 2>/dev/null || true
systemctl --user enable bgm-panel.service

# 共有フォルダモードでは、操作パネルが mpd を起動し、再生キューが空なら最初のプレイリストを読み込んで再生する
systemctl --user restart bgm-panel.service
echo "モード: $(grep -E '^\s*mode' /etc/bgm-server/bgm.conf | head -1)"
