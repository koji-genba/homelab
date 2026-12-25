# ZFSスナップショット運用

pve1のスナップショットの取得と削除は[sanoid](https://github.com/jimsalterjrs/sanoid)に任せる。
判断の理由は[ADR-0020](../adr/0020-sanoid-snapshots.md)を参照する。

> **反映状況（2026-12-26）**: repoに実装しただけで、pve1には未反映。[切り替え手順](#切り替え手順初回だけ)が終わるまで、
> 実機では以前の`mover.sh`（sharedを05:00のmover完了後）と`archive-snapshot.sh`（archiveを04:30）が
> スナップショットを取り続ける。`apps`の自動スナップショットはまだ無い。

## 対象と世代

正本は[pve1 Ansible rootのgroup_vars/pve.yml](../../files/infrastructure/ansible/pve1/group_vars/pve.yml)の
`zfs_snapshots_datasets`と`zfs_snapshots_keep`。`zfs_snapshots` roleが`/etc/sanoid/sanoid.conf`を生成する。

| 対象 | 内容 |
| --- | --- |
| `tank-gen2/data/shared` | SMBの共有。SSD（cache-pool）に残るファイルは含まない |
| `tank-gen3/data/archive` | 長期保管 |
| `tank-gen2/data/apps` | SillyTavern、stashPad、Open WebUIのデータ |

子datasetは含まない。次のものは対象にしない。

| 対象外 | 理由 |
| --- | --- |
| `tank-gen3/data/ai` | 再取得できる |
| `tank-gen2/data/agent-backups`、`tank-gen2/data/vm-backups` | バックアップ自体に世代がある |
| `tank-gen1/data/scratch`、`tank-gen1/data/hermes` | 消えてもよい |
| `vmpool`のVM disk | Apps VMは[週次vzdump](proxmox-host-recovery.md#apps-vmの週次vzdump)で取る |
| `cache-pool` | moverがtank-gen2へ移した後に取る |

時刻はすべて日本時間で、同じ日に重なった種別も別々に取る。

| 種別 | 時刻 | 世代 |
| --- | --- | --- |
| 日次 | 毎日05:30 | 14 |
| 週次 | 月曜05:30 | 8 |
| 月次 | 1日05:30 | 12 |

- 名前は`autosnap_YYYY-MM-DD_HH:MM:SS_daily`（または`_weekly`、`_monthly`）。
- `sanoid.timer`が15分ごとに動き、予定時刻以降の分がまだ無い種別だけを取る。停止中に過ぎた分は、起動後に1個だけ取る。
- 削除するのは、世代数を超え、かつ「世代数×期間」（月次は1か月を31日と数える）より古いものだけ。
  このため月次は、月初の約1週間は13個になる。
- 削除の対象は`autosnap`で始まる名前だけ。手動のスナップショットは消えないので、不要になったら自分で消す。
  手動のものに`autosnap`で始まる名前を付けない。
- mover（05:00）とは独立している。moverが失敗しても、まだ動いていても取る。
- Debianのunitは`TZ=UTC`なので、`sanoid.service`と`sanoid-prune.service`のdrop-inで`TZ=Asia/Tokyo`にしている。

同じpoolの中の世代なので、poolの故障には備えられない。別媒体のバックアップの代わりにはならない。

## 確認

pve1で実行する。

```sh
systemctl list-timers sanoid.timer homelab-snapshot-check.timer
zfs list -t snapshot -s creation -o name,creation,used tank-gen2/data/shared
sanoid --monitor-snapshots   # 正常なら OK で始まる1行、終了コード0
zpool status -x              # 正常なら all pools are healthy の1行だけ
journalctl -u sanoid.service -u sanoid-prune.service --since yesterday
```

## 通知

`homelab-snapshot-check.timer`が毎日08:00に`sanoid --monitor-snapshots`と`zpool status -x`を実行する。
後者はimport済みの全pool（cache-pool、vmpool、tank-gen1を含む）を見る。
異常（実行の失敗と時間切れを含む）があるときだけDiscordへ送り、続く間は毎日送る。
sanoidは取得や削除に失敗しても終了コード0で終わるため、実際にあるスナップショットの新しさで判定する。

| 種別 | WARN | CRIT |
| --- | --- | --- |
| 日次 | 26時間 | 48時間 |
| 週次 | 8日 | 10日 |
| 月次 | 33日 | 40日 |

05:30の日次が取れなければ、その日の08:00（最新が26時間半前）にWARNが届く。
次の日も取れなければ、その日の08:00（50時間半前）にCRITになる。

次のことには気づけない。

- pve1が停止している、またはDiscordへ届かない（送信の失敗は`homelab-snapshot-check.service`がfailedになる）。
- 削除の失敗。古いものが残り続けるだけなので、通知は出ない。
- tank-gen1、cache-pool、vmpoolがimportされていないこと。`zpool status -x`には出てこない。
  tank-gen2とtank-gen3なら、対象のスナップショットが見つからずCRITになる。

通知が届いたら、上の確認コマンドで原因を調べる。取り直すときは`systemctl start sanoid.service`を実行する。
予定時刻以降の分が既にあれば何も取らない。直ったら`systemctl start homelab-snapshot-check.service`を実行し、
`journalctl -u homelab-snapshot-check.service`に`異常なし`と出ることを確認する。

送信は`/usr/local/sbin/homelab-discord-send`が行う。標準入力の文をそのまま送る汎用の道具で、
webhookは`nut` roleが置く`/etc/nut/discord-webhook`を読む。

## ファイルの復元

この手順は実機で未検証。pve1で、スナップショットの中から必要なファイルだけをコピーして戻す。
`.zfs`は`ls -a`にも出ないが、パスを指定すれば読める。

```sh
ls /mnt/tank-gen2/data/shared/.zfs/snapshot/
cp -a '/mnt/tank-gen2/data/shared/.zfs/snapshot/<スナップショット名>/<パス>' '/mnt/shared/<パス>.restored'
```

- 今のファイルに上書きせず、別名で戻して中身を確かめてから置き換える。
- `shared`は`/mnt/shared`（mergerfs）側へ、`archive`と`apps`はそれぞれのmountpointへ戻す。
- `apps`は、使っているアプリを止めてから戻す。動いているアプリのデータを止めずに取っているため、
  データベースは電源断の直後と同じ状態になる。
- `zfs rollback`は使わない。dataset全体が戻り、それより新しいスナップショットと変更が消える。

## 対象や世代の変更

1. `group_vars/pve.yml`を編集し、PRでレビューする。
2. 管理端末で差分を確認し、承認後に反映する。

   ```sh
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags zfs_snapshots --check --diff'
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags zfs_snapshots'
   ```

3. 15分ほど待ち、上の確認コマンドで新しい対象に3種別が1個ずつあることを確認する。

- 世代数を0にすると、その種別の`autosnap`が次の実行ですべて消える。
- 対象から外したdatasetのスナップショットは消えずに残る。不要なら手で消す。
- 対象のdatasetを`zfs send`・`receive`している間は、世代の削除が次回以降に延びる。

## 手動のスナップショット

大量の書き込みや移行の前に取る。自動では消えない。

```sh
zfs snapshot tank-gen2/data/shared@pre-migration-YYYYMMDD
zfs destroy tank-gen2/data/shared@pre-migration-YYYYMMDD
```

2026-12-26時点で残っている手動のものは次の2つ。

| スナップショット | 用途 |
| --- | --- |
| `tank-gen3/data/archive@verified-20261031` | tank-gen3への移行後の基準点 |
| `tank-gen2/data/apps@pre-rename-20261219` | [#190の改名](nfs-export.md#移行前snapshotの保持と削除)の切り戻し用。最低14日間保持する |

## 切り替え手順（初回だけ）

未実施。以前のスナップショットをsanoidの名前に変えて世代を引き継いでから、sanoidを動かす。
改名しないと、以前の分は数えられず、削除もされずに残る。

04:30〜05:30を避けて行う。改名と反映の間に以前のジョブが動くと、古い形式の名前がまた増えるためである。

1. 管理端末で差分を確認する。sanoidが未導入でも最後まで通り、改名が必要なスナップショットと、
   生成される`sanoid.conf`が表示される。

   ```sh
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags storage_jobs,zfs_snapshots --check --diff'
   ```

2. pve1で、次の形に完全一致するものだけを`zfs rename`で改名する。1回限りの作業なので、スクリプトはrepoに置かない。

   | dataset | 以前の名前 |
   | --- | --- |
   | `tank-gen2/data/shared` | `daily-YYYY-MM-DD`、`weekly-YYYY-MM-DD`、`monthly-YYYY-MM-DD` |
   | `tank-gen3/data/archive` | `daily-YYYYMMDD`、`weekly-YYYYMMDD`、`monthly-YYYYMMDD` |

   新しい名前は`autosnap_<日時>_<種別>`で、日時には各スナップショットの`creation`を日本時間で使う。
   前後で`zfs list -H -t snapshot -d 1 -o name,creation`を保存し、数と`creation`が変わらないことを確かめる。
   `/var/cache/sanoid`に古い一覧が残っていれば`rm -f /var/cache/sanoid/snapshots.txt`で消す。
   残っていると新しい名前が最長15分見えず、余分に取り直す。初回はsanoidが未導入なので、通常は無い。
3. すぐに反映する。sanoidの導入、以前のジョブの削除の順に進む。2つのtagは一緒に指定する。
   `zfs_snapshots`だけを反映すると、以前のジョブも残って二重に取る。
   古い形式の名前が残っていれば、sanoidを導入する前に止まる。以前のジョブはまだ動いているので、
   残りを改名してからもう一度反映する。

   ```sh
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags storage_jobs,zfs_snapshots'
   ```

4. 15分以内に最初の取得が動く。引き継いだ分は05:30より前に取られているため、予定時刻以降の分が無いとみなされ、
   3つのdatasetに日次・週次・月次が1個ずつ増える。世代数を超えた種別は、続く削除で古いものから減る。
5. 確認コマンドと`systemctl start homelab-snapshot-check.service`で異常が無いことを確かめ、
   手順1のcheckが`changed=0`になることを確認する。
6. 翌日の05:30以降に日次が増えていることを確認し、このページの反映状況を更新する。

`/var/log/archive-snapshot.log`とそのローテーション済みファイルは残る。不要になったら手で消す。

止めたいときは`systemctl disable --now sanoid.timer`を実行する。取得と削除が止まり、既存のスナップショットは残る。
