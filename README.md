# bgm-server

Raspberry Pi Zero W で BGM を流し続けるための音楽再生サーバーです。再生は mpd で行い、再生中の曲名と状態をキャラクター LCD に表示します。

## 構成

| 項目 | 内容 |
|---|---|
| 本体 | Raspberry Pi Zero W（Raspberry Pi OS Lite 32bit） |
| 再生 | mpd（ユーザーサービスとして起動）、`~/music` の曲をリピート再生 |
| 音声出力 | 現在は GPIO18 の PWM と 2SC3355 の簡易アンプ（モノラル）。今後 MAX98357A（I2S）に置き換える予定 |
| 表示 | 16 文字×2 行のキャラクター LCD（Sunlike SC1602BBWB、3.3V 品、4 ビット接続） |

## LCD の配線

| LCD | 接続先 |
|---|---|
| 1（VDD） | 3.3V（物理ピン 1） |
| 2（VSS） | GND |
| 3（Vo） | 約 2.5kΩ を介して GND（文字の濃さ） |
| 4（RS） | GPIO25 |
| 5（R/W） | GND |
| 6（E） | GPIO24 |
| 11〜14（DB4〜DB7） | GPIO23、GPIO17、GPIO27、GPIO22 |
| A | 100Ω を介して 5V |
| K | GND |

SC1602 は一般的なキャラクター LCD と 1 番・2 番ピン（VDD・VSS）の並びが逆です。また 3.3V 品のため、VDD に 5V を接続しないでください。

## 表示内容

- 1 行目: 曲名（タグがなければファイル名）。16 文字を超える場合は横に流れます
- 2 行目: 再生状態（PLAY / PAUS / STOP）、何曲目か、音量

LCD は英数字とカタカナのみ表示できるため、それ以外の文字は `?` で表示されます。

## セットアップ

PC から次を実行すると、ファイルを Raspberry Pi に送ってセットアップします（SSH のホスト名は `bgm-server` を想定しています）。

```bash
./scripts/deploy.sh
```

セットアップでは、mpd・mpc などのインストール、mpd と LCD 表示のユーザーサービス登録、起動時の自動起動の設定、初回のプレイリスト作成を行います。電源を入れると、前回止めたときの状態から再生を再開します。

## 操作

```bash
ssh bgm-server mpc status     # 状態の確認
ssh bgm-server mpc next       # 次の曲
ssh bgm-server mpc volume 80  # 音量
```

曲を追加する場合は `~/music` に置いてから `mpc update` と `mpc add /` を実行します。

## 今後の予定

- ロータリーエンコーダーとボタンでの操作（音量、曲送り、停止）
- MAX98357A（I2S）への置き換え
- 家族の共有フォルダとの同期
