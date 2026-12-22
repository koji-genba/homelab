# Authelia運用

- 状態: 基盤をrepoに実装。本番反映と実デバイスのパスキー登録は未検証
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
sessionとstorage鍵は`AUTHELIA_*_FILE`で読む。OIDC鍵・digestも配布済みのfileを
`{{ secret "/run/secrets/authelia/oidc-jwks.pem" | mindent 10 "|" | msquote }}`などのtemplate filterで読む。
providerはclient未定義でのvalidate失敗を避けるため、未設定とする。

CaddyはLAN/tailnetの既存trusted networksから全pathを許可する。
それ以外の送信元にはCaddy経由でdiscovery 2種、`/jwks.json`、`/api/oidc/token`、`/api/oidc/userinfo`、
`/api/oidc/introspection`、`/api/oidc/revocation`だけを許可し、それ以外は403にする。
OIDCが無効な現在はdiscovery等が404、`/jwks.json`等がSPAのHTMLを返す場合があり、OIDC応答は利用できない。
これはCaddy経由の制限であり、同じ`homelab_frontend`のcontainerから`authelia:9091`への直接到達は防がない。
直接接続でもログインは必要である。OIDCの公開endpointでは、discovery/JWKSは公開情報、token等はclient認証やtokenの検証を使う。
edgeに追加の必須envはない。

## 初回反映

以下の本番手順は未検証。apply、VM操作、rollbackには明示承認が必要。
既存サイトのゲートは未設定で、従来の認証方式を維持する。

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
   詳細は[SearXNGの初回反映](searxng.md#初回反映)も参照する。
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
| `authelia.oidc_clients.open_webui.secret` | `openssl rand -hex 32`。Appsの`open-webui.env`へ配るが、現在はmountしていない |
| `authelia.oidc_clients.open_webui.secret_hash` | 上の平文を同版CLIの`crypto hash generate pbkdf2 --variant sha512`へ対話入力したdigest |
| `authelia.oidc_clients.proxmox.secret` / `secret_hash` | 同様に独立生成。平文は定義・検証だけ。digestはAutheliaへ配る |
| `authelia.oidc_clients.hermes.secret` / `secret_hash` | 同様に独立生成。平文は定義・検証だけ。digestはAutheliaへ配る |
| `adguard.password` | 既存`adguard.username`のパスワード。`adguard.password_hash`と必ず同じパスワードにする |

AdGuardは既存inventoryにbcrypt hashしかなく、そこから平文を復元できない。
運用者が既存パスワードを確認し、確認できなければ新しい同一パスワードから平文とbcryptを更新する。
管理端末の既存libcryptを用いてbcryptとの一致を配布前に検証する。Pythonのbcrypt/passlibやhtpasswdは不要である。
Caddyへ配る`ADGUARD_BASIC_AUTH`は`username:password`のBase64で、秘密として扱う。
CaddyのAuthorizationへの注入は未設定である。SillyTavernも既存のusername/passwordから
`SILLYTAVERN_BASIC_AUTH`を作ってedge.envへ配布する。両アプリのusernameに`:`がある場合は拒否する。

Proxmoxはpve1 root、Hermesはagent rootが配布先である。Appsへ不要な平文を置かず、
それぞれのOIDC有効化時に既存の専用secret配布経路に接続する。Apps基盤のsecretは配布済みなので、
gate・Open WebUI設定はComposeのreconcileで反映できる。

## パスキー登録

以下の実デバイス操作は未検証。信頼した端末から
`https://auth.kojigenba-srv.com/settings/two-factor-authentication`を直接開き、パスワードでログインして登録する。
4.39.28はtwo_factor policyがないと登録手段を返さないため、DNS/siteのない未使用名にtwo_factorルールを置く。
TOTPは無効にする。authのトップを直接開いてログインすると2要素目の画面で止まるが、one_factorのゲートには影響しない。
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

初回・DB再作成後に行う。以下はローカルのダミーDBで確認したCLIを使うが、本番手順は未検証。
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
pairwise等でsectorを変える場合は、このUUIDだけで同一subを保証できない。OIDC有効化時に既存アカウントとの対応を確認する。

## パスワード変更・復旧

パスワード変更は管理端末で新しいargon2id hashを作り、SOPSの`authelia.admin.password_hash`を更新して
Ansibleを適用する。users fileを直接編集しない。全project再作成とsession失効が起きるので利用の少ない時間に行う。
パスキーを失っても、このパスワードで入り直して再登録する。UIのpassword reset/changeは使えない。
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

既存サイトのゲートは未設定のため、既存のログインを利用できる。
ゲートを有効にしたサイトはAuthelia停止時にfail closedとなる。
SSH、ProxmoxのLAN IP `https://192.168.10.11:8006/`と`root@pam`、Terraform API tokenはIdPへ依存させない。
AdGuardは内蔵usersを残し、ElastiFlowはLANの`:5601`経路を残す。

SSHまたはProxmox consoleで`homelab-compose-up authelia` / `edge`とjournal・container logを確認する。
Caddyが停止するとauthの画面も使えない。必要ならreconcileをpauseし、既知のcommitへedgeだけを
[rollback](application-lifecycle.md)する。DBやsecretはrollbackされない。
ゲートを外す場合も既知のCaddy設定へ戻し、任意のhost portを外部へ公開しない。これらの障害対応は本番で未検証。

Gatusは内部のhealthを監視し、ログイン・パスキー・外側のTLSの成功までは検査しない。
日常はログインと予備パスキーも確認する。

## ローカル検証と残る確認

`make authelia-config-check`は本番bundleを使わず公式imageで設定をvalidateし、
syntheticなAnsible preflightで正常・旧bundle・storage鍵欠落・不正PEM/UUID・client不一致を確認する。
2026-12-22に実際のCompose/configをダミーsecretと専用network/volumeで起動し、healthy、
パスワードログイン、非rootの書込み、再起動後の固定identifier保持とsession失効を確認した。
Caddyの全設定は旧env相当・新secretなしでもvalidateできた。ローカルTLSでauth site経由のログインを確認し、
当時のCaddy制限の動作を確認した。現在のCaddy制限は送信元subnetに依存せず、上記の公開endpointを許可する。
fixtureはログイン後の`available_methods`に`webauthn`があり、`totp`がないことも検査する。
本番への通し適用、パスキー実デバイス登録、週次backupからの復元、各clientのOIDCは未検証。

