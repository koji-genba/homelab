# ADR-0019: WANをen光クロスのIPv6 IPoEとXpass DS-Liteへ切り替える

- 日付: 2026-11-30
- 状態: 採用。repoに手順を定義済み、IX2215へは未反映（実機未検証）
- [ADR-0003](0003-four-network-zones.md)の「IPv6は無効化する」を、IX2215のWAN側と
  トンネル送信元に限って置き換える。LAN各ゾーンのIPv4のみの方針は維持する。

## 背景

IX2215の`GigaEthernet0.0`は、上流からIPv4アドレスとdefault routeをDHCPで受け取り、
自身でNAPTしていた。上流をen光の10Gプラン（フレッツ光クロス）とクロスパス（Xpass）
動的IPサービスへ変更し、IPv4はIPv6 IPoE上のDS-Lite（IPv4 over IPv6）で確保する。

クロスはひかり電話の有無にかかわらず、ONU直結のルータへIPv6 prefixをDHCPv6-PDで
払い出す。DS-LiteのB4（IX2215）は、払い出しから得たglobal IPv6 addressを送信元として
AFTRへトンネルを張る。AFTRのFQDNはen光の案内で`dgw.xpass.jp`と指定されている。

## 決定

- 設定はNECの「クロスパス（Xpass）動的IPサービス設定ガイド」設定例2（DHCPv6-PD）に
  合わせる。IX2215のソフトウェア10.11.6は、ガイドが要求するver.10.2以降を満たす。
- `GigaEthernet0.0`はIPv4アドレスとNAPTを外し、IPv6 enable、DHCPv6-PD client、
  ガイド推奨のIPv6動的フィルタ（DHCPv6・ICMPv6以外の着信を拒否）だけを持つ。
- `Tunnel0.0`を`tunnel mode 4-over-6`、宛先`fqdn dgw.xpass.jp`で作成し、IPv4 default routeを
  向ける。IPv4のNAT44はAFTRが行うため、IX2215ではNAPTしない。MSSはトンネル側で調整する。
- 委任prefixの`/64`は**BVI10（Server VLAN）にだけ**付与し、トンネルの送信元とする。
  ガイドではLAN側へRAとDHCPv6 serverを設定するが、ここでは**`ipv6 nd ra enable`と
  DHCPv6 serverを設定しない**。さらにBVI10へIPv6の全拒否input filterを付け、LAN端末から
  IPv6を転送させない。BVI20/30/40はIPv6を有効化しない。
- NTPの送信元を`GigaEthernet0.0`（IPv4アドレスを持たなくなる）からBVI10へ変更する。
- FQDN宛先の解決のため、ガイドどおりDHCPv6でDNS serverを取得し、`proxy-dns`を有効化する。
  DHCPで配布するDNS server（`1.1.1.1`、`8.8.8.8`）は変更しない。

LAN配下はIPv4のみであり、[目標ネットワークゾーン](../network/target-zones.md)のIPv4ゾーン
ポリシーとApps VMのIPv6無効化はそのまま有効である。LANへIPv6を配布する場合は、IPv4と同等の
IPv6ゾーンポリシーを持つ新しいADRを先に作成する。

## 理由

- 委任prefixをどこかのinterfaceへ付与しないとトンネル送信元のglobal addressが得られない。
  NECガイドが検証している「LAN側interfaceへ付与」の形を崩さず、RAを出さない・入力を拒否する
  ことでLANへのIPv6導入を避ける。Loopbackへの付与は公式例がなく、採用しない。
- AFTR側でNAT44されるため、IX2215側の二重NAPTは不要である。

## 影響とリスク

- **IPv4の受信公開ができなくなる。** 現在の保存構成に静的NAPTはないため、既存の公開は失われない。
  外部からの到達はTailscaleを前提とする。
- **TailscaleはAFTRのCGNAT配下になる。** NATの挙動によっては直接接続できずDERP中継になる。
  gatewayのsubnet routeとexit node、Apps VMへの経路を移行時に確認する。
- **速度上限はIX2215の1Gbps portになる。** クロスの10Gは活かせない。既知の単一flow約200Mbps
  問題との関係は未調査。
- **IPv4のセッション上限・ポート数はAFTR側の事業者仕様に従う**（値は未確認）。
  IX2215側のNAPT table設定（16,384 entries、timeout）は不要になり削除する。
- IX2215自身はIPv6 global addressを持つ。SSH/HTTP管理はIPv4だけで有効化しており（`ssh-server ip`、
  `http-server ip`）、WANの着信filterでも拒否する。
- `proxy-dns`によりIX2215が各BVIでDNS問い合わせに応答するようになる。配布DNSは変えないため
  通常のclientは使わない。不要と確認できれば移行後に無効化を検討する。
- [#32](https://github.com/koji-genba/homelab/issues/32)（RA・DHCPv6・IPv6転送の明示無効化）は、
  RAとDHCPv6 serverを設定しないこととBVI10の入力拒否で一部を満たすが、IPv6転送自体は有効になる。
  実機確認後に#32の扱いを更新する。

## 手順

投入・確認・rollbackは[WANのIPoE / DS-Lite移行手順](../network/wan-ipoe-dslite.md)に従う。
`files/infrastructure/network/config.txt`は実機反映と`write memory`の後に同期する。
