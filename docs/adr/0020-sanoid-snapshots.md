# ADR-0020: ZFSスナップショットをsanoidに統一する

- 日付: 2026-12-26
- 状態: 採用。2026-12-26にpve1へ反映済み
- 関連: [#185](https://github.com/koji-genba/homelab/issues/185)、[運用手順](../operations/zfs-snapshots.md)
- 更新する決定: [ADR-0010](0010-tank-gen3-cold-pool.md)のarchiveの自動snapshotの取り方。書き込み可とする決定と世代数は維持する

## 背景

`shared`は`mover.sh`、`archive`は`archive-snapshot.sh`が取っており、名前、暦の規則、削除の方法がそれぞれ違う。
`apps`には自動のスナップショットが無い。

`mover.sh`は`zfs snapshot`が失敗しても成功と記録し、移動に1件でも失敗した日は取らない。
どちらのスクリプトも、取れなかったことを知らせない。pve1からの外部へのメールも届いていない。

## 決定

Debianの`sanoid`パッケージに取得と削除を任せる。

- 対象は`tank-gen2/data/shared`、`tank-gen3/data/archive`、`tank-gen2/data/apps`。子datasetは含めない。
- 世代は日14・週8・月12。時刻は日本時間の05:30とする。moverとは独立させ、moverの成否に関係なく取る。
- 以前のスナップショットはsanoidの名前に1回だけ改名して引き継ぐ。手動のものは触らない。
- `mover.sh`のスナップショット処理と`archive-snapshot.sh`は廃止する。
- 毎日08:00にスナップショットの新しさとimport済みの全poolの状態を調べ、異常があるときだけDiscordへ送る。
  送信は汎用の`homelab-discord-send`に分け、後でほかの通知からも使えるようにする。

sanoidは取得や削除に失敗しても終了コード0で終わる。そのため、unitの失敗ではなく実際の新しさで判定する。
poolは`zpool status -x`で見る。`sanoid --monitor-health`は`autosnap`があるpoolしか見ないためである。

## 検討した代案

| 案 | 採らなかった理由 |
| --- | --- |
| 自作のスクリプトを1本にまとめる | 依存は増えないが、誤削除の危険がある削除処理、取りこぼしの補完、監視を自分で保守し続ける |
| zfs-auto-snapshot | 上流の開発が止まっている。導入しただけで全datasetが対象になり、監視も無い |
| zrepl | Debianに無く、常駐する。複製が目的の道具で、この用途には大きい |

## 影響

- pve1にsanoidと依存パッケージ（mbuffer、pv、Perlのモジュール2つ）が増える。
- 名前が`autosnap_<日時>_<種別>`に変わる。
- 月曜と1日にも日次を取るため、`shared`は同じ日に複数の種別を持つ。
- moverが動いている間に取ることがあり、その日に移動中だったファイルは翌日の分に入る。
- 監視はpve1自身で動くため、pve1の停止には気づけない。対象のdatasetが無いpool（tank-gen1、cache-pool、vmpool）がimportされていないことも検知できない。

## 検証の境界

2026-12-26に、Debian 13の使い捨てVM（sanoid 2.2.0-2、ZFS 2.4.5、Debianのkernel）で次を確認した。

- 約1年半分の取得と削除で、世代数が決めたとおりに落ち着く（月次は12〜13個）。
- 改名した以前のスナップショットが世代として数えられ、手動のものは残る。
- 切り替えの通し。初回check、旧名が残るときの停止、改名、反映、再checkの`changed=0`。
- 停止中に過ぎた分を起動後に取り直す。
- poolのDEGRADEDとスナップショットの遅れの通知（偽の送信先）。

同日07:44 JSTにpve1（ZFS 2.4.2-pve1）へ反映し、改名による引き継ぎ、初回の取得と削除、正常時の確認が動いた。
定時の取得、実機での異常時の通知、再起動後の動き、ファイルの復元は、この時点では未確認である。
結果は[切り替えの記録](../operations/zfs-snapshots.md#切り替えの記録2026-12-26)に残す。
