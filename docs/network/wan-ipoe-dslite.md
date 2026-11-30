# WANのIPoE / DS-Lite移行手順

- 状態: 手順定義済み、IX2215へは未反映
- 作成: 2026-11-30
- 設計判断: [ADR-0019](../adr/0019-wan-ipoe-xpass-ds-lite.md)
- 参照: NEC「クロスパス（Xpass）『動的IPサービス』設定ガイド」設定例2（DHCPv6-PD）、
  en光のクロスパス設定案内（AFTRドメイン名`dgw.xpass.jp`）

IX2215のWAN（`GigaEthernet0.0`）を、上流DHCPによるIPv4接続から、en光クロス（10G、ONU直結、
DHCPv6-PD）のIPv6 IPoEとXpass DS-LiteによるIPv4接続へ切り替える。LAN側はIPv4のみのまま
変えない。

## 変更の要点

| 項目 | 変更前 | 変更後 |
| --- | --- | --- |
| WAN IPv4 | `ip address dhcp receive-default`、NAPT | IPv4アドレスなし、NAPTなし |
| WAN IPv6 | 無効 | `ipv6 enable`、DHCPv6-PD client、動的IPv6 filter |
| IPv4 default route | `GigaEthernet0.0` | `Tunnel0.0`（4-over-6、AFTR `dgw.xpass.jp`） |
| 委任prefix | — | `/64`をBVI10へ付与（トンネル送信元）。RA・DHCPv6 serverなし、IPv6入力は全拒否 |
| BVI20/30/40 | IPv4のみ | 変更なし |
| MSS調整 | `GigaEthernet0.0` | `Tunnel0.0` |
| NTP送信元 | `GigaEthernet0.0` | `BVI10` |
| DNS | 配布`1.1.1.1`/`8.8.8.8` | 配布は変更なし。IX自身はDHCPv6で得たDNSでAFTRを解決し、`proxy-dns`を有効化 |

## 作業継続性の前提

WANを切り替えると、管理端末のInternet接続、Tailscale経由の遠隔操作、AI sessionが切れる。
[IX2215変更時の作業継続性](target-zones.md#ix2215変更時の作業継続性)に従い、次を満たしてから始める。

- 現地でIX2215のconsoleへ接続できる。この文書をローカルに保存または印刷しておく。
- en光からIPv6 IPoEとクロスパスの開通案内を受け取っている。
- 旧上流機器と配線をすぐ戻せる状態にしておく。
- 確認が済むまで`write memory`しない。失敗時は`reload`で保存済み（変更前）の構成へ戻す。

## 0. 事前確認と採取

```
show running-config
show startup-config
```

両方をrepo直下`tmp/ix/`（Git管理外）へ保存し、差分がない（未保存の変更がない）ことを確認する。
差分がある場合は、その内容を先に解消してから進む。

## 1. 配線

`GigaEthernet0`（WAN1）のケーブルを旧上流機器から、クロスONUのLANポートへ付け替える。
ONU側は10GBASE-Tだが、IX2215は1Gbpsでリンクする。

## 2. 投入

consoleで`enable-config`して設定モードへ入り、以下を順に投入する。
各ブロックでエラーが出たら先へ進まず、`reload`で戻すか原因を確認する。

### 2-1. IPv6とDNSの共通設定

```
ipv6 ufs-cache max-entries 10000
ipv6 ufs-cache enable
ipv6 dhcp enable
!
proxy-dns ip enable
proxy-dns ip request both
no dns fqdn-database roundrobin
```

### 2-2. IPv6 access-list

WAN用はNECガイドの推奨filterである。`block-list`はBVI10の入力拒否にも使う。

```
ipv6 access-list block-list deny ip src any dest any
ipv6 access-list dhcpv6-list permit udp src any sport any dest any dport eq 546
ipv6 access-list dhcpv6-list permit udp src any sport any dest any dport eq 547
ipv6 access-list icmpv6-list permit icmp src any dest any
ipv6 access-list permit-list permit ip src any dest any
ipv6 access-list dynamic cache 65535
ipv6 access-list dynamic dflt-list access permit-list
```

### 2-3. DHCPv6-PD clientとBVI10

委任prefixの`/64`をBVI10へ付与する。**`ipv6 nd ra enable`と`ipv6 dhcp server`は設定しない。**

```
ipv6 dhcp client-profile dhcpv6-cl
  option-request dns-servers
  ia-pd subscriber BVI10 ::/64 eui-64
  exit
!
interface BVI10
  ipv6 enable
  ipv6 filter block-list 100 in
  exit
```

### 2-4. WAN

この時点で旧IPv4経路は使えなくなる。

```
no ip route default GigaEthernet0.0
!
interface GigaEthernet0.0
  description WAN1-IPoE
  no ip napt enable
  no ip napt hairpinning
  no ip napt translation max-entries
  no ip napt translation tcp-timeout
  no ip napt translation udp-timeout
  no ip napt translation dns-timeout
  no ip tcp adjust-mss
  no ip address
  ipv6 enable
  ipv6 dhcp client dhcpv6-cl
  ipv6 filter dhcpv6-list 1 in
  ipv6 filter icmpv6-list 2 in
  ipv6 filter block-list 100 in
  ipv6 filter dhcpv6-list 1 out
  ipv6 filter icmpv6-list 2 out
  ipv6 filter dflt-list 100 out
  exit
```

`no ip napt translation ...`が値なしで受け付けられない場合は、変更前の値をつけて
`no ip napt translation max-entries 16384`のように投入する。

### 2-5. DS-Liteトンネルとdefault route

```
interface Tunnel0.0
  description Xpass-DS-Lite
  tunnel mode 4-over-6
  tunnel destination fqdn dgw.xpass.jp
  tunnel source BVI10
  ip unnumbered BVI10
  ip tcp adjust-mss auto
  no shutdown
  exit
!
ip route default Tunnel0.0
```

### 2-6. NTP送信元

```
no ntp server 210.173.160.27
no ntp server 210.173.160.57
no ntp server 210.173.160.87
ntp server 210.173.160.27 timeout 128 source BVI10 priority 30
ntp server 210.173.160.57 timeout 128 source BVI10 priority 20
ntp server 210.173.160.87 timeout 128 source BVI10 priority 10
ntp source BVI10
```

## 3. 確認

IX2215のshowコマンドの名前・出力は版で異なる場合がある。見つからなければ`show ?`で探す。

| 確認 | 方法 | 期待 |
| --- | --- | --- |
| PD取得 | `show ipv6 dhcp client`（または相当） | `dhcpv6-cl`でprefixを取得している |
| BVI10のaddress | `show ipv6 address` | BVI10に委任prefixの`/64`のglobal addressがある。BVI20/30/40にはない |
| IPv6 default | `show ipv6 route` | defaultが`GigaEthernet0.0`のlink-local next hopへ向く |
| トンネル | `show interface Tunnel0.0`、`show ip route` | Tunnel0.0がup、IPv4 defaultがTunnel0.0 |
| IX自身のIPv6 | `ping6 2001:4860:4860::8888` | 応答がある（任意） |
| IPv4 Internet | VLAN 20のPCでWebを開き、`curl -4 https://ifconfig.me` | 接続でき、表示されるIPv4 addressが変更前と異なる（addressはrepoへ記録しない） |
| 各zoneのInternet | VLAN 10/30/40の端末から外部のHTTPS | 接続できる |
| ゾーン境界 | Guest→Server、IoT→Serverの拒否を抜き取り確認 | 変更前と同じく拒否される |
| LANへIPv6が漏れない | VLAN 20のPCとpve1でglobal IPv6 addressとIPv6 default routeの有無 | どちらもない。`curl -6`は失敗する |
| Tailscale | gateway VM（.102）で`tailscale netcheck`と`tailscale status` | Running。外部端末から`192.168.10.0/24`のsubnet routeとexit nodeが使える。direct / DERP中継のどちらかを記録する |
| 監視 | Healthchecks.ioのdead-man、Gatus、Discord通知 | 遅延なく届く |
| NTP | IXの時刻と同期状態 | 同期している |
| sFlow | ElastiFlowへの着信 | 継続している |

## 4. 保存

すべて確認できたら`write memory`する。

## 5. repoへの反映

1. `show running-config`を採取し、認証情報をマスクしたうえで
   `files/infrastructure/network/config.txt`へ同期する（並び順ではなく行の集合で比較する）。
2. [network README](../../files/infrastructure/network/README.md)の「WAN」「NTPとQoS」を
   変更後の状態に書き換え、「WAN移行（予定）」節を実施記録へ置き換える。
3. [ADR-0019](../adr/0019-wan-ipoe-xpass-ds-lite.md)とADR索引の状態を更新する。
4. 下の実施記録を埋める。

## rollback

### 保存前（`write memory`していない）

1. `reload`し、保存済みの変更前構成で起動させる。
2. `GigaEthernet0`の配線を旧上流機器へ戻す。
3. 変更前と同じくInternet、Tailscaleが使えることを確認する。

### 保存後

事前に採取した`tmp/ix/`の構成を基準に、変更前の行を戻す。主な差分は次のとおり。

```
no ip route default Tunnel0.0
ip route default GigaEthernet0.0
!
interface Tunnel0.0
  shutdown
  exit
!
interface GigaEthernet0.0
  no ipv6 filter dflt-list 100 out
  no ipv6 filter icmpv6-list 2 out
  no ipv6 filter dhcpv6-list 1 out
  no ipv6 filter block-list 100 in
  no ipv6 filter icmpv6-list 2 in
  no ipv6 filter dhcpv6-list 1 in
  no ipv6 dhcp client
  no ipv6 enable
  description WAN1
  ip address dhcp receive-default
  ip tcp adjust-mss auto
  ip napt enable
  ip napt hairpinning
  ip napt translation max-entries 16384
  ip napt translation tcp-timeout 3600
  ip napt translation udp-timeout 1800
  ip napt translation dns-timeout 30
  exit
!
interface BVI10
  no ipv6 filter block-list 100 in
  no ipv6 enable
  exit
!
ntp server 210.173.160.27 timeout 128 source GigaEthernet0.0 priority 30
ntp server 210.173.160.57 timeout 128 source GigaEthernet0.0 priority 20
ntp server 210.173.160.87 timeout 128 source GigaEthernet0.0 priority 10
ntp source GigaEthernet0.0
```

配線を旧上流機器へ戻し、確認後に`write memory`する。不要になったIPv6 access-list、
`ipv6 dhcp client-profile`、`proxy-dns`、`ipv6 ufs-cache`は、変更前構成との差分として順に削除する。

## 実施記録

| 項目 | 値 |
| --- | --- |
| メンテナンス日/操作者 | 未実施 |
| 変更前構成の採取場所 | |
| 投入時のエラー/手順からの差異 | |
| 確認結果 | |
| Tailscaleの接続形態（direct / DERP） | |
| `write memory` / config.txt同期のcommit | |
| rollbackの有無 | |
