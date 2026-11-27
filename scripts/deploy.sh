#!/usr/bin/env bash
# PC から bgm-server へファイルを送り、Raspberry Pi 側のセットアップを実行する
set -euo pipefail
HOST="${1:-bgm-server}"
cd "$(dirname "$0")/.."
tar -c --exclude=.git --exclude=__pycache__ . | ssh "$HOST" 'mkdir -p ~/bgm-server && tar -x -C ~/bgm-server'
ssh "$HOST" 'bash ~/bgm-server/scripts/setup.sh'
