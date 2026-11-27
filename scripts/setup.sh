#!/usr/bin/env bash
# Raspberry Pi 上で実行するセットアップ（何度実行しても同じ結果になる）
set -euo pipefail
cd ~/bgm-server

# 必要なパッケージ
if ! command -v mpd >/dev/null || ! command -v mpc >/dev/null || ! python3 -c "import mpd" 2>/dev/null; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends mpd mpc python3-mpd python3-gpiozero
fi

# mpd はシステム全体のサービスではなく、このユーザーのサービスとして動かす
sudo systemctl disable --now mpd.service mpd.socket 2>/dev/null || true
# ログインしていなくても、起動時にユーザーのサービスを立ち上げる
sudo loginctl enable-linger "$USER"

mkdir -p ~/music ~/.local/share/mpd/playlists ~/.config/mpd ~/.config/systemd/user
ln -sf ~/bgm-server/config/mpd.conf ~/.config/mpd/mpd.conf
cp ~/bgm-server/systemd/bgm-lcd.service ~/.config/systemd/user/

systemctl --user daemon-reload
systemctl --user enable mpd.service bgm-lcd.service
systemctl --user restart mpd.service
sleep 2

# 初回だけ: 音楽フォルダの曲を全部登録して、リピート再生を始める
mpc -q update --wait
if [ "$(mpc playlist | wc -l)" -eq 0 ]; then
  mpc -q add /
  mpc -q repeat on
  mpc -q volume 100
  mpc -q play
fi

systemctl --user restart bgm-lcd.service
mpc status
