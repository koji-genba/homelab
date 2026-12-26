# tank-gen3運用

この文書はai・archiveをtank-gen3へ切り替えた後の運用契約である。日付付きの実施記録は
その時点の確認結果を示し、再起動試験の合格を意味しない。[ADR-0010](../adr/0010-tank-gen3-cold-pool.md)、
[NFS export契約](nfs-export.md)、[ホスト復旧](proxmox-host-recovery.md)を併せて参照する。

## poolとdataset

| 項目 | 設定 |
| --- | --- |
| pool | `tank-gen3`、Seagate BarraCuda ST24000DM001-3Y7103 24TB ×2 mirror、FW DN02 |
| disk全体のby-id | `ata-ST24000DM001-3Y7103_ZXA2KJFS`、`ata-ST24000DM001-3Y7103_K1N00Y6B` |
| 接続 | LSI SAS2008 / SAS9211-8i、FW 20.00.07.00 |
| 作成時 | `ashift=12` |
| poolのdataset既定値 | `compression=lz4`、`atime=off`、`xattr=sa`、`dnodesize=legacy` |
| mountpoint | `/mnt/tank-gen3`、用途別は`/mnt/tank-gen3/data/<用途>` |
| `data/ai` | `recordsize=1M`、通常のsnapshot取得対象外 |
| `data/archive` | `recordsize=1M`、`readonly=off`（書き込み可）、[自動snapshot](#archiveの自動snapshot)の対象 |

CMRの製品で、HAMR採用の可能性は高いが、当該型番・FWのメーカーによる直接の明記は未確認。
HAMR採用を断定して保守方針を変えない。導入前のSMART long test合格を必須にする。
long testは読み出しの検査であり、ホストからの全面書込み検査の代わりではない。

## 起動とscrub

poolを作成・importしたら、`zfs-import@tank\x2dgen3.service`を必ずenableする。
pve1 Ansibleの`zfs_import` roleで行う（[手順](proxmox-host-recovery.md#データpoolのimportとmergerfs)）。
既にimport済みのpoolにunitをstartしない。
全5 poolの個別importを揃え、次の計画再起動でimport → dataset mount → NFSの順とclient復帰を確認する。

Debianの既定scrubからこのpoolだけを外し、四半期のtimerで実行する。
設定はpve1 Ansible rootの`zfs_scrub` roleで行う。unitは
[tank-gen3-scrub.service](../../files/infrastructure/ansible/pve1/roles/zfs_scrub/files/tank-gen3-scrub.service)と
[tank-gen3-scrub.timer](../../files/infrastructure/ansible/pve1/roles/zfs_scrub/files/tank-gen3-scrub.timer)。
poolをimportした後、管理端末で差分を確認してから反映する。

```sh
make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags zfs_scrub --check --diff'
make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags zfs_scrub'
```

roleはunitを置いてtimerを有効化・起動し、有効で稼働中であることを確かめた後にだけ
`org.debian:periodic-scrub=disable`を設定する。timerがないままこのpropertyを設定すると、
tank-gen3はどこからもscrubされなくなるためである。scrubそのものは開始しない。

ホストのローカル時刻で1・4・7・10月の1日03:30に開始し、第2日曜の既存pool scrubと重ねない。
`Persistent=false`で停止期間分の起動直後の追いつき実行を避ける。予定日に停止していた場合は
他poolのscrub・long testと重ならない保守枠で手動実行し、完了とエラー数を記録する。
他の仕組みでtank-gen3の月次timerが有効なら停止・無効化し、二重実行を防ぐ。

反映後、pve1で確認する。

```sh
zfs get org.debian:periodic-scrub tank-gen3
systemctl list-timers --all '*scrub*'
zpool status tank-gen3
```

### 初回scrubの実施記録（2026-11-03〜04）

SMART long testだけとしたならし運転を補うため、移行後の書き込みを確認する初回scrubを実施した。

| 項目 | 結果 |
| --- | --- |
| 開始 | 2026-11-03 21:03 |
| 完了 | 2026-11-04 05:09 |
| 所要時間 / 対象量 | 8時間6分 / 5.21T |
| 修復 / エラー | 0B / 0 |

時刻はホストのローカル時刻。以後は上記の四半期scrubで確認する。

## ドライブ監視

pve1のsmartmontools 7.5に同梱の`smartd.conf(5)`のDEVICESCAN節を確認した。
DEVICESCAN以降の行は無視される。先行する個別行と同じデバイスはscanから除外され、
比較時にはsymlinkが解決され、同一identify情報でも重複が除外される。
したがって、次の個別2行を既存DEVICESCANの**前**に置き、既存diskの監視を維持する。
`-l scterc,70,70`はsmartd起動時にだけ適用される（単位は0.1秒）。

```text
/dev/disk/by-id/ata-ST24000DM001-3Y7103_ZXA2KJFS -a -n standby -m root -M exec /usr/share/smartmontools/smartd-runner -l scterc,70,70 -W 4,45,50 -R 193
/dev/disk/by-id/ata-ST24000DM001-3Y7103_K1N00Y6B -a -n standby -m root -M exec /usr/share/smartmontools/smartd-runner -l scterc,70,70 -W 4,45,50 -R 193
DEVICESCAN -d removable -n standby -m root -M exec /usr/share/smartmontools/smartd-runner
```

`/etc/smartd.conf`はpve1 Ansibleの`smartd` roleが[group_vars/pve.yml](../../files/infrastructure/ansible/pve1/group_vars/pve.yml)から
生成し、置き換える前の版は時刻入りで控える。pve1上で直接編集しない。

```sh
make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags smartd --check --diff'
make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags smartd'
```

smartd再起動後は、両serialのopen・監視登録、
ERCのread/writeが7.0秒であることをjournalと`smartctl -l scterc`で確認する。
電源断後のERC保持を前提にせず、再起動後にも確認する。
`-W 4,45,50`は温度差4℃、45℃以上の情報ログ、50℃以上の重大ログ・通知を設定する。
負荷停止や電源断を自動実行する設定ではない。冷却と、root宛メールからDiscordに届く[通知経路](proxmox-host-recovery.md#障害通知)を確認する。
2026-11-04に、導入時のsmartd設定とzpool cacheの時刻入りbackupを削除した。

スピンダウンは使わず、EPCのstandby_zは無効のまま、PUISも有効にしない。
NFSのアクセス待ちと回転開始・停止の反復を避ける。idle_bは既定の10分でのヘッド退避を維持する。
`Load_Cycle_Count`（SMART 193、定格60万回）は値と通電時間を定期的に記録し、
前回からの増分/日を見て退避が過度に繰り返されていないか判断する。
併せて代替済み・代替待ち・訂正不能・CRCの増加、温度とSCT温度履歴の最大値を確認する。

## 移行とNFSの切り替え条件

以下は当時の移行手順として保持する。旧datasetとaiの移行用snapshotは2026-11-04に削除済みであり、
旧コピーへの切り戻しには使えない。現在の状態は次節の実施記録を参照する。

旧`tank-gen2/data/ai`と`tank-gen1/data/archive`は子datasetがないことを確認してから、
writer稼働中に初回snapshotをsendし、`recv -u`で新datasetを作る。mountpointとrecordsizeは受信時に指定する。
archiveは旧recordsizeが128Kでも、受信時の1M指定で既存ブロックは書き直されない。
移行時はai snapshotを通常運用の保持対象に加えず、切り戻し不要の確認後に整理する方針とした。

Appsのstorage roleは`state: mounted`でfstabを更新し、その後`findmnt`で参照元・nfs4・ro/rwを検証する。
既存mountのsourceが変わる場合、fstab更新だけで正しい参照元への付け替えが完了するとは限らない。
writerを停止し、旧mountを**明示的に通常unmount**してからAnsibleを適用する。busyなら原因を調べ、
`-l`や`-f`で隠さない。mount guardはmarker名・値に加えsourceも検査するため、旧mountでは通らない。

初回転送後、reconcileのtimer停止・実行終了・既存pause/pending確認、新規pause作成の順で競合を防ぐ。
Appsのhf-downloaderとSambaは既存checkoutのCompose定義でdownする。project別systemd serviceは存在しない。
archiveのwriterはSamba `[archive]`のみだが、確実な停止のためSamba container全体を停止する。
DGXは利用者がwriterを止め、両機の`mnt-ai.automount`とmountを外す。

差分sendのGUID一致を確認して旧datasetをreadonly・非exportにし、新datasetをmountしてからexportを再読込する。
ai markerの`10002:10002`、archive markerの`0:0`と、それぞれ0644・値を保持する。
旧datasetは検証完了までreadonly・非exportで残し、削除は別作業とする方針だった。

両exportが揃ったら、切り替え用branchの同じ定義からAnsibleを適用し、mount guard、DGX、
Samba readと小さいhf-downloader取得を確認する。mainへのマージは切り替えの完了時とする。
Ansibleはアプリやtimerを起動し得るので、差分send前には適用しない。

## 旧コピー削除の実施記録（2026-11-04）

2026-11-04 22:19に、検証用に残していた移行前の旧コピーとaiの移行用snapshotを削除した。
削除前に、旧2 datasetがreadonlyで、新側と`@to-gen3-2`のGUIDが一致し、`zfs diff`による
ファイル変更が各0件であることを確認した。稼働中のexportと`/etc/exports`に旧datasetがなく、
DGX 2台とApps VMからも参照されていないことを確認した。

| 対象 | 削除内容 |
| --- | --- |
| `tank-gen2/data/ai` | 旧dataset（2.28T）と`@to-gen3-1`・`@to-gen3-2` |
| `tank-gen1/data/archive` | 旧dataset（687G）と`@to-gen3-1`・`@to-gen3-2` |
| `tank-gen3/data/ai` | `@to-gen3-1`・`@to-gen3-2`のみ。現行datasetは維持 |

削除後のtank-gen2は使用12.6T、空き7.41T、使用率62%。tank-gen1は`tank-gen1/data`だけが残る
データの無いpoolとなった。archiveの2つ目のコピーにする案は見送り、使い道は未決定で
[issue #186](https://github.com/koji-genba/homelab/issues/186)で扱う。
`tank-gen3/data/archive`の`@to-gen3-1`・`@to-gen3-2`・`@verified-20261031`は残しており、
これらの見直しも同issueで扱う。

2026-11-04 23:57の補足: 現行archiveの`@to-gen3-1`・`@to-gen3-2`を削除した。
送信元の旧datasetは同日22:19に削除済みで、差分転送の起点としての用途は無くなった。
両snapshotは0Bで、残した`@verified-20261031`と内容が同じであることを確認済み。
移行後の基準点には`@verified-20261031`だけを残し、保持の見直しは
[issue #185](https://github.com/koji-genba/homelab/issues/185)で扱う。
削除後に残すものの現存と全poolのhealthyを確認した。

## archiveの自動snapshot

archiveは通常も`readonly=off`とし、Sambaから書き込み可能にする。
誤削除・誤上書き・ランサムウェアに備え、sanoidで自動snapshotを取る。
対象・時刻・世代・確認・復元は[ZFSスナップショット運用](zfs-snapshots.md)を参照する。
同じpool上の世代保持であり、別媒体backupの代わりではない。

2026-11-04に`@to-gen3-1`・`@to-gen3-2`を削除し、初期記録は`@verified-20261031`だけを保持する。
これを含む手動snapshotは自動削除の対象にならない。

2026-11-04に、2026-10-31のarchive snapshot導入時のroot crontabのbackupを削除した。
