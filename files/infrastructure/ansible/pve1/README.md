# pve1 Ansible root

**NUT、UPS停止に使うVM startup、pve-guestsとNFSの順序、Apps VMの週次vzdump、`zfs-import@`の有効化、tank-gen3の四半期scrub、mergerfsのfstab行、mover、ZFSスナップショット、NFS export、障害通知のDiscord送信先、smartdの設定、AutheliaでログインするOpenID realmを管理する**。
ZFS poolとdatasetの作成とpoolのimportは手動で、個別の運用手順に従う。
Apps / Agent / gateway / ElastiFlow の root とは独立し、reconcile からは実行しない。
対象は `root@192.168.10.11`。sudo は使わず、追加パッケージは Debian の
`nut-server` / `nut-client` と `sanoid`（必須依存を含む）だけ。python3、curl、logger は既存のものを使う。

管理端末の SSH agent と、事前に別経路で fingerprint を照合した known_hosts を使う。
Makefile が known_hosts を read-only mount し、`host_key_checking = true` で照合する。
鍵の自動採取や `StrictHostKeyChecking=no` は使わない。

```sh
make ansible-lint-pve1 ansible-check-pve1  # 静的検査、接続も復号もしない
# 以下は運用者が明示して行う実機操作
AGE_IDENTITY_FILE=/secure/path/age-identity.txt \
  make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--check --diff'
AGE_IDENTITY_FILE=/secure/path/age-identity.txt make ansible-apply-pve1
```

check/apply は controller で pve1 bundle の `nut` と Apps bundle の
`gatus.discord_webhook_url` だけを抽出する。secret task は `no_log`、secret file は diff 無効。
初回 check で NUT 未導入なら、package の予定とUSB接続を検査し、nut group が必要な配置は省く。
導入後に check/diff を再実行する。upsmon.conf は password を含むため通常設定部分も diff 非表示。
`SHUTDOWNCMD` / `POWERDOWNFLAG` の反映には reload でなく restart を使う。

既定値は `roles/nut/defaults/main.yml`、controller の bundle path は `group_vars/pve.yml`。
roleのLB既定はUPS任せ。pve1のgroup_varsは2026-10-31のユーザー決定でignorelb・残量50%・runtime300秒。
`nut_ignorelb` と `nut_battery_charge_low` / `nut_battery_runtime_low`（null は省略）で調整する。
`nut_hostsync` は既定240秒。
`nut_shutdown_dry_run=true` は logger のみ、POWERDOWNFLAG は省略する。
`/etc/killpower` があれば適用を拒否するので、[runbook](../../../../docs/operations/ups-nut.md)に従い状態を確認する。

Debian 2.8.1-5 の配布 deb をローカル展開して unit、既定設定、最終フックを確認した。
`nut-driver-enumerator.service` が driver instance を登録し、`.path` が設定変更を監視する。
`nut-driver@cpj1200.service`、`nut-server.service`、`nut-monitor.service` と `nut.target` を有効化する。
`/usr/lib/systemd/system-shutdown/nutshutdown` は `upsmon -K` を使い、
既定の `POWERDOWNFLAG /etc/killpower` に従って最後に `upsdrvctl shutdown` を実行する。
RUN_AS_USER は Debian の既定の nut。ホストの通常停止だけでは killpower を要求しない。

[導入・試験・計画停止](../../../../docs/operations/ups-nut.md)と
[secret作成](../../secrets/README.md#pve1-nut用bundle)を参照する。2026-10-31に実機の導入・再適用changed=0・dry-run停電試験を確認（運用者報告）。同日20:00〜20:30の本番停止・killpowerも確認した。PR #172は同日20:49に反映し、11-01に商用電源ありFSDでondelay=-1・NFS順序・手動復旧を確認した。


`guest_startup` roleはgroup_varsの `guest_startup_vms` に従い6台の `qm config` を読み、
startupのプロパティ順を正規化して異なる場合だけ `qm set --startup` を実行する。
裸のorder値と `order=`、省略したupと `up=0` は同等。正のupは除去して追加の起動待ちをなくす。
checkでは読み取りと変更予定の表示だけを行い、存在しないVMは明示的に失敗させる。
全体configには機密項目があり得るためログへ出さない。startup単独の更新でVMの再起動は行わない。
Terraformの6 rootはstartupを `ignore_changes` に入れる。tokenに `/` の `Sys.Modify` がなく、
2026-10-31のVM102への適用が403で失敗したため、権限を増やさずroot接続のAnsibleへ管理を移した。
段階4では設定した順でVMの停止・起動を確認した。VMをTerraformで新規作成・再作成した後も、pve1 Ansibleを再適用する。
`PVE1_ANSIBLE_ARGS='--tags guest_startup --check'`（確認）/ `'--tags guest_startup'`（反映）で
startupだけを扱える。この場合NUT roleの復号・サービス操作は行わない。


`guest_nfs_order` roleはpve-guestsのdrop-inへ `After=nfs-server.service` を配置し、
VM→NFSの停止順（起動時は逆順）を管理する。handlerはdaemon-reloadだけで、
RefuseManualStart/Stopのpve-guestsをrestartしない。初回checkはディレクトリ未作成でも予定を表示する。
実機反映後はAfterへのnfs-server追加を確認する。`--tags guest_nfs_order` でこの設定だけを扱える。

`vm_backup` roleは`group_vars/pve.yml`に従って`vm-backups` storageと
`homelab-apps-vm-weekly` jobを管理する。datasetのmountを読み取りで検査し、
storageは`is_mountpoint`でmountがないときにofflineになる。jobはVM 101のみ、
日曜01:00 JST、snapshot・zstd、直近3世代。check modeでは差がある設定の変更前後を表示する。
`--tags vm_backup`でdataset作成後にstorageとjobの設定だけを扱える。datasetの手動作成と
初回backup・復元の確認は[pve1運用手順](../../../../docs/operations/proxmox-host-recovery.md#apps-vmの週次vzdump)に従う。

`zfs_import` roleは[group_vars/pve.yml](group_vars/pve.yml)の`zfs_import_pools`の各poolについて`zfs-import@`を有効にする。
宣言したpoolがimportされていなければ何も変更せずに止まる。poolのimportとunitの起動はしない。
宣言にないpoolや`zfs-import@`のunitは警告するだけで、無効にしない。`--tags zfs_import`に絞るとNUTの復号は走らない。
手順は[データpoolのimportとmergerfs](../../../../docs/operations/proxmox-host-recovery.md#データpoolのimportとmergerfs)に従う。

`zfs_scrub` roleはtank-gen3の四半期scrubのserviceとtimerを置き、timerが有効で稼働中であることを確かめた後に
`org.debian:periodic-scrub=disable`を設定する。scrubは開始しない。他のpoolはDebianの月次scrubのまま。
`--tags zfs_scrub`に絞るとNUTの復号は走らない。
手順は[tank-gen3運用](../../../../docs/operations/tank-gen3.md#起動とscrub)に従う。

`mergerfs_mount` roleは[group_vars/pve.yml](group_vars/pve.yml)を正本として`/etc/fstab`の`/mnt/shared`行を管理する。
`--tags mergerfs --check --diff`でbranchとunionのmount、fstab行、稼働中のmergerfs引数を照合する。
fstab行を変更したときだけバックアップとdaemon-reloadを行う。稼働中の設定に差分があれば、
[Tiered Storageの保守手順](../../../../docs/operations/tiered-storage.md#etcfstabmergerfsマウント)で再マウントする。
`--tags mergerfs`に絞るとNUTの復号は走らない。

`storage_jobs` roleは`files/infrastructure/storage/`からmoverのscriptとlogrotate設定を配置し、廃止したarchive-snapshotのファイルを削除する。
配置ファイルの旧版はrepoの履歴から参照できるため、ファイルのbackupは作成しない。
[group_vars/pve.yml](group_vars/pve.yml)のスケジュールから`/etc/cron.d/homelab-storage`を生成し、
配置後にrootのcrontabから完全一致する旧行だけを削除する。check modeでは差分・削除予定の旧行を表示し、
logrotateは配置済みの設定を`--debug`で検証する。`--tags storage_jobs`に絞るとNUTの復号は走らない。
操作手順は[Tiered Storage](../../../../docs/operations/tiered-storage.md#storage-jobsのansible反映手順)を参照する。

`zfs_snapshots` roleは[group_vars/pve.yml](group_vars/pve.yml)の対象と世代からsanoidを設定し、
毎日08:00の確認とDiscord通知を置く（2026-12-26に反映済み）。対象のmountと、`nut` roleが置く`/etc/nut/discord-webhook`の存在を
先に検査する（中身は読まない）。以前の形式の名前が残っていると、導入前に止まる。check modeでは警告だけを出す。
止まっても以前のジョブが残るよう、`storage_jobs`より前に置く。
sanoidは設定ファイルが無い間は動かないため、timezoneのdrop-inを読み込ませてから設定ファイルを置く。
未導入のcheckでは、置く予定の設定を表示する。`--tags zfs_snapshots`に絞るとNUTの復号は走らない。
運用と切り替えの記録は[ZFSスナップショット運用](../../../../docs/operations/zfs-snapshots.md)に従う。

`nfs_exports` roleは[group_vars/pve.yml](group_vars/pve.yml)を正本として`/etc/exports`を管理する。
既存の`findmnt`と`exportfs`を使う。check modeでも各pathのmount sourceとfstypeを照合し、
ファイル差分と有効なexport（path・client・option）の差分を表示する。反映時は変更前のファイルを保存し、
ファイル変更または有効なexportの差分があればreloadして再照合する。
`--tags nfs_exports`に絞るとNUTの復号は走らない。変更・復旧は[NFS exportの反映手順](../../../../docs/operations/nfs-export.md#ansible反映手順)に従う。

`pve_notifications` roleはPVEの通知にDiscordのwebhook target `discord`を置き、`default-matcher`の宛先を
メールから差し替える。severityが`info`の通知は送らない。webhook URLは`nut` roleが置く`/etc/nut/discord-webhook`を
pve1上のhelperが読むため、Ansibleには渡らず出力にも出ない。`nut`より後に置く。
`--tags pve_notifications`に絞るとSOPSの復号は走らない。
経路と試験は[pve1運用手順](../../../../docs/operations/proxmox-host-recovery.md#障害通知)に従う。

`smartd` roleは[group_vars/pve.yml](group_vars/pve.yml)から`/etc/smartd.conf`を生成する。記載diskの`/dev/disk/by-id`が
無ければ変更せずに止まる。smartdには構文だけを検査する方法がないため事前の検証はせず、旧版を控えて
再起動後にactiveであることを確かめる。`--tags smartd`に絞るとNUTの復号は走らない。
監視の内容は[tank-gen3運用](../../../../docs/operations/tank-gen3.md#ドライブ監視)を参照する。

`openid_realm` roleは[group_vars/pve.yml](group_vars/pve.yml)に従い、`/etc/hosts`のAutheliaの行、realm `authelia`、
Autheliaのadminに対応するuserと`/`のACLを管理する。client keyはApps bundleから抽出し、stdinのPerlでPVEのAPIへ渡す
（`pveum`は引数でしか受け取らないため）。差分だけを更新し、`type`と`username-claim`が違えば変更せずに止まる。
Autheliaが動いている必要がある。他のroleを巻き込まないよう`site.yml`の最後に別のplayとして置き、
`--tags openid_realm`に絞るとNUTの復号は走らない。
手順は[pve1運用手順](../../../../docs/operations/proxmox-host-recovery.md#autheliaでのweb-uiログイン)に従う。

NUTのoffdelay/ondelayは `nut_offdelay`（既定60）/ `nut_ondelay`（既定-1）。
長い停電後はUPS出力を手動復旧し、pve1もBIOSの自動起動無効を維持して電源ボタンで起動する。
CPJ1200は商用電源ありでも約2分半、UPSボタンまで出力停止を維持した（2026-11-01）。
入力なしでも戻らないと見るのは、この結果に基づく推測であり直接は試していない。
ups.conf変更は既存handlerでdriverまでrestartする。
-kは稼働中driverの値を使い得るため、反映後はupscのups.delay.start=-1も確認する。
判断と復旧手順は[ADR-0012](../../../../docs/adr/0012-ups-stayoff-nfs-order.md)とrunbookを参照する。
