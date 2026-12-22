# Authelia運用

- 状態: 基盤は2026-12-22に本番反映し、固定subjectの登録と実デバイスのパスキー登録・ログインを確認済み。Caddyゲート・OIDC clientはrepoに実装し、本番の動作は未検証
- 対象: `authelia` project、`https://auth.kojigenba-srv.com`
- 判断: [ADR-0019](../adr/0019-authelia.md)。反映の境界は[アプリのライフサイクル](application-lifecycle.md)

## 構成

CaddyがTLSを終端し、`homelab_frontend`の`authelia:9091`へ渡す。host portは公開しない。
公式4.39.28のmulti-arch imageを使い、UID/GID `10003:10003`、capabilityなし、read-only rootfs、
`no-new-privileges`、`/tmp` tmpfs、メモリ上限1 GiBとする。restart policyは設定しない。
標準healthcheckの起動時file書込みを無効にし、wgetで`/api/health`を検査する。

`config/configuration.yml`はGitからread-only bindする。SQLiteと通知fileは
`homelab-authelia_data` volumeの`/data/db.sqlite3`、`/data/notification.txt`に置く。
公式imageにはこのdirectoryの所有権設定がないため、Ansibleがvolumeを作り、mountpointの
所有者を10003:10003、modeを0700にしてから起動する。Composeでは`external: true`と固定名を指定し、
`down -v`でも削除しない。DBをNFSへ置かない。volumeが未作成でも`compose config`とreconcileの事前検証は成功するが、
起動は`external volume "homelab-authelia_data" not found`で失敗し、自動作成しない。初回はAnsibleで準備する。
reconcile/rollbackは同じvolumeを再利用し、volume未作成時は起動に失敗する。rollbackはDBを巻き戻さない。起動失敗時はreconcileがpendingへ残して再試行し、
rollbackは失敗を記録してreconcileのpauseを維持する。

usersはSOPSからAnsibleでrenderする。`password_reset`、`password_change`は無効で、YAMLを正本とする。
session・storage・OIDC HMACの鍵は`AUTHELIA_*_FILE`で読む。OIDCのRSA鍵・client digestは配布済みのfileを
`{{ secret "/run/secrets/authelia/oidc-jwks.pem" | mindent 10 "|" | msquote }}`などのtemplate filterで読む。
fileが1つでも欠けるとAutheliaは起動しない。clientの設定は[OIDC client](#oidc-client)を参照する。

Caddyのauth siteはLAN/tailnetの既存trusted networksから全pathを許可する。
それ以外の送信元にはCaddy経由でdiscovery 2種、`/jwks.json`、`/api/oidc/token`、`/api/oidc/userinfo`、
`/api/oidc/introspection`、`/api/oidc/revocation`だけを許可し、それ以外は403にする。
これはCaddy経由の制限であり、同じ`homelab_frontend`のcontainerから`authelia:9091`への直接到達は防がない。
直接接続でもログインは必要である。OIDCの公開endpointでは、discovery/JWKSは公開情報、token等はclient認証やtokenの検証を使う。
edgeの`env_file`が配布済みの`ADGUARD_BASIC_AUTH`と`SILLYTAVERN_BASIC_AUTH`を読むため、
`edge/compose.yaml`のenvironment追加は不要。旧`GATUS_BASIC_AUTH_*`は未使用のまま残しても影響しない。

## 初回反映

基盤は2026-12-22に本番反映した。digest gateで停止した場合の再作成とrollbackは未検証。apply、VM操作、rollbackには明示承認が必要。
以下は基盤の初回導入手順。**ゲート設定を含まないPR #310の版を先に反映し、
そのansible-apply完了とAuthelia起動・Basic注入値の配布を確認してからゲートをmergeする。**
ゲート導入後の変更を使って、apply前の既存サイト継続を前提にしない。

1. [secret inventory](../../files/infrastructure/secrets/runtime.yaml.example)の新しい鍵を管理端末で準備する。
   暗号化bundleの編集は[secret手順](../../files/infrastructure/secrets/README.md)に従う。
   この実装作業では本番bundleを開かず、更新していない。
2. PRをmergeし、既存の15分reconcileでVM checkoutが進むのを確認する。
   古いhelperはAutheliaを知らないので、この段階では起動しない。
   edge・Homepage・monitoringは従来のsecret/envで再作成できる。edgeには新しい必須envやsecret mountを足していない。
   Caddyは設定検証時に未起動upstreamの名前解決を要求しない。既存サイトの経路は維持する。
   authへの接続は起動まで502、GatusのAuthelia項目はdown、Homepageのprobeも失敗し得る。
   これはPR #146の初回反映と同じく監視が先行する期間であり、早めに次へ進む。
3. 同じ版の管理端末から`make ansible-apply`を実行する。VM側Git taskは`update: false`なので、
   checkoutを先に進める必要がある。追加のNFS・pve1作業は不要。
   checkout更新前のapplyがdigest gateで停止すると、secret/envのchangedは既に消費され、
   再実行では変更なしと判定されて全projectが再作成されない場合がある。
   checkout更新とapplyの成功後に、`sudo env HOMELAB_FORCE_RECREATE=true /usr/local/sbin/homelab-compose-up all`を実行する。
   詳細は[SearXNGの初回反映](searxng.md#初回反映手順)も参照する。
   pre_tasksで復号・必須鍵・PEM・UUID・client digestの形式と平文との一致を検査する。
   不足時は`Stop before changing services when Authelia secrets are missing or invalid`で
   `Missing or invalid Authelia/OIDC/AdGuard runtime keys...`と停止する。
   この検証はサービス停止・roleによるhost設定・secret配布より前にある。
4. helper・DNS rewrite・secret・volume所有権が反映される。
   runtime変更で全13 projectsを再作成するため、DNS・SMB・実行中ジョブも短時間止まる。
   起動順はedge → dns → authelia → 残り、停止は逆順。起動していなければ
   `sudo /usr/local/sbin/homelab-compose-up authelia`で確認する。
5. `https://auth.kojigenba-srv.com`で管理者のパスワードログインを確認する。
   次の固定subject登録とパスキー登録を行う。OIDC clientを有効にする前にsubjectを登録する。

## 鍵の準備

値は記録・issue・shell historyへ貼らない。生成と暗号化bundleの編集は管理端末で行う。

| SOPS key | 形式・生成方法 |
| --- | --- |
| `authelia.session_secret` | `openssl rand -hex 32`。他の鍵と独立に生成 |
| `authelia.storage_encryption_key` | `openssl rand -hex 32`。DBと対で保管し、復旧時に変更しない |
| `authelia.oidc_hmac_secret` | `openssl rand -hex 32`。OIDC用 |
| `authelia.oidc_jwks_private_key` | RSA秘密鍵PEMのYAML block scalar。`openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096`。パスフレーズなし |
| `authelia.admin.username` | 英数字で始まる英数字・`_`・`.`・`-`。改名・再利用しない。改名するとProxmoxの既存ユーザー・ACLとの対応が外れる |
| `authelia.admin.displayname` | 空でない表示名 |
| `authelia.admin.email` | Open WebUIの既存adminと同じメールアドレス。メール一致で既存アカウントへ結合する |
| `authelia.admin.password_hash` | 同じ版の`authelia crypto hash generate argon2 --variant argon2id`のdigest。対話入力を使う |
| `authelia.admin.oidc_subject` | `python3 -c 'import uuid; print(uuid.uuid4())'`で一度生成する固定UUIDv4 |
| `authelia.oidc_clients.open_webui.secret` | `openssl rand -hex 32`。Appsの`open-webui.env`へ配り、Open WebUIが読む |
| `authelia.oidc_clients.open_webui.secret_hash` | 上の平文を同版CLIの`crypto hash generate pbkdf2 --variant sha512`へ対話入力したdigest |
| `authelia.oidc_clients.proxmox.secret` / `secret_hash` | 同様に独立生成。平文はpve1の`openid_realm` role、digestはAppsのsecrets roleが配る |
| `authelia.oidc_clients.hermes.secret` / `secret_hash` | 同様に独立生成。平文はAgentの`agent_stack` role、digestはAppsのsecrets roleが配る |
| `adguard.password` | 既存`adguard.username`のパスワード。`adguard.password_hash`と必ず同じパスワードにする |

AdGuardは既存inventoryにbcrypt hashしかなく、そこから平文を復元できない。
運用者が既存パスワードを確認し、確認できなければ新しい同一パスワードから平文とbcryptを更新する。
管理端末の既存libcryptを用いてbcryptとの一致を配布前に検証する。Pythonのbcrypt/passlibやhtpasswdは不要である。
Caddyへ配る`ADGUARD_BASIC_AUTH`は`username:password`のBase64で、秘密として扱う。
ゲート通過後、CaddyがAuthorizationへ注入する。SillyTavernも既存のusername/passwordから
`SILLYTAVERN_BASIC_AUTH`を作ってedge.envへ配布する。両アプリのusernameに`:`がある場合は拒否する。

Proxmox/Hermesの平文はApps VMへ配らない。pve1とagentの各roleが、Apps bundleから必要な値だけを
管理端末で抽出して配る。両方のbundleへ二重に登録しない。Apps基盤のsecretは配布済みなので、
gate・Open WebUI設定はComposeのreconcileで反映できる。

## パスキー登録

実デバイスのパスキー登録とログインは本番で確認した（2026-12-22）。信頼した端末から
`https://auth.kojigenba-srv.com/settings/two-factor-authentication`を直接開き、パスワードでログインして登録する。
4.39.28はtwo_factor policyがないと登録手段を返さないため、DNS/siteのない未使用名にtwo_factorルールを置く。
TOTPは無効にする。authのトップを直接開いてログインすると2要素目の画面で止まるが、ログイン自体は成立しており、one_factorのゲートとOIDC clientには影響しない。
`rd`付きのログインは通常どおり戻り先へ進む。user verificationは`required`なので、端末のPIN・生体認証等を利用する。
本人確認コードの送信を選び、SSHでApps VMの通知fileを確認する。

```sh
cd /opt/homelab
sudo docker compose --project-name homelab-authelia --env-file /etc/homelab/compose.env \
  --file files/services/compose/authelia/compose.yaml exec -T authelia cat /data/notification.txt
```

最新の自分宛て通知のコードをブラウザへ入力する。**コードは発行から5分で期限切れ**となる。
期限切れなら再発行し、古い通知を使わない。確認後のelevated sessionは既定10分で、コードの5分とは別。
通知fileには本人確認情報が残るので、ログやissueへ貼らない。
普段使いと予備の**2個以上**を登録し、別ブラウザ/sessionから両方のログインを確認する。
端末同期だけに頼らず、予備の保管・利用方法も確認する。

remember meは30日。4.39.28の標準パスキーUIは、remember meが有効ならremembered sessionを要求する。
この場合、通常sessionの無操作1時間では失効しない。パスワードでremember meを選ばない場合は
12時間の有効期間と無操作1時間が適用される。Redisなしなので、どちらもAuthelia再起動で失効する。
[公式session説明](https://www.authelia.com/configuration/session/introduction/#remember_me)、
[WebAuthn設定](https://www.authelia.com/configuration/second-factor/webauthn/)も参照する。

## 固定OIDC subjectの登録

初回・DB再作成後に行う。初回の登録は本番で確認した（2026-12-22）。DB再作成後の登録と`export`での照合は未検証。
実際のusernameを`<username>`へ指定する。UUIDはSOPSから配布済みのfileを読む。

```sh
cd /opt/homelab
sudo docker compose --project-name homelab-authelia --env-file /etc/homelab/compose.env \
  --file files/services/compose/authelia/compose.yaml exec -T authelia sh -c \
  'authelia storage user identifiers add "$1" --identifier "$(cat /run/secrets/authelia/oidc-subject)" \
    --config /config/configuration.yml --config.experimental.filters template' sh '<username>'
```

既定のservice `openid`、空のsector、同じusernameに登録する。
既存identifierを上書きするコマンドとして使わない。DBが戻っている場合はまず
`storage user identifiers export --file /tmp/identifiers.yml`（同じconfig/filter指定）で照合する。
exportのfileも運用者だけが扱い、不要になれば削除する。
pairwise等でsectorを変える場合は、このUUIDだけで同一subを保証できない。既存アカウントとの対応を確認する。

## OIDC client

| client | 戻り先 | 反映 | アプリ側の手順 |
| --- | --- | --- | --- |
| `open-webui` | `https://openwebui.kojigenba-srv.com/oauth/oidc/callback` | reconcile | [Open WebUI](open-webui.md#autheliaでのログイン) |
| `proxmox` | `https://192.168.10.11:8006`、`https://pve1.kojigenba-srv.com:8006` | pve1のapply | [Proxmox](proxmox-host-recovery.md#autheliaでのweb-uiログイン) |
| `hermes` | `https://hermes.kojigenba-srv.com/auth/callback` | Agentのapply | [Hermes](hermes-agent.md#authelia-でのログインoidc) |

- 3つともclient secretとPKCE（S256）を必須とし、scopeは`openid profile email`だけを許す。
- `group:admins`以外は拒否する。判定は`access_control`と独立で、未使用のtwo_factorルールは影響しない。
- 戻り先は完全一致である。Proxmoxは開いたURLのoriginを送るので、末尾に`/`を付けて登録しない。
- ID tokenは既定の1時間、`hermes`だけ30日。HermesはID tokenだけを読むため、名前とemailもID tokenに入れる。
- 同意画面では「Remember Consent」を選んでからACCEPTを押す。以後1年はパスキーまたはパスワードだけで入れる。
  選ばなければ毎回聞かれる。記録はDBにあり、DBを失うと聞き直す。同意を省く`implicit`は公式が非推奨なので使わない。
- 利用者を無効にしても、アプリ側の発行済みログインは切れない。端末の紛失や漏えいが疑われるときは、
  Hermesも[セッションの失効](hermes-agent.md#セッションの失効)を行う。
- **Autheliaのユーザー名は変えない。** 固定subjectとProxmoxのuserがユーザー名に結び付いている。

### OIDCの反映

1. 固定subjectが登録済みであることを確認する。先にOIDCでログインすると、別のsubjectが自動で作られる。
   照合に使う`storage user identifiers export`は[固定OIDC subjectの登録](#固定oidc-subjectの登録)を参照する。
2. mergeするとreconcileが`authelia`と`open-webui`を再作成する。Autheliaの全sessionが切れ、
   起動までの間は12のゲートが502になる。
3. 次のコマンドで`https://auth.kojigenba-srv.com`が返ることを確認し、Open WebUIへのログインを試す。

   ```sh
   curl -fsS https://auth.kojigenba-srv.com/.well-known/openid-configuration | jq -r .issuer
   ```

4. pve1、Agentの順に、上の表の手順でapplyする。Agentのapplyは実行中のHermesの作業を中断する。

Autheliaが起動しなければ、[共通手順](application-lifecycle.md#rollbackと再開)で`authelia`をOIDC追加前のcommitへ戻す。
その間も、Open WebUI、Proxmox（`root@pam`）、Hermes（basic）は従来のログインを使える。
HermesへOIDCでログイン済みのブラウザは、[`/login`を直接開く](hermes-agent.md#authelia-でのログインoidc)。

### OIDCをやめるとき

OIDCを追加した変更のrevertをmergeすると、AutheliaとOpen WebUIはreconcileで戻る。
Open WebUIの既存のログイン・パスワード・chatは残る。
HermesはrevertをmergeしたmainからAgentのapply（`make ansible-apply-agent`）を流すまでOIDC設定が残り、
OIDCでログイン済みのブラウザは[503になる](hermes-agent.md#authelia-でのログインoidc)。
pve1のrealmなどはrevertでは消えないので、[pve1の片付け](proxmox-host-recovery.md#oidcをやめるときの片付け)を行う。
この手順は未検証。

### client secretの交換

1. 管理端末で平文とdigestを作り直し、Apps bundleの`secret`と`secret_hash`を一緒に更新する。
2. `make ansible-apply`でdigestを配り、Autheliaが再作成されてhealthyになったことを確認する。
   secretの変更なので全projectが再作成され、Open WebUIの平文もここで入れ替わる。
3. `proxmox`は`make ansible-apply-pve1 PVE1_ANSIBLE_ARGS='--tags openid_realm'`、
   `hermes`は`make ansible-apply-agent`で平文を配る。

2と3の間は、そのclientの新しいログインだけが失敗する。この手順の本番実施は未検証。

### ログインできないとき

| 症状 | 見るところ |
| --- | --- |
| Autheliaの画面で`invalid_request`と`redirect_uri` | 開いたURLが登録した戻り先と違う |
| アプリへ戻った後に失敗し、Autheliaのlogに`not authorized to use this client` | ユーザーが`admins`に入っていない |
| アプリへ戻った後に失敗し、token endpointが`invalid_client` | 平文とdigestの組が違う。上の交換手順をやり直す |
| Open WebUIだけが権限不足と表示する | Autheliaのemailが既存アカウントと違う |

## パスワード変更・復旧

パスワード変更は管理端末で新しいargon2id hashを作り、SOPSの`authelia.admin.password_hash`を更新して
Ansibleを適用する。users fileを直接編集しない。全project再作成とsession失効が起きるので利用の少ない時間に行う。
パスキーを失っても、このパスワードで入り直して再登録する。端末ごと紛失したら、Hermesの[セッションも失効](hermes-agent.md#セッションの失効)させる。
UIのpassword reset/changeは使えない。
これらの本番操作は未検証。

DBを失った場合は、まず[Apps VMの週次vzdump復旧](apps-vm-recovery.md)を検討する。
`/data`のDB・パスキー・identifierはVM diskに含まれる。取得後の変更は戻らず、最大で約1週間の登録を失い得る。
稼働DBと異なるstorage encryption keyを組み合わせない。VM snapshotからのAuthelia復旧は未検証。

DBなしで作り直す場合は、同じユーザー名・storage鍵・OIDC鍵・client secretをSOPSから配り直し、
Ansibleでvolume所有権を設定して起動する。パスワードで入り、OIDCを再開する前に固定subjectを登録し、
パスキーを2個以上登録し直す。SQLiteだけではsessionは永続化されない。
既存アカウントに違うsubで入って別ユーザーを作らないよう、OIDC再開前に必ず照合する。

## 版上げ前のDBの控え

DB schemaが上がった後に古いimageへ戻すと、古い版は起動できない。image/configだけのrollbackでは復旧できないため、
版上げ前に旧image・configの版と対にしてDBの控えを取る。imageにsqlite3がなければ、停止してdirectory全体をコピーする。

以下の本番手順は未検証。[ライフサイクル手順](application-lifecycle.md)でreconcileをpauseし、timerを止め、
実行中のreconcileの終了を確認する。コピー終了まで別のapply/upを実行しない。

```sh
cd /opt/homelab
backup_dir=/var/backups/homelab/authelia/$(date +%Y%m%d-%H%M%S)
sudo install -d -m 0700 "$backup_dir"
sudo docker compose --project-name homelab-authelia --env-file /etc/homelab/compose.env \
  --file files/services/compose/authelia/compose.yaml stop authelia
container=$(sudo docker compose --project-name homelab-authelia --env-file /etc/homelab/compose.env \
  --file files/services/compose/authelia/compose.yaml ps --all --quiet authelia)
sudo docker cp "$container:/data/." "$backup_dir/"
sudo /usr/local/sbin/homelab-compose-up authelia
```

停止したSQLiteのDBとjournal等をまとめてコピーし、一貫性を保つ。控えは通知・認証登録情報を含む秘密として扱い、
storage encryption keyも同じものを保持する。復元は停止中にdirectoryを戻し、10003:10003の所有権を維持して旧版で起動する。
公式4.39.28にsqlite3がないことを確認し、ローカルのダミーvolumeで停止→`docker cp`→コピーの
`PRAGMA integrity_check=ok`→再起動・ログインまで確認した。schemaを上げた後の旧版への復元と本番手順は未検証。
新schemaへ変換したDBを旧版へ渡さない。更新後の確認が済むまでreconcileのpauseを維持する。

## IdP・Caddyが停止したとき

ゲート対象はAuthelia停止時に502でfail closedとなり、再起動すると全sessionが失効する。
Open WebUI、Hermes、mcp-searxngは対話ゲートを持たないため、それぞれの既存認証・到達制限を使える。
HermesへOIDCでログイン済みのブラウザは、[`/login`を直接開いて](hermes-agent.md#authelia-でのログインoidc)basicで入る。
Open WebUIのパスワードログインを止めた後の入り方は[Open WebUIの復旧](open-webui.md#autheliaが使えないとき)を参照する。
SSH、ProxmoxのLAN IP `https://192.168.10.11:8006/`と`root@pam`、Terraform API tokenはIdPへ依存しない。
AdGuardは内蔵usersを残し、ElastiFlowはLANの`:5601`経路を残す。

SSHまたはProxmox consoleで`homelab-compose-up authelia` / `edge`とjournal・container logを確認する。
Caddyが停止するとauthの画面も使えない。以下の緊急復旧は本番で未検証であり、実行には明示承認が必要。

1. [ライフサイクル手順](application-lifecycle.md)に従いreconcileをpauseする。
   `homelab-app-reconcile.timer`を停止し、実行中のserviceが終わってから
   `/var/lib/homelab/reconcile.paused`を作る。VMのCaddyfileを編集するだけでは次のreconcileで戻る。
2. 基本はAutheliaを復旧する。必要なら以下の順で既知の正常設定へ戻す。
   **hf-downloaderのnone設定を残したまま、ゲートだけを外してはならない。**
   ゲート導入前へ戻す場合は、**先にhf-downloaderをbuiltinの既知の版へrollbackして認証を確認し、
   次にedgeを同じ版へ戻す**。この順序でnoneがゲートなしになる時間を作らない。
   builtinへ戻ったことは、ゲートにログインした状態の`https://hf-downloader.kojigenba-srv.com/api/v1/dags`が
   401になることで確認する（noneなら200、ゲート未ログインなら302）。この時点のedgeは
   `POST /api/v1/auth/login`を403にするため、Daguへのログインはedgeを戻した後に確認する。
   旧管理者データは既存volumeに残るが、本番での逆切替は未検証。新規volumeなら管理者準備まで公開しない。
3. 特定siteだけゲートを外す必要がある場合は、管理端末でreview可能な復旧設定を用意する。
   `gated_app`のsiteは、trusted networksを保持する`admin_networks`への置換でゲートを外せる。
   `dns`・`sillytavern`等の明示routeは対象の`import authelia_gate`を外し、同じ位置へ
   `import clear_identity`と`import strip_authelia_cookie`を置く。trusted networksとBasic注入を保持する。
   ただしHomepage・Gatus・SearXNG・Kibana・stashPadはアプリ独自のログインがないため、
   必要最小限のsite・信頼端末に限定する。hf-downloaderはゲートを残すか、builtinへ同時に戻す。
4. Caddyのvalidateと対象projectの再作成後、未許可送信元の403・アプリ認証・Cookieを確認する。
   任意のhost portを外部へ公開しない。復旧設定をGitの正本にも反映する。
   DBやsecretは設定rollbackでは戻らない。
5. ゲートありの版へ戻すときは**edgeを先に**戻す。rollbackはpendingへ実行順（hf-downloader → edge）に
   記録し、reconcileもその順に再作成するため、そのままpauseを解除するとDaguが先にnoneになり、
   edgeを再作成するまでゲートがない。pauseを残したまま、VM checkoutの版でedgeだけを再作成する。

   ```sh
   sudo env HOMELAB_FORCE_RECREATE=true /usr/local/sbin/homelab-compose-up edge
   ```

   未ログインの`https://hf-downloader.kojigenba-srv.com/`がauthへ302になることを確認してから、
   [再開手順](application-lifecycle.md#rollbackと再開)でpauseを解除し、timerも再開する。
   checkoutのedgeがゲートを含まない場合は、pendingの`edge`の行を先頭へ移してから解除する。

## ゲートの反映と監視

ゲートはhomepage、status、searxng、elastiflow、sparkdash、dns、hf-downloader、sillytavern、
prod、staging、prod.stashpad、staging.stashpadの12 siteへ付け、すべてtrusted networks内だけ許可する。
SillyTavernとstashPadのComposeはhost portなしで、[構成](../architecture/target-state.md)も
LAN/tailnetのみを前提とする。一般Internetから使う前提の記述はない。
`route`でRemote-User/Groups/Email/Name削除 → CookieSession専用forward_auth →
`authelia_session`だけの除去 → アプリ転送の順を固定する。空になったCookie headerは削除し、
他のcookieは残す。ただしdnsだけはCookieを全部除く。AdGuardは`agh_session`があると、期限切れでも
注入したBasicを見ずに自分のログイン画面を出し、そのcookieを消さないためである（ブラウザでの期限は1年）。
ゲート外のOpen WebUI・Hermes・mcp-searxngにもidentityとsession cookieの除去を行う。
authへはsession cookieを維持する。sparkDashのBearerは維持し、dns/SillyTavernはクライアントの
Authorizationを配布済みBasic値で必ず上書きする。

PR #310のansible-apply後は追加applyなしで、通常の15分reconcileが`authelia`、`edge`、`hf-downloader`の順に
この3 projectだけを再作成する。autheliaの再作成で既存のsessionは失効する。
hf-downloader再作成では取得中ジョブが中断する。docsと検証ファイルの更新は再作成対象にならない。
apply前に誤ってmergeしても空のBasic値は引用文字列なのでCaddyの起動は妨げない。
Authelia未起動なら12ゲートは502。Autheliaだけ起動済みでBasic値が未配布なら、dnsとSillyTavernは
認証後に不正なBasicとなりバックエンドの認証を通らない。他のsiteの設定・起動には影響しない。
Daguは内部networkではnoneとなるため、backend直通できるcontainerは信頼する。

Gatusのdns TLS probeはDocker aliasでCaddyへ接続し、証明書期限と200/302/403を許容する。
Gatusはtrusted networks外なので通常403だが、TLSとlistenerの監視として有効であり、ログイン成功の保証ではない。
healthchecks-pingはLAN IPのHTTP status siteをredirect追従なしで確認し、2xx/3xx/401/403を許容する。
通常のHTTP→HTTPS redirectはゲート前なので、dead-manのlistener確認という意味は維持する。
内部のAuthelia health・アプリprobeも維持する。
GatusからHomepageへ未ログインGETを送ってもtrusted networksで403となりゲートへ到達しないため、
認証ゲート用endpointは追加しない。監視のためにDocker subnetを信頼したり、認証例外を作ったりしない。
日常はログインと予備パスキーも確認する。

Autheliaの`log.level`は`warn`とする。`info`は未ログイン要求のURLをqueryごと記録し、sparkDashの
WebSocketは`/ws?token=<Bearer>`を使うため、session切れの再接続でtokenが平文で残る。
`warn`でもパスワードの誤り・存在しないユーザー・banは`error`として送信元IP付きで残る。
ゲートが拒否した要求と起動完了の記録は残らないので、調査時だけ一時的に`info`へ戻す。

## session切れの見え方

次はローカルの実imageとChromiumで確認した動作である。

- 開いたままの画面でsessionが切れると、操作は「Failed to fetch」（stashPad等）、「API Error」（Homepage）、
  「No endpoints」（Gatus）のように見える。アプリの障害とは限らないので、まず再読み込みする。
  ログイン画面へ進み、ログイン後に元のURLへ戻る。
- SillyTavernは保存に失敗すると警告を出す。再読み込みせず、別タブでどれかのsiteへログインし直せば
  元のタブでそのまま保存できる。
- 確立済みのWebSocketはsessionが消えても流れ続ける。sparkDashの表示が更新されていても、
  sessionが有効とは限らない。

PWA manifestの制約:

- stashPadは`index.html`の`<link rel="manifest">`に`crossorigin="use-credentials"`がなく、
  ブラウザがcookieなしで取得するためゲートで302となり、consoleにCORSエラーが出る。
  新しい端末へのアプリとしてのインストールは効かない見込みである。直す場所はstashPad本体で、
  ゲートに例外は作らない。導入済みPWAとiOS/Android実機でのログインの戻りは未検証。
- SearXNGも同じエラーが出るが、検索には影響しないので放置してよい。

## ローカル検証と残る確認

`make authelia-config-check`は本番bundleを使わず公式imageで設定をvalidateし、
syntheticなAnsible preflightで正常・旧bundle・storage鍵欠落・不正PEM/UUID・client不一致を確認する。
2026-12-22に実際のCompose/configをダミーsecretと専用network/volumeで起動し、healthy、
パスワードログイン、非rootの書込み、再起動後の固定identifier保持とsession失効を確認した。
Caddyの全設定は旧env相当・新secretなしでもvalidateできた。ローカルTLSでauth site経由のログインを確認し、
当時のCaddy制限の動作を確認した。現在のCaddy制限は送信元subnetに依存せず、上記の公開endpointを許可する。
fixtureはログイン後の`available_methods`に`webauthn`があり、`totp`がないことも検査する。
OIDCは実際の`configuration.yml`でAutheliaを起動し、issuer・署名鍵・clientの一覧と、3 clientのログインを通しで検査する。
one_factorでの認可、同意の記憶、client secret、PKCE、token、`admins`以外の拒否を含む。
設定が読むsecret fileとAnsibleが配るfileの一致も検査し、綴り違いや配布漏れをCIで止める。
2026-12-23に仮想認証器付きのブラウザで、3 clientともパスワードとパスキーのどちらでも
2要素目を求められずに戻り先まで進むことを確認した。
2026-12-22に基盤を本番反映し、固定subjectの登録と実デバイスのパスキー登録・ログインを確認した。
ゲートとOIDCを含む本番への通し適用、週次backupからの復元、本番でのOIDCログインは未検証。

`make caddy-gate-check`は実Caddyfileのsiteを使い、ローカルCAと2つのLAN upstreamだけを差し替える。
実Authelia設定と実Dagu image、記録用ダミーupstreamを一度起動し、adapt後の全16 siteとupstreamの完全一致、
アプリへ届く全経路がtrusted networksとゲートの後にあること、12ゲート、偽装identity、Cookie位置・空header、Basic上書き・空env起動、Bearer、信頼外送信元、ゲート外site、
Daguのbuiltin管理者入りvolumeからnoneへの切替・許可API・遮断API、IdP停止のfail closedを検査する。
SSEの逐次配信とWebSocketのupgrade・text往復はダミーで確認し、実アプリの長時間接続は未検証。
Autheliaの認可は新しいHTTP要求・handshake時に行う。
Docker resource名は`homelab-gate-`で始まり、公開先は127.0.0.1だけで、作成したものだけを後始末する。
image取得時間とCI runnerの負荷を除く所要時間の目安は1分以内。
