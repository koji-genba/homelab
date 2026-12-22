# ADR-0019: AutheliaでWeb UIのログインをまとめる

- 日付: 2026-12-22
- 状態: 採用。基盤は2026-12-22に本番反映し、実機のパスキー登録も確認済み。ゲート・OIDC clientは2026-12-23に本番反映し、ログインを確認済み
- 関連: [#118](https://github.com/koji-genba/homelab/issues/118)、[ADR-0002](0002-iac-and-deployment-boundaries.md)、[運用手順](../operations/authelia.md)

## 背景

Web UIごとにログインが必要で、資格情報の管理も分かれている。ブラウザで一度ログインし、
パスキーを使えるようにしたい。ユーザーを持つアプリにはOIDC、その他にはCaddyのforward_authを使う。
設定とユーザーはGit・SOPSから復元できることを重視する。

## 決定

Authelia単体をApps VMの`authelia` projectに置く。公式4.39.28のmulti-arch indexを固定し、
非root・read-only rootfsで動かす。SQLiteはAnsible管理のexternal named volumeに置き、Composeの`down -v`では削除しない。
非秘密の設定はGitからread-only bindし、ユーザーと秘密はAnsibleで配る。
`auth.kojigenba-srv.com`にログイン基盤を置く。12のブラウザsiteにゲートを置き、Open WebUI・Proxmox・HermesをOIDC clientにする。

認証は`one_factor`とする。安定版のパスキーログインを有効にし、user verificationは`required`とする。
パスキーをtwo factorへ数えるexperimental設定は使わない。LAN/tailnetの到達制限を維持する。
file backendのパスワードはargon2id。復旧用のパスワードを保持し、リセット・変更UIは無効にする。
SOPSとAnsibleがユーザー定義の正本であり、UIからusers fileを書き換えない。

cookie domainは`kojigenba-srv.com`、通常の有効期間は12時間・無操作1時間、remember meは30日。
Redisは置かず、再起動で全sessionが消える。パスキーログインはremember me有効時にremembered sessionとなり、
通常の無操作1時間とは扱いが異なる。詳細は[運用手順](../operations/authelia.md)を参照する。

各アプリの認証方式は次のとおりとする。

| 対象 | 方式 |
| --- | --- |
| Homepage、Gatus、SearXNGのブラウザ、ElastiFlow、stashPad、sparkDash | CaddyのCookieSessionだけのforward_auth。sparkDashのBearerは維持 |
| AdGuard Home | `users`を維持し、ゲート通過後にCaddyがBasicを注入する。管理APIを無認証にしない |
| Dagu | `auth.mode: none`と外側ゲート。DAG書込み禁止、terminal無効、既存のpath/method制限を維持 |
| SillyTavern | ゲート通過後にCaddyがBasicを注入。`basicAuthMode`と単一ユーザーのデータを維持 |
| Open WebUI、Proxmox、Hermes | アプリ自身のOIDC。Hermes Desktopの接続確認も有効化の条件とする |
| mcp-searxng、内部probe、機械用検索経路 | 対話ゲートの対象外。既存の閉域化を維持 |

SillyTavernの信頼ヘッダーSSOには`enableUserAccounts`が必須であり、`default-user`1人の状態では
ヘッダーに関係なく全員が自動ログインする。別名ユーザーにはデータ移行が必要で、同じDocker networkからの
直接アクセスも無認証になるため、単一ユーザー運用ではBasicを残す。将来ユーザーを増やす場合はSSOを追加し、
CaddyでAutheliaのadminを`default-user`へ対応づけ、全ユーザーにパスワードを設定する。

Hermesはconfidential client + PKCEを使い、basicを非常口として残す。`offline_access`は使わず、ID tokenは30日とする。
basicの最長30日に近づけて、入り直しを増やさないためである。延長はされず、ログインから30日で必ず切れる。
Autheliaで利用者を無効にしても、発行済みのHermesのセッションは切れない。失効はHermes側で行う（[手順](../operations/hermes-agent.md#セッションの失効)）。
Proxmoxは`username-claim=username`（Autheliaの`preferred_username`に対応）とし、autocreateを無効にして`root@pam`を残す。
Autheliaのユーザー名は改名・再利用しない。改名するとProxmoxの既存ユーザーとACLとの対応が外れる。
Open WebUIはメール一致で既存アカウントへ結合するため、Authelia adminのemailを既存のOpen WebUI adminのemailと一致させる。

DaguのJWTをCaddyで注入するだけでは、空のlocalStorageのUIログインを省略できなかった。
同版のproxy/OIDC SSOはライセンスを要するため、採用しない。Daguはゲート導入に合わせてnoneへ変更する。旧builtin管理者データはvolumeに保持するが利用しない。

4.39.28はtwo_factor policyが1つもないと`available_methods`が空になり、設定画面にパスキー登録欄が出ない。
そのためルールの先頭に未使用の`passkey-enrollment.kojigenba-srv.com`をtwo_factorで置く。DNSもsiteも作らず、
実際のゲートはone_factorを維持する。TOTPは無効とし、登録用設定URLを直接開く。

Caddyのauth siteは信頼networkに全path、それ以外の送信元にはdiscovery、JWKS、token、userinfo、introspection、revocationだけを許可する。
これはCaddy経由の制限であり、同じDocker networkからAutheliaへの直接到達は防がない。直接接続でもログインは必要である。
OIDCの公開endpointは公開情報の取得、client認証やtokenの検証に使う。

session cookieは親ドメインに効くため、ゲートを導入するときにCaddyでアプリへ渡す前にCookieから
`authelia_session`だけを除く。アプリ自身のcookieは維持し、ゲートのないアプリsiteも除去対象とする。Authelia自身への転送ではsession cookieを維持する。

## 秘密と復旧

Compose変更だけで利用できるよう、OIDCのHMAC・RSA鍵・client digest、Open WebUIの平文secret、
CaddyのAdGuard/SillyTavern Basic注入値を配る。
Proxmox/Hermesの平文secretはApps VMへ配らない。pve1の`openid_realm` roleとAgentの`agent_stack` roleが、
Apps bundleから管理端末で必要な値だけを抽出して配る。

backupは既存のApps VM週次vzdump（日曜01:00、snapshot、zstd、3世代）に含める。
専用の日次DB backupは追加しない。最大で前回取得以降の登録を失うことを受け入れる。
VM snapshotによるDB復元のアプリケーション整合性は未検証である。
DBを失うとパスキーも消えるが、SOPSのユーザー・鍵からパスワードで入り直せる。
OIDC subjectは固定UUIDv4を保存し、初回・DB再作成時に`storage user identifiers add`で登録する。
同じusername/service/sectorを維持する。鍵の復元だけでsubjectが戻るとは扱わない。

## 検討した代案

- Pocket ID + oauth2-proxy: パスキー専用として扱いやすいが2コンテナとなり、ユーザー・clientの正本がDB/APIになる。
- Authentik / Keycloak / ZITADEL: 1人の運用には構成が大きい。
- Rauthy / VoidAuth: まだ若く、採用を見送る。
- tinyauthなどのゲートだけ: OIDCを使うアプリのログインが残る。
- Basicの資格情報統一: ホストごとに入力が必要で、ブラウザ全体のログアウトも扱いづらい。
- Tailscale IDだけ: 端末の到達制限として使い、ブラウザでの明示ログインは別に設ける。
- AdGuardの`users: []`: APIも無認証になるため採らない。

## 検証の境界

ローカルDockerで設定validate、パスワードログイン、非rootのvolume書込み、DB識別子の再起動後の保持と
session失効を確認した。2026-12-22に基盤、2026-12-23にゲートとOIDCを本番へ反映し、
実デバイスのパスキー登録と各アプリのログインを確認した。vzdumpからのAuthelia復旧、
実アプリの長時間WebSocket・SSEは未検証である。残る項目は[運用手順](../operations/authelia.md#ローカル検証と残る確認)に記す。

## 2026-12-23 ゲート実装の補足

採用済みの方式に従い、homepage、status、searxng、elastiflow、sparkdash、dns、hf-downloader、
sillytavernとstashPadの4 siteにtrusted networks制限とCookieSessionゲートを置く。
Homepage・GatusのCaddy Basicを除き、AdGuard/SillyTavernはゲート後に配布済みBasicを上書き注入する。
identity除去・認可・session cookie除去・転送の順序はrouteで固定する。
Open WebUI・Hermes・mcp-searxngもsession cookieを転送せず、authだけは維持する。
AdGuardは古い`agh_session`をBasicより優先するため、dnsだけはCookieを全部除く。

Hermesの内蔵web toolsetはrepo設定で無効なので、SEARXNG_URL用の送信元例外を置かない。
Homepage検索はブラウザ遷移のみで変更しない。Gatusはtrusted networks外なので、
403を認証ゲートの動作確認とは扱わない。既存TLS・dead-man監視の目的を維持し、
ゲートの遮断は実Autheliaを使うローカル回帰検証へ含める。
基盤PR #310のansible-apply完了後にmergeし、authelia・edge・hf-downloaderのreconcileだけで反映する。
緊急時のゲート解除は[運用手順](../operations/authelia.md)に従い、Daguをnoneのまま露出させない。

## 2026-12-23 OIDC実装の補足

3つのclientはすべてconfidentialとし、PKCE（S256）を必須にする。認可は`group:admins`のone_factorに限る。
この判定はaccess_controlと独立で、パスキー登録欄を出すための未使用two_factorルールは影響しない。

同意は`pre-configured`（1年）とする。初回に「Remember Consent」を選べば、以後はパスキー1回で入れる。
`implicit`なら初回の1操作も省けるが、公式は仕様外でclient secretの漏洩時に悪用され得るとして勧めていない。
差が初回だけなので採らない。

- Open WebUIはemail一致で既存アカウントへ結合し、自動登録は無効のままにする。
  メールアドレスの正本がSOPSで、providerがAutheliaだけなので、一致による乗っ取りは起きない。
  パスワードのフォームは、本番でOIDCを確認した後、2026-12-23に[手順](../operations/open-webui.md#パスワードログインを止める)で止めた。
- Proxmoxはrealm・user・ACLを`openid_realm` roleで管理する。既定のrealmは変えない。
  [手順](../operations/proxmox-host-recovery.md#autheliaでのweb-uiログイン)
- HermesはID tokenだけを読むため、`preferred_username`・`name`・`email`をID tokenに入れる。
  [手順](../operations/hermes-agent.md#authelia-でのログインoidc)

Autheliaが起動しないと12のゲートがすべて502になる。CIでは実際の設定から起動し、
3 clientのログインを通しで検査する。
