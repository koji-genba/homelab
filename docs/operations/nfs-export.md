# NFS export契約

- 状態: #190改名後の2026-12-19の実機に基づく契約。pool運用は[tank-gen3運用](tank-gen3.md)を参照
- `shared`は2026-10-29に`async`へ変更済み。`shared-hdd`は`sync`を維持。
- `scratch`は2026-11-05反映・確認済み（`async`・all_squash）。確認結果と残る確認事項は[scratch運用](scratch-storage.md)を参照。
- `hermes` と ai client の `/32` 化は2026-11-05 10:21 JSTに反映・確認済み。手順は [Hermes 共有運用](hermes-share.md)。
- サーバー: Proxmox/NFS host `192.168.10.11`
- データ復旧: このリポジトリの対象外
- 関連設計: [目標ストレージ契約](../architecture/target-state.md#storage-contract)
- 実測記録: [実機インベントリ（2026-08-30）](../archive/live-inventory-2026-08-30.md)

pve1の`/etc/exports`の正本は、[pve1 Ansible rootのgroup_vars/pve.yml](../../files/infrastructure/ansible/pve1/group_vars/pve.yml)の
`nfs_exports`である。#190改名後の2026-12-19の実機から8 exportを採用した。追加・変更・撤去・復旧は
[Ansible反映手順](#ansible反映手順)に従う。以下の表と記録はclient側の契約と変更の経緯を示す。

## 実測された親export

2026-08-30の確認では、次の4つの親pathが`192.168.10.0/24`に公開されていた。
2026-09-23にApps VMの`/32`へ狭め、`exportfs -v`で確認した。
2026-10-12にpve1の`exportfs -v`で、既存4 exportの`192.168.10.101/32`、`ai`の`192.168.10.0/24`、
`/mnt/shared`の`fsid=100`と`/mnt/tank-gen2/data/shared`の`fsid=101`が契約どおりであることを再確認した。
以下の表はその後の変更を反映しており、`/mnt/shared`の`async`は2026-10-29の変更後の値である。

以下の表の`apps`は、2026-12-19に決定した[#190切り替え](#issue-190)後の契約である。

| サーバーpath | client範囲 | 主要option（契約） | 固有option |
| --- | --- | --- | --- |
| `/mnt/tank-gen2/data/apps` | `192.168.10.101/32` | `sync,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` | なし |
| `/mnt/tank-gen3/data/archive` | `192.168.10.101/32` | `sync,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` | なし |
| `/mnt/tank-gen2/data/shared` | `192.168.10.101/32` | `sync,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` | `fsid=101` |
| `/mnt/shared` | `192.168.10.101/32` | `async,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` | `fsid=100`（2026-10-29にasync化） |
| `/mnt/tank-gen1/data/scratch` | `192.168.10.101/32`・`192.168.10.51/32`・`192.168.10.52/32` | `rw,async,no_subtree_check,all_squash,anonuid=10002,anongid=10004` | `fsid`なし（2026-11-05反映・確認済み） |
| `/mnt/tank-gen1/data/hermes` | `192.168.10.101/32`・`192.168.10.105/32` | `rw,async,no_subtree_check,all_squash,anonuid=10002,anongid=10004`（既定`secure`維持） | `fsid`なし、2026-11-05反映・確認済み |
| `/mnt/tank-gen3/data/ai` | `192.168.10.101/32`・`192.168.10.51/32`・`192.168.10.52/32` | `rw,sync,no_subtree_check,no_root_squash` | `/24`から2026-11-05に絞り込み・確認済み |
| `/mnt/tank-gen2/data/agent-backups` | `192.168.10.104/32` | `sync,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` | `fsid`なし（2026-10-18作成） |

`ai`と`archive`には明示的な`fsid`を追加しない。marker名・値は移行前と同じで、
`archive` markerは`0:0` / `0644`を保持する。archive exportとApps mountのrw契約は維持し、
datasetも`readonly=off`（書き込み可）とし、毎日04:30の自動snapshotで世代を保持する。

## Apps VMの利用path

親exportの下にある利用pathは7つで、2026-08-30時点では全て存在した。個別pathをexportする契約では
なく、mount後にmarkerで正しいdatasetを確認する。

| 利用path | Apps VMでの用途 | アクセス |
| --- | --- | --- |
| `/mnt/shared` | Samba `shared` | read/write |
| `/mnt/tank-gen2/data/shared` | Samba `shared-hdd` | read/write |
| `/mnt/tank-gen3/data/archive` | Samba `archive` | read/write（自動snapshotで世代保持） |
| `/mnt/shared/koji-genba/stashPadLib` | stashPad media | container bind mountはread-only |
| `/mnt/tank-gen2/data/apps/sillytavern` | SillyTavern data | read/write |
| `/mnt/tank-gen2/data/apps/stashpad-prod` | stashPad prod metadata | read/write |
| `/mnt/tank-gen2/data/apps/stashpad-staging` | stashPad staging metadata | read/write |

stashPad mediaは`/mnt/shared`の子であり、同じclientに親exportのwrite権限がある。したがって、子pathを
別のread-only exportにするだけではserver側のsecurity boundaryにならない。実際の書込み防止はComposeの
read-only bind mountで行う。

Open WebUIのdirectoryとmarkerは2026-10-10に旧親export配下で作成した。#190では親exportの改名に
合わせてmount sourceを切り替える。

| 利用path | Apps VMでの用途 | アクセス |
| --- | --- | --- |
| `/mnt/tank-gen2/data/apps/open-webui` | Open WebUI data | read/write |

手順は[Open WebUI運用](open-webui.md)にある。

| 追加利用path | Apps VMでの用途 | アクセス |
| --- | --- | --- |
| `/mnt/tank-gen1/data/scratch` | Samba `scratch`だけ（2026-11-05反映・確認済み） | read/write、消失許容 |
| `/mnt/tank-gen1/data/hermes` | Samba `hermes`だけ（2026-11-05反映・確認済み） | read/write、消失許容 |

## AI dataset export（ADR-0006）

DGX Spark 2台とApps VMが共有する、モデルと学習データ（tar.gz）の置き場である。既存4 exportとは
別のdatasetにして、mergerfsのSSDキャッシュ、`mover.sh`、`tank-gen2/data/shared`のsnapshotの
いずれも働かせない。

| 項目 | 値 |
| --- | --- |
| dataset | `tank-gen3/data/ai` |
| 明示するproperty | `recordsize=1M`のみ（`atime=off`と`compression=lz4`はpool継承） |
| server側path | `/mnt/tank-gen3/data/ai` |
| client範囲 | `192.168.10.101/32`・`192.168.10.51/32`・`192.168.10.52/32`（2026-11-05絞り込み・確認済み） |
| option | `rw,sync,no_subtree_check,no_root_squash`（固有optionなし。`fsid`は指定しない） |
| owner / mode | 既存の数値UID/GIDとmodeをsend/recvで保持。markerは`10002:10002` / `0644` |
| marker | `/mnt/tank-gen3/data/ai/.homelab-export`、内容は`ai` |
| snapshot | 取らない（再取得可能なデータとして扱う） |

clientは次の3つで、いずれも同じ条件でmountする。read-only mountもclientごとのexport分割も行わない。

| client | mount先 | 用途 |
| --- | --- | --- |
| Apps VM `192.168.10.101` | `/srv/homelab/nfs/ai` | Samba `[ai]` shareの再export |
| DGX Spark 4TB機 `192.168.10.51` | `/mnt/ai` | 主client |
| DGX Spark 1TB機 `192.168.10.52` | `/mnt/ai` | 同上 |

DGX側の手順は[DGX Sparkストレージ運用](dgx-storage.md)にある。

Hermes 共有追加時は Runner の TCP 2049 を開ける前に、ai の既存 `/24` entry を上記 3 つの `/32` に置換する。
option と dataset・mountpoint は変えない。2026-11-05 10:21 JSTにこの手順で反映した。
事前に`/proc/fs/nfsd/clients`の相手が`.101`・`.104`・`.51`・`.52`だけと確認し、
aiは3 clientへ絞った。`exportfs -v`と、Apps・両DGXの既存aiがnfs4のまま読めることを確認した。
過去の`/24`実測と今回の確認記録は区別する。

## scratch export（2026-11-05反映済み）

00:18にdataset・exportを作成し、`exportfs -v`で3 clientの`/32`と契約のoption、
既存6 exportが不変であることと全poolのhealthyを確認した。Appsのmount・guard・Samba、
両DGXのmount・書き込み、WindowsのSMB作成・読み取り・削除も同日確認済み。

消えてもよい作業用。datasetは`tank-gen1/data/scratch`、quotaは`3T`。
Appsは`/srv/homelab/nfs/scratch`からSambaだけへ渡し、両DGXは`/mnt/scratch`へmountする。
入口は`root:10004 1775`、全NFSアクセスは`10002:10004`へsquashする。
markerとREADMEは`root:root 0644`で、stickyにより利用者からの削除を防ぐ。
スナップショット・バックアップ・自動削除は無い。既存aiのUID通過・sync契約とは異なる。
property、作成・確認・切り離し・撤去は[scratch運用](scratch-storage.md)を参照する。

## Hermes 受け渡し export（2026-11-05反映済み）

10:21 JSTにdataset・権限・marker・README・exportを作成し、`exportfs -ra`を実行した。
`exportfs -v`でApps・Runnerの2 clientと契約のoption、他exportが不変であること、全poolのhealthyを確認した。
共有利用の結果と残る確認事項は[共有運用](hermes-share.md)を参照する。

専用 dataset `tank-gen1/data/hermes`、quota 2T、入口 `root:10004 1775`、
`inbox/`・`outbox/` は `10002:10004 2775`。Apps と Runner だけへ公開し、DGX へは公開しない。
全 NFS アクセスを `10002:10004` へ squash する。`secure` を維持し、高位送信元ポートからの直接 NFS を許可しない。
非特権ユーザーは root が mount した kernel NFS を使う。snapshot・backup 無し、内容は外へ出得る。
Runner は `/srv/agent-work/share` で automount、Apps は `/srv/homelab/nfs/hermes` から Samba のみへ渡す。
marker・日英 README の作成と反映順序は [共有運用](hermes-share.md) を参照する。

## Agentバックアップ用export（2026-10-18作成）

Agent VM専用の暗号化バックアップ置き場。pve1側の作成と`exportfs -ra`後の`exportfs -v`確認まで実施済み。

| 項目 | 値 |
| --- | --- |
| dataset | `tank-gen2/data/agent-backups` |
| property | `quota=300G`、`recordsize=1M`、`compression=lz4`（継承） |
| server側path / mountpoint | `/mnt/tank-gen1/data/hermes` | `192.168.10.101/32`・`192.168.10.105/32` | `rw,async,no_subtree_check,all_squash,anonuid=10002,anongid=10004`（既定`secure`維持） | `fsid`なし、2026-11-05反映・確認済み |
| `/mnt/tank-gen3/data/ai` | `192.168.10.101/32`・`192.168.10.51/32`・`192.168.10.52/32` | `rw,sync,no_subtree_check,no_root_squash` | `/24`から2026-11-05に絞り込み・確認済み |
| `/mnt/tank-gen2/data/agent-backups` |
| client範囲 | `192.168.10.104/32` |
| `/etc/exports`のoption | `rw,sync,no_subtree_check,sec=sys,secure,no_root_squash,no_all_squash`（`fsid`なし） |
| 有効option | `sync,wdelay,hide,no_subtree_check,sec=sys,rw,secure,no_root_squash,no_all_squash` |
| owner / mode | `root:root` / `0700` |
| marker | `/mnt/tank-gen2/data/agent-backups/.homelab-export-agent-backups`、内容は`agent-backups` |
| snapshot | なし。バックアップ自体が世代管理・暗号化されるため取らない |
| client mount | Agent VM `/mnt/agent-backups`（2026-10-18のAnsible適用でnfs4 mount・backup成功を確認） |

2026-10-18の再適用で、Ansibleのmount-point作成taskがmount済みのexport rootを`0750`へ変更した
（`no_root_squash`）。WS26ではmount済みなら作成taskをskipし、server側のowner/modeに触れないよう修正した。
同日、運用者がAgent VMのrootから`chmod 0700 /mnt/agent-backups`を実行し、
`no_root_squash`経由でexport rootを`root:root 0700`へ復旧済み。6回目のAnsible適用では
agent-vm / runner-vmともchanged=0、export root 0700を維持し、健康確認all checks passed。

設定は既存exportと同じ`/etc/exports`に追加した。変更後のSHA-256（2026-10-18）は
`5639f51953049d980b62faa7745546f9a6364e8eaeb8ffebe306327369f118fe`。
詳細は[Agentバックアップのpve1準備](hermes-agent-backup.md#7-pve1-側の事前準備手動自動化しない)を参照。

## フェーズごとのclient範囲

| フェーズ | client指定 |
| --- | --- |
| Kubernetes稼働中 | 既存node clauseを維持し、Apps `192.168.10.42/32`を追加 |
| Kubernetes停止後 | Apps `192.168.10.42/32`だけ |
| VLAN移行後 | Apps `192.168.10.101/32`だけ |

最終行の状態を2026-09-23に適用した。変更前の`/etc/exports`はpve1の
`/etc/exports.pre-phase5-20260923`に保管した。変更後のSHA-256は
`062c8bf15dfd10bbd75ebd336d1aa6a9eddb96c99a222ee4644b277e581f3d04`。

この収束計画の対象は既存4 exportである。`ai` exportはDGX Spark 2台もclientであるため、
`192.168.10.0/24`のままとする。Server VLAN内を同一trust boundaryとして扱う
[ADR-0003](../adr/0003-four-network-zones.md)の前提に従い、host単位の`/32`へは狭めない。

基本optionは `rw,sync,no_subtree_check,no_root_squash` とする。ただし`shared`（`/mnt/shared`）は
2026-10-29から`rw,async,no_subtree_check,no_root_squash,fsid=100`とする。client mount optionへ`sync`は付けない。
新規scratchは別契約の`rw,async,no_subtree_check,all_squash,anonuid=10002,anongid=10004`とする。
`no_root_squash`は既存UID/GIDとの初期互換性のためで、移行後の所有者検証を終えたら
`root_squash`へ狭められるか再評価する。

`shared`の変更は、ファイルごとのNFS COMMITがmergerfsのfsyncを待つ時間を減らすためである。
pve1の異常停止時には、完了応答済みの直近数秒程度の書き込みを失う危険を受け入れる。
主用途は元ファイルがPCに残るコピーで、`shared-hdd`（`fsid=101`）とほかのexportは`sync`のままとする。
判断の根拠・計測・UPSの制約は[2026-10の調査記録](smb-performance-troubleshooting.md#2026-10-小さめのファイルを大量に書くと速度が出ない)を参照する。

フェーズ1ではexportが`rw`でもApps VM側を`ro`でmountし、旧Kubernetesを唯一のwriterにする。
cutover確認後だけApps VM側mountを`rw`へ変更する。

## Apps VMの`nconnect`

`nconnect`はmountごとではなく、server address、protocol、NFS versionが同じNFS client単位で共有される。
このため、repo宣言の`192.168.10.11`への11 mount（既存9つ＋scratch＋hermes。hermesも2026-11-05反映・確認済み）は全て`nconnect=8`を指定する。
scratchは2026-11-05に追加し、Apps・両DGXで`rw,vers=4.1,nconnect=8`を確認済み。DGXもaiとscratchの両方を`nconnect=8`に揃える。

既存mountへのremountでは接続数を変更できない。設定反映には`192.168.10.11`へのmountを全てunmount
してからmountし直す必要があり、Apps VMではrebootで実施する。reboot後は次のcommandで確認する。

```sh
awk '/^device 192.168.10.11/{d=$2} /xprt:/{c[d]++} END{for(k in c) print c[k], k}' /proc/self/mountstats
```

各mountについて`8 <device>`が出力されることを期待する。

## マーカー契約

誤ったexportや未mountの空directoryへcontainerが書き込むことを防ぐため、各利用pathには
固有markerをserver側で作る。markerはdata copyで偶然複製されないよう、pathごとに一意な識別子を
内容として持たせる。Apps VMのmount guardはmount source、mount type、marker名、marker内容を検証する。

`/mnt/shared`は`/mnt/cache-sata:/mnt/tank-gen2/data/shared`のmergerfsであり、直接HDD exportと
`tank-gen2/data/shared`を共有する。同じ`.homelab-export`へ異なる値を置けないため、この2 mountだけ
固有のmarker名を使う。両markerはmover対象のcacheではなくsnapshot対象のHDD側へ直接作成する。

既存の必要なmarkerは次の7つである。2026-08-30の時点では全て未作成である。

| server側の実体path | marker内容 |
| --- | --- |
| `/mnt/tank-gen2/data/shared/.homelab-export-shared` | `shared` |
| `/mnt/tank-gen2/data/shared/.homelab-export-shared-hdd` | `shared-hdd` |
| `/mnt/tank-gen3/data/archive/.homelab-export` | `archive` |
| `/mnt/tank-gen2/data/shared/koji-genba/stashPadLib/.homelab-export` | `stashpad-media` |
| `/mnt/tank-gen2/data/apps/sillytavern/.homelab-export` | `sillytavern-data` |
| `/mnt/tank-gen2/data/apps/stashpad-prod/.homelab-export` | `stashpad-prod-data` |
| `/mnt/tank-gen2/data/apps/stashpad-staging/.homelab-export` | `stashpad-staging-data` |

ADR-0006の`ai` exportを追加した時点で、次の1件が加わって8つになる。

| server側の実体path | marker内容 |
| --- | --- |
| `/mnt/tank-gen3/data/ai/.homelab-export` | `ai` |

Open WebUIのdata pathを追加した時点で、次の1件がさらに加わる（2026-10-10に作成）。

| server側の実体path | marker内容 |
| --- | --- |
| `/mnt/tank-gen2/data/apps/open-webui/.homelab-export` | `open-webui-data` |

scratchの追加時に次の1件も作成し、Apps・両DGXで値を確認した（2026-11-05）。

| server側の実体path | marker内容 |
| --- | --- |
| `/mnt/tank-gen1/data/scratch/.homelab-export` | `scratch`（`root:root 0644`、改行付き） |

hermes の追加時に `/mnt/tank-gen1/data/hermes/.homelab-export` を値 `hermes`（改行付き）、
`root:root 0644` で作成し、Runner と Apps の双方で照合した（2026-11-05）。

scratchのmarkerはsnapshot/backupに含めず、喪失時はREADME・dataset・exportとともに作り直す。

markerはApps VMの未mount directoryには絶対に作らない。NFS server local consoleで対象datasetとpathを
確認して作成し、scratch・hermes以外は各datasetのsnapshot/backup方針に従う。`archive`は毎日04:30の自動snapshot対象である。
`apps`には自動snapshotがない。旧datasetのPhase 5直前snapshotは2026-11-04に了承を得て削除した。
#190では改名直前に手動snapshotを取得する。現行の取得方針は[issue #185](https://github.com/koji-genba/homelab/issues/185)で扱う。

## Ansible反映手順

1. `group_vars/pve.yml`の`nfs_exports`を編集し、PRでpath・mount source・fstype・client・optionをレビューする。
   初回の管理移行や復旧では、レビュー済みの宣言を使う。
2. 全export先をmountしてから、管理端末で運用者がcheck/diffを実行する。

   ```sh
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags nfs_exports --check --diff'
   ```

   ファイル差分と、`exportfs -s`の`only_live`（現状のみ）・`only_desired`（宣言のみ）を照合する。
   初回の管理移行ではヘッダーと空白の差分が出る。有効なexportが採取時と同じなら両リストは空になる。
   mountや差分が想定と異なるときは原因を確認してから進む。
3. 承認後に同じ宣言を反映し、check/diffを再実行して`changed=0`を確認する。

   ```sh
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags nfs_exports'
   make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags nfs_exports --check --diff'
   ```

4. 該当clientでNFSv4のmount、ro/rw、markerと利用サービスの応答を確認する。
   client範囲の変更時は意図しないclientからmountできないことも確認する。

実施時は日付、操作者、変更前後の`exportfs -v`、設定fileのhash、対応するGit commitを移行記録へ残す。

<a id="issue-190"></a>

## Apps datasetの改名（#190）

以下は#190当時の作業手順の記録。以後のexport変更は[Ansible反映手順](#ansible反映手順)に従う。

2026-12-19に、旧 `tank-gen2/data/k8s-volumes` を `tank-gen2/data/apps` へ改名すると決定した。
親のmountpoint設定を継承し、3つのPVC由来directoryは同じdataset内の `mv` でサービス名に揃える。
Open WebUIのdirectory名、Apps VMのmount先、markerと `compose.env` はそのまま使う。
[issue #190](https://github.com/koji-genba/homelab/issues/190)

本番作業は運用者の承認を得て行う。各blockは指定ホストで上から順に実行する。
エラーや期待値との不一致があれば次へ進まず、到達した段階の切り戻しに従う。
手動停止の対象は4 projectのみ。Ansible適用時は全projectのforce-recreateを見込み、
最後にApps VMを1回再起動するため、適用と再起動の両方でDNS・SMBの中断を見込む。
[Appsライフサイクル #35](application-lifecycle.md#ansibleで生成する設定)

### 1. 事前確認とmerge

**pve1（`192.168.10.11`、root）**。VM 101の2026-12-19取得分（または後続の正常な世代）を
`vm-backups` の一覧で確認する。これはVM側の復元に使う。NFSデータは手順3のsnapshotで保護する。
[週次vzdump #301](proxmox-host-recovery.md#apps-vmの週次vzdump)

```bash
(
  set -euo pipefail
  pvesm list vm-backups --content backup --vmid 101
  exportfs -v
  grep -E '^/mnt/tank-gen2/data/k8s-volumes[[:blank:]]+' /etc/exports
  if test -d /etc/exports.d; then ls -A /etc/exports.d; fi
  zfs get mountpoint,mounted,sharenfs tank-gen2/data/k8s-volumes
  zfs list -r -t filesystem tank-gen2/data/k8s-volumes
  zfs list -H -t snapshot -o name | awk '/^tank-gen2\/data\/k8s-volumes@/'
  ls -ld /mnt/tank-gen2/data/k8s-volumes/*
  test ! -e /mnt/tank-gen2/data/apps
  test ! -L /mnt/tank-gen2/data/apps
)
```

旧親exportは `192.168.10.101/32(rw,sync,no_subtree_check,no_root_squash)` の1行のみ（固有fsidなし）。
`/etc/exports.d` は無い（2026-12-19の実施時点）か空、旧datasetのmountpointは継承値でmountedはyes、sharenfsはoff。
子datasetは無く、snapshotは事前確認時点で0件。新dataset名とmountpointが空いていることを確認する。

**Apps VM（`192.168.10.101`）**。4 mountはすべて `192.168.10.11:/mnt/tank-gen2/data/k8s-volumes/` 配下の
旧directoryに対するnfs4/rw。各markerの期待値は `<project>-data`。
既にpauseがある場合は、その理由を解消してから作業をやり直す。
VM checkoutがcleanで、既存projectが正常稼働していることも確認する。

```bash
(
  set -euo pipefail
  sudo test ! -e /var/lib/homelab/reconcile.paused
  checkout_status=$(sudo git -C /opt/homelab status --porcelain --untracked-files=all)
  test -z "$checkout_status"
  sudo /usr/local/sbin/homelab-mount-guard
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    path="/srv/homelab/nfs/$project"
    findmnt -rn -M "$path" -o TARGET,SOURCE,FSTYPE,OPTIONS
    marker=$(sudo cat "$path/.homelab-export")
    printf '%s %s\n' "$project" "$marker"
    test "$marker" = "$project-data"
  done
)
```

**管理端末（適用に使うrepo checkout）**。まだmergeしていない状態で、直前のmainのSHAを
移行記録に控える。pause中はApps VMのcheckoutを直接更新せず、再開時にreconcileに差分を処理させる。

```bash
(
  set -euo pipefail
  checkout_status=$(git status --porcelain --untracked-files=all)
  test -z "$checkout_status"
  git switch main
  git pull --ff-only origin main
  test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"
  git rev-parse HEAD
)
```

事前確認が揃ったら、コードと運用文書を含む#190のPRをmergeし、続けて手順2へ進む。
手順4まではAppsへのAnsible適用を控える。[本人によるPRのmerge](application-lifecycle.md#本人による-pr-のマージ)

```bash
gh pr merge feat/190-rename-k8s-volumes --merge --admin --delete-branch
```

### 2. 4 projectの停止とunmount

**Apps VM**。pause fileを作った上でtimerを止める。既に開始したreconcileは完了まで待つ。
手順4のAnsibleでtimerが起動してもpause fileが残っている間はreconcileをスキップする。

```bash
(
  set -euo pipefail
  sudo test ! -e /var/lib/homelab/reconcile.paused
  sudo touch /var/lib/homelab/reconcile.paused
  sudo systemctl stop homelab-app-reconcile.timer
  while :; do
    state=$(systemctl show -p ActiveState --value homelab-app-reconcile.service)
    case "$state" in
      inactive) break ;;
      activating|active|deactivating) sleep 2 ;;
      *) sudo journalctl -u homelab-app-reconcile.service -n 30 --no-pager; exit 1 ;;
    esac
  done
)
```

次のblockは、切り戻し時に一部だけmount済み・起動済みの状態でも使える。
`down` には `--volumes` を付けない。unmountは通常の `umount` で行い、busyなら原因を取り除いてから進む。
`homelab-apps.service` 全体の停止は不要。手順5の再起動まではApps VMを再起動しない。

```bash
(
  set -euo pipefail
  sudo test -f /var/lib/homelab/reconcile.paused
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    sudo docker compose --project-name "homelab-$project" --env-file /etc/homelab/compose.env \
      --file "/opt/homelab/files/services/compose/$project/compose.yaml" down --remove-orphans
    containers=$(sudo docker ps -aq --filter "label=com.docker.compose.project=homelab-$project")
    test -z "$containers"
  done
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    path="/srv/homelab/nfs/$project"
    if findmnt -rn -M "$path"; then
      sudo umount "$path"
    fi
  done
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    if findmnt -rn -M "/srv/homelab/nfs/$project"; then
      exit 1
    fi
  done
)
```

### 3. snapshot・export・dataset改名

**pve1（root）**。Apps VMで4 mountが外れた後に実行する。
`/root/homelab-190` にsnapshot名、変更前後の設定とexport一覧を保持する。
`exportfs -u` は旧親exportを指定して解除し、ZFSが旧mountpointを外せるようにする。
`sed` はpath・client・optionが一致する1行のpathだけを置換する。

```bash
(
  set -euo pipefail
  cd /root
  old=tank-gen2/data/k8s-volumes
  new=tank-gen2/data/apps
  old_path="/mnt/$old"
  new_path="/mnt/$new"
  rule='^/mnt/tank-gen2/data/k8s-volumes([[:blank:]]+192\.168\.10\.101/32\(rw,sync,no_subtree_check,no_root_squash\)[[:blank:]]*)$'
  state=/root/homelab-190
  test "$(grep -Ec "$rule" /etc/exports)" -eq 1
  test "$(grep -Ec '^/mnt/tank-gen2/data/k8s-volumes[[:blank:]]' /etc/exports)" -eq 1
  test ! -e "$new_path"
  test ! -L "$new_path"
  if zfs list -H "$new" >/dev/null 2>&1; then exit 1; fi

  mkdir -m 0700 "$state"
  snap="pre-rename-$(date +%Y%m%d)"
  printf '%s\n' "$snap" > "$state/snapshot"
  zfs snapshot "$old@$snap"
  cp -a /etc/exports "$state/exports.before"
  exportfs -v > "$state/exportfs.before"
  sed -E "s|${rule}|$new_path\\1|" "$state/exports.before" > "$state/exports.after"
  grep -E '^/mnt/tank-gen2/data/apps[[:blank:]]' "$state/exports.after"
  cmp /etc/exports "$state/exports.before"

  exportfs -u "192.168.10.101/32:$old_path"
  cp "$state/exports.after" /etc/exports
  # 2026-12-19は exportfs -u 直後の1回目が busy で失敗し、数秒後の再実行で通った。
  for attempt in 1 2 3 4 5; do
    if zfs rename "$old" "$new"; then break; fi
    test "$attempt" -lt 5
    sleep 5
  done
  test "$(zfs get -H -o value mountpoint "$new")" = "$new_path"
  findmnt -rn -M "$new_path" -S "$new"
  for project in sillytavern stashpad-prod stashpad-staging; do
    test ! -e "$new_path/$project"
    test ! -L "$new_path/$project"
  done
  mv -T "$new_path/sillytavern-sillytavern-data-pvc-85f01a24-9480-4341-a6ad-f44b17cbecaa" "$new_path/sillytavern"
  mv -T "$new_path/stashpad-prod-stashpad-data-pvc-c96b1813-be70-49ca-865f-989e77359a6b" "$new_path/stashpad-prod"
  mv -T "$new_path/stashpad-staging-stashpad-data-pvc-ecc8b17c-bd0a-47db-b169-248d5d98995b" "$new_path/stashpad-staging"

  exportfs -ra
  exportfs -v | tee "$state/exportfs.after"
  sha256sum "$state/exports.before" /etc/exports
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    test "$(cat "$new_path/$project/.homelab-export")" = "$project-data"
  done
  zfs list -t snapshot "$new@$snap"
)
```

変更前後の `exportfs -v` を比較し、親pathだけが `/mnt/tank-gen2/data/apps` に変わり、
client・option・他のexportが同じことを確認する。

### 4. Apps VMに適用して検証

**管理端末**。事前確認と同じmain checkoutで、#190を含む版を取得する。
SSH agentとage identityは[通常のApps適用](application-lifecycle.md#ansibleで生成する設定)と同じ設定を使う。
Ansibleは4つの新sourceをmountしてfstabを更新し、mount guardを再描画する。
`compose.env` の値は同じだが、#35の運用判断どおり、AdGuard設定の再描画による全projectの
force-recreateとDNS・SMBの短い中断を見込む。force-recreate自体はruntime変更時に走る。

```bash
(
  set -euo pipefail
  git switch main
  git pull --ff-only origin main
  test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)"
  git rev-parse HEAD
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    grep -Fx "    export: /mnt/tank-gen2/data/apps/$project" files/infrastructure/ansible/apps/group_vars/apps.yml
  done
  make ansible-apply
)
```

**Apps VM**。適用成功後、次のblockでfstabとlive mountを確認する。
個別のupは未起動のprojectも起動し、起動済みなら通常のCompose upとして実行される。

```bash
(
  set -euo pipefail
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    path="/srv/homelab/nfs/$project"
    expected="192.168.10.11:/mnt/tank-gen2/data/apps/$project nfs4"
    test "$(findmnt --fstab -rn -M "$path" -o SOURCE,FSTYPE)" = "$expected"
    test "$(findmnt -rn -M "$path" -o SOURCE,FSTYPE)" = "$expected"
    findmnt -rn -M "$path" -o TARGET,SOURCE,FSTYPE,OPTIONS
  done
  sudo /usr/local/sbin/homelab-mount-guard
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    sudo /usr/local/sbin/homelab-compose-up "$project"
  done
)
```

**利用端末**。通常の接続先で以下を確認する。

| 対象 | 確認 |
| --- | --- |
| [SillyTavern](https://sillytavern.kojigenba-srv.com) | 既存会話を開き、テスト用の会話または設定を保存・再読込 |
| [Open WebUI](https://openwebui.kojigenba-srv.com) | 既存session・chat履歴を開き、DGXのmodelで短いchatを保存・再読込 |
| [stashPad prod](https://prod.stashpad.kojigenba-srv.com)・[staging](https://staging.stashpad.kojigenba-srv.com) | 両方で既存libraryを開き、テスト用metadataが各環境で保存され、相手側に現れないことを確認 |
| [Gatus](https://status.kojigenba-srv.com) | SillyTavern・Open WebUI・stashPad production・stashPad stagingがsuccess。DNS/SMBとHealthchecks.ioのping復帰も確認 |

確認が揃ったら **Apps VM** でpauseを解除する。再開時に取り込んだproject更新があれば
reconcile完了後の稼働も確認する。

```bash
(
  set -euo pipefail
  sudo rm /var/lib/homelab/reconcile.paused
  sudo systemctl start homelab-app-reconcile.timer
  sudo systemctl start homelab-app-reconcile.service
)
```

### 5. Apps VMを1回再起動

**Apps VM**。再起動前のboot IDを控える。

```bash
(
  set -euo pipefail
  cat /proc/sys/kernel/random/boot_id
  sudo systemctl reboot
)
```

再接続後、手動でmountやCompose upを行う前に、boot IDが変わり、以下が成功することを確認する。
起動中なら `homelab-apps.service` の完了を待つ。boot失敗時はpve1のVM consoleから確認する。

```bash
(
  set -euo pipefail
  cat /proc/sys/kernel/random/boot_id
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    path="/srv/homelab/nfs/$project"
    expected="192.168.10.11:/mnt/tank-gen2/data/apps/$project nfs4"
    test "$(findmnt --fstab -rn -M "$path" -o SOURCE,FSTYPE)" = "$expected"
    test "$(findmnt -rn -M "$path" -o SOURCE,FSTYPE)" = "$expected"
    findmnt -rn -M "$path" -o TARGET,SOURCE,FSTYPE,OPTIONS
  done
  for unit in homelab-mount-guard.service homelab-apps.service homelab-app-reconcile.timer homelab-healthchecks-ping.timer; do
    systemctl is-active "$unit"
  done
  sudo /usr/local/sbin/homelab-mount-guard
  sudo journalctl -b -u homelab-mount-guard.service -u homelab-apps.service --no-pager
  sudo test ! -e /var/lib/homelab/reconcile.paused
)
```

手順4の利用端末での確認を繰り返す。変更前後のexport一覧、設定hash、適用SHA、boot ID、
アプリと監視の結果を移行記録に残す。#190の受入範囲はここまでとする。
[#142の再実証条件](apps-vm-recovery.md#通し再構築を実証し直す契機)

### 切り戻し

- **dataset改名前**。exportに手を付けていれば、下記のpve1 blockで `/etc/exports` を戻してreloadする。
  旧fstabと旧guardが残っているので、下記のApps VM blockで対象mountとprojectを復旧する。
- **dataset改名後、適用前**。4 mountが外れていることを確認し、下記のpve1 blockで子directoryとdatasetを戻す。
  その後、旧fstabからmountして起動する。適用を開始していた場合は次の段階として扱う。
- **適用開始後（途中失敗・再起動後を含む）**。pauseを解除済みなら手順2のpause blockを再実行して
  実行中のreconcileを待つ。pauseがこの作業から残っている場合はそれを維持する。
  手順2の停止・unmount blockを再実行する。4 mountが外れてからpve1を戻し、管理端末で旧mainを再適用する。

**pve1（root）**。手順3で `exports.before` を取得した場合に実行する。
別のexport変更が入った場合は `cmp` で止まり、その変更を保ったまま対象行を戻せるか確認する。
一部だけ `mv` が済んでいた場合も、名前を変更済みのdirectoryだけを逆方向へ移す。

```bash
(
  set -euo pipefail
  cd /root
  state=/root/homelab-190
  old=tank-gen2/data/k8s-volumes
  new=tank-gen2/data/apps
  new_path="/mnt/$new"
  if ! cmp -s /etc/exports "$state/exports.before"; then
    cmp /etc/exports "$state/exports.after"
  fi
  active_exports=$(exportfs -s)
  if printf '%s\n' "$active_exports" | awk -v path="$new_path" '$1 == path { found = 1 } END { exit !found }'; then
    exportfs -u "192.168.10.101/32:$new_path"
  fi
  if zfs list -H "$new" >/dev/null 2>&1; then
    findmnt -rn -M "$new_path" -S "$new"
    for pair in \
      sillytavern:sillytavern-sillytavern-data-pvc-85f01a24-9480-4341-a6ad-f44b17cbecaa \
      stashpad-prod:stashpad-prod-stashpad-data-pvc-c96b1813-be70-49ca-865f-989e77359a6b \
      stashpad-staging:stashpad-staging-stashpad-data-pvc-ecc8b17c-bd0a-47db-b169-248d5d98995b; do
      current="$new_path/${pair%%:*}"
      previous="$new_path/${pair#*:}"
      if test -d "$current"; then
        test ! -e "$previous"
        test ! -L "$previous"
        mv -T "$current" "$previous"
      else
        test -d "$previous"
      fi
    done
    zfs rename "$new" "$old"
  fi
  findmnt -rn -M "/mnt/$old" -S "$old"
  cp -a "$state/exports.before" /etc/exports
  exportfs -ra
  exportfs -v
)
```

**管理端末**。applyを開始していた場合は、切り戻したpve1に対して手順1で控えたSHAから再適用する。
途中で更新されたfstabと描画物を旧sourceに戻すため、途中失敗でも実施する。
branchの履歴は巻き戻さず、GitHubで#190をrevertするPRを用意してmergeし、mainの宣言も稼働状態に揃える。
適用前の切り戻しでも、#190がmerge済みなら同じrevertを行う。

```bash
(
  set -euo pipefail
  read -r -p 'Pre-merge main SHA: ' previous_main
  test "${#previous_main}" -eq 40
  checkout_status=$(git status --porcelain --untracked-files=all)
  test -z "$checkout_status"
  grep_count=$(git show "$previous_main:files/infrastructure/ansible/apps/group_vars/apps.yml" |
    grep -Fc 'export: /mnt/tank-gen2/data/k8s-volumes/')
  test "$grep_count" -eq 4
  git switch --detach "$previous_main"
  make ansible-apply
  git switch main
)
```

revertのmerge後は管理端末のmainを `git pull --ff-only origin main` で更新する。
**Apps VM** で旧fstabからmountし、guardを通して4 projectを起動する。

```bash
(
  set -euo pipefail
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    path="/srv/homelab/nfs/$project"
    source=$(findmnt --fstab -rn -M "$path" -o SOURCE)
    case "$source" in
      192.168.10.11:/mnt/tank-gen2/data/k8s-volumes/*) ;;
      *) exit 1 ;;
    esac
    if ! findmnt -rn -M "$path"; then
      sudo mount "$path"
    fi
    test "$(findmnt -rn -M "$path" -o SOURCE)" = "$source"
  done
  sudo /usr/local/sbin/homelab-mount-guard
  sudo systemctl start homelab-apps.service
  for project in open-webui sillytavern stashpad-staging stashpad-prod; do
    sudo /usr/local/sbin/homelab-compose-up "$project"
  done
)
```

手順4のアプリと監視が回復し、mainも旧export宣言に戻ったことを確認した上で、
手順4のpause解除・reconcile再開blockを実行する。切り戻しはrenameとmountの復元で行い、
移行中の書き込みは保持する。データ自体を復旧する場合は、snapshot内の必要なファイルを別途確認する。

### 移行前snapshotの保持と削除

移行日から最低14日間保持し、手順5までの確認が揃い、切り戻しが不要になってから、
運用者の承認を得て対象snapshotだけを削除する。切り戻した場合は旧datasetにsnapshotが残るので、
復旧記録を確認し、そのdatasetを対象に処理する。

**pve1（root、改名成功時）**。

```bash
(
  set -euo pipefail
  snap="tank-gen2/data/apps@$(cat /root/homelab-190/snapshot)"
  created=$(zfs get -Hp -o value creation "$snap")
  test "$(( $(date +%s) - created ))" -ge "$(( 14 * 86400 ))"
  zfs list -t snapshot "$snap"
  zfs destroy "$snap"
)
```
