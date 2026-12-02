#!/usr/bin/env bash
# Windows の共有フォルダを /mnt/bgm-music にマウントする設定を行う（Raspberry Pi 上で対話的に実行する）
#   ssh -t bgm-server bash ~/bgm-server/scripts/setup-share.sh
# 共有フォルダの場所・ユーザー名・パスワードは Raspberry Pi の中（/etc/bgm-server）にだけ保存する。
set -euo pipefail

MOUNT_POINT=/mnt/bgm-music
CRED_DIR=/etc/bgm-server
CRED_FILE=$CRED_DIR/smb-credentials
TAG="# bgm-server music share"

echo "共有フォルダの場所を入力してください。"
echo "  例: //192.168.0.10/share/music または smb://192.168.0.10/share/music"
read -r -p "場所: " share
read -r -p "Windows のユーザー名: " username
read -r -s -p "Windows のパスワード（表示されません）: " password
echo

# smb:// 形式や \\ 形式を //host/share/path 形式にそろえ、%20 などを元の文字に戻す
share=$(python3 -c 'import sys, urllib.parse as u; s = u.unquote(sys.argv[1]).replace("\\", "/"); s = s[len("smb:"):] if s.startswith("smb:") else s; print("//" + s.lstrip("/").rstrip("/"))' "$share")
# fstab では空白を \040 と書く
fstab_share=${share// /\\040}

sudo install -d -m 755 "$CRED_DIR"
printf 'username=%s\npassword=%s\n' "$username" "$password" | sudo tee "$CRED_FILE" >/dev/null
sudo chmod 600 "$CRED_FILE"
sudo install -d -m 755 "$MOUNT_POINT"

# 読み取り専用でマウントする。PC が落ちていても起動を止めず（nofail）、
# アクセスしたときにマウントを試みる（automount）ので、PC が戻れば自動でつながる
opts="credentials=$CRED_FILE,ro,uid=$(id -u),gid=$(id -g),iocharset=utf8,soft,nofail,_netdev,x-systemd.automount,x-systemd.mount-timeout=15"
# 目印のコメント行と、その次の行（前回の設定）を消してから書き直す
sudo sed -i "\|^$TAG\$|,+1d" /etc/fstab
printf '%s\n%s\n' "$TAG" "$fstab_share $MOUNT_POINT cifs $opts 0 0" | sudo tee -a /etc/fstab >/dev/null

sudo systemctl daemon-reload
unit=$(systemd-escape -p --suffix=automount "$MOUNT_POINT")
sudo systemctl restart "$unit"

echo
if ls "$MOUNT_POINT" >/dev/null 2>&1; then
  echo "マウントできました。中身:"
  ls "$MOUNT_POINT"
  mpc -q update || true
else
  echo "マウントできませんでした。場所・ユーザー名・パスワードと、PC の共有設定を確認してください。"
  echo "詳しいエラー: sudo journalctl -u $(systemd-escape -p --suffix=mount "$MOUNT_POINT") -n 20"
  exit 1
fi
