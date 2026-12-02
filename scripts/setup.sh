#!/usr/bin/env bash
# Raspberry Pi 上で実行するセットアップ（何度実行しても同じ結果になる）
set -euo pipefail
cd ~/bgm-server

# 必要なパッケージ
if ! command -v mpd >/dev/null || ! command -v mpc >/dev/null || ! command -v mount.cifs >/dev/null \
    || ! command -v kakasi >/dev/null || ! python3 -c "import mpd" 2>/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    mpd mpc python3-mpd python3-gpiozero cifs-utils kakasi
fi

# mpd はシステム全体のサービスではなく、このユーザーのサービスとして動かす
sudo systemctl disable --now mpd.service mpd.socket 2>/dev/null || true
# ログインしていなくても、起動時にユーザーのサービスを立ち上げる
sudo loginctl enable-linger "$USER"

# 音楽フォルダのマウント先（共有フォルダの設定は scripts/setup-share.sh で行う）
sudo install -d -m 755 /mnt/bgm-music
mkdir -p ~/.local/share/mpd/playlists ~/.local/state/bgm-server ~/.config/mpd ~/.config/systemd/user
ln -sf ~/bgm-server/config/mpd.conf ~/.config/mpd/mpd.conf

# 曲名をローマ字にするときの読みの辞書（kakasi は EUC-JP の辞書しか読めない）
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
systemctl --user enable mpd.service bgm-panel.service
systemctl --user restart mpd.service
sleep 2
mpc -q update || true

# 再生キューが空なら、操作パネルが最初のプレイリストを読み込んで再生する
systemctl --user restart bgm-panel.service
mpc status || true
