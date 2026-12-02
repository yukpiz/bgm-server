#!/usr/bin/env bash
# モードを切り替える（Raspberry Pi 上で実行する）
#   ssh -t bgm-server bash ~/bgm-server/scripts/set-mode.sh bluetooth
#   share: 共有フォルダの曲を再生する / bluetooth: Bluetooth スピーカーとして使う
set -euo pipefail
mode="${1:-}"
case "$mode" in
  share|bluetooth) ;;
  *) echo "使い方: $0 share|bluetooth" >&2; exit 1 ;;
esac
sudo install -d -m 755 /etc/bgm-server
printf '# bgm-server のモード（share: 共有フォルダ / bluetooth: Bluetooth スピーカー）\nmode = %s\n' "$mode" \
  | sudo tee /etc/bgm-server/bgm.conf >/dev/null
systemctl --user restart bgm-panel.service
echo "モードを $mode に切り替えました。"
