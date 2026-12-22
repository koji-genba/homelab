# Docker Compose projectの構成

各directoryは独立してdeployできるprojectである。全projectが外部の`homelab_frontend` networkに参加する。
定義は13 projects / 14 services（searxngだけ2 services）である。起動順は
`edge dns authelia samba stashpad-prod stashpad-staging sillytavern open-webui searxng sparkdash hf-downloader homepage monitoring`、停止は逆順。
[Homepage](../../../docs/operations/homepage.md)は静的YAMLによるサービスリンク集である。
設定6ファイル（YAML 4件、`custom.css`、`custom.js`）をread-only bindし、logsと生成ファイルはtmpfsに置く。Docker socketは渡さない。
[sparkDash](../../../docs/operations/sparkdash.md)は専用named volumeでconfigを保持するremote monitorで、
初回はimageからuid/gid 10001とmode 0700を引き継ぐ。自動backupは構築せず、VM外の暗号化backupも必須とせず、volume喪失時は再deployとUIでの2台の再登録で復旧する。

[hf-downloader](../../../docs/operations/hf-downloader.md)はDagu + `hf download`の取得キューである。
既存`AI_MOUNT_PATH`の`models/huggingface/`と`datasets/huggingface/`へ`10002:10002`で書く。
モデル・データセット本体は再取得可能で、ai共有は既存どおりsnapshot対象外とする。
Daguの旧管理者データ・実行履歴・ログ・キュー・HF_HOME・ロックはApps VMローカルの`dagu-state` named volume（`/var/lib/dagu`）に置き、
backupせず喪失を許容する。Daguは`auth.mode: none`と外側のAutheliaゲートを使う。喪失時は再deploy後に必要な取得を再投入する。
`/setup`による管理者作成は不要で、既存volumeの管理者データも認証には使わない。
2026-10-27に本番反映し、2026-10-28の受け入れ結果は同運用手順に記録した。

Sambaは [Hermes共有](../../../docs/operations/hermes-share.md) の宣言も持つ（repo実装、実機反映は未実施）。
`HERMES_SHARE_MOUNT_PATH` を `/mnt/hermes` へbindし、`[hermes]` と Homepage のカードを追加する。
AppsではSambaのみが利用する。先にpve1のai export絞り込みと共有作成、Agent/Runner apply、
Apps reconcile pauseとbranch applyを行い、merge後に再開する。env変更で全projectが再作成される。

Sambaは既存共有に加えて[scratch](../../../docs/operations/scratch-storage.md)を公開する宣言を持つ。
`SCRATCH_MOUNT_PATH`を`/mnt/scratch`へbindし、他containerには渡さない。
2026-11-05に反映済み。Sambaのhealthy、rw bind、`testparm -s`の`[scratch]`、
匿名一覧の拒否、Windowsからの作成・読み取り・削除を確認した。消えてもよい作業用でsnapshot/backupは無い。
残る確認事項は同運用手順を参照する。

HTTP(S)のentry pointはedge projectだけで、DNSとSMBは必要なhost portだけを公開する。
内部名はApps VMのtailnet IPへ解決される（[ADR-0007](../../../docs/adr/0007-apps-vm-tailnet-dns.md)）。
host portを公開するprojectは、LAN側の`*_BIND_IP`に加えて`${APPS_TAILNET_IP}`にもbindする。
LAN側だけだとtailnet clientから届かない。新しいFQDNは
`files/infrastructure/ansible/apps/roles/secrets/templates/AdGuardHome.yaml.j2`の`rewrites`へ
`{{ web_ip }}`で追加し、`scripts/tests/adguard-config-fixture.sh`の`service_names`も更新する。Ansible roleが共有
networkを確認・作成し、project起動前にNFS mount guardを成功させる。Composeには意図的にrestart policyを設定しない。
systemdの`homelab-apps.service`を唯一の起動主体とすることで、Dockerがboot時に未検証のlocal directoryを
bind mountして復旧することを防ぐ。

`homelab-compose-up all`は、各projectの`compose up`が失敗しても後続を試し、失敗したproject名を
標準エラーに出力して最終的に非0で終了する。cutover・mount guard・共有networkの確認と、各projectの
設定・digestの検証に失敗した場合はその場で中断する。起動時の自動再試行と上限到達後の復旧は
[アプリケーションのライフサイクル](../../../docs/operations/application-lifecycle.md#起動時に一部のprojectが失敗したとき)を参照する。

`SECRETS_DIR`はAnsible secrets roleが生成したfileを指す。このtreeに平文の値を置かない。各projectの
literalな`image:`がimageのsource of truthであり、Dependabotはproject単位のupdateを作成できる。
cutover前に限りtagを許可する。lifecycle helperは`docker compose config --images`を実行し、application
gate有効時は全serviceが完全な`repo@sha256:<64 hex chars>`参照であることを要求する。

[Authelia](../../../docs/operations/authelia.md)はログイン基盤で、12のブラウザsiteにCookieSessionゲートを付ける。
全ゲートにtrusted networks制限を付ける。auth・Open WebUI・Hermes・mcp-searxngはゲート外とする。
auth以外はアプリへ渡す`authelia_session`だけを除去し、アプリCookieを維持する（dnsだけはCookieを全部除く）。
非秘密の設定はGitからread-only bindし、users・鍵はAnsibleで配る。SQLiteはAnsible管理のexternal named volumeに置き、
Ansibleが10003:10003 / 0700へ初期化する。`down -v`では削除されず、未作成なら起動は失敗する。sessionはメモリ内なので、再起動するとログインし直す。
Open WebUI・Proxmox・HermesはOIDC clientとしてログインに使う（[client一覧](../../../docs/operations/authelia.md#oidc-client)）。
Open WebUIはclient secretを`${SECRETS_DIR}/open-webui.env`から読む。
AdGuardとSillyTavernは内蔵Basic認証を残し、ゲート通過後にCaddyがBasicを注入する。sparkDashのBearerはそのまま維持する。
配布済みedge.envをenv_fileで読むためComposeのenvironment追加は不要。
旧`GATUS_BASIC_AUTH_*`は残したまま参照せず、空のBasic注入envでもCaddy設定は有効である。
基盤PR #310のansible-apply後にゲートをmergeする。追加applyは不要で、reconcileの再作成対象は
`authelia`・`edge`・`hf-downloader`だけとなる。
SillyTavernの単一ユーザーデータは維持する。
Caddyのauth siteはtrusted以外の送信元にはOIDC公開endpointだけを許可する。同じnetworkからAutheliaへの直接到達は防がず、
その経路でもログインは必要である。edgeに追加の必須envはない。
`make authelia-config-check`はダミーsecretで公式validate、ログイン後の登録手段、3つのOIDC clientのログインを検査する。
`make caddy-gate-check`は実Caddyfileと実Authelia・Daguで認証境界、Cookie、allow-list、
WebSocket/SSE、停止時の遮断、全siteのupstreamとゲート有無の完全一致を検査する。

## projectの追加

全体手順は[アプリケーションのライフサイクル](../../../docs/operations/application-lifecycle.md#新しいcompose-projectの追加)を
参照する。

- Caddy siteを追加するときは`caddy-gate-check.py`のsiteとupstreamの表（`GATED`/`UNGATED`）も更新し、
  認証方式とtrusted networks制限をreviewする。一覧の漏れはCIで失敗する。
- 新しいdirectoryの`compose.yaml`を追加し、[Compose roleのtasks](../../infrastructure/ansible/apps/roles/compose/tasks/main.yml)のdigest gate一覧へ追加する。
- 同roleの[起動](../../infrastructure/ansible/apps/roles/compose/templates/homelab-compose-up.sh.j2)、[停止](../../infrastructure/ansible/apps/roles/compose/templates/homelab-compose-down.sh.j2)、[rollback](../../infrastructure/ansible/apps/roles/compose/templates/homelab-rollback-app.sh.j2)、[dead-man](../../infrastructure/ansible/apps/roles/compose/templates/healthchecks-ping.sh.j2)、[reconcile](../../infrastructure/ansible/apps/roles/compose/templates/homelab-app-reconcile.sh.j2)のproject一覧を更新する。reconcileはpath判定と`.env.example`変更時の全project一覧を持つ。
- 管理端末側の[rollback allow-list](../../../scripts/rollback-app.sh)と[Dependabot](../../../.github/dependabot.yml)のdirectoryを更新する。
- secretが必要なら[secrets role](../../infrastructure/ansible/apps/roles/secrets/tasks/main.yml)、[key inventory](../../infrastructure/secrets/runtime.yaml.example)、暗号化bundleを更新する。envが必要なら[compose.env template](../../infrastructure/ansible/apps/roles/compose/templates/compose.env.j2)と[.env.example](.env.example)を更新し、検証用の[compose-config.sh](../../../scripts/compose-config.sh)にもsecret/envを用意する。
- 新しいFQDNのAdGuard rewriteと[DNS fixture](../../../scripts/tests/adguard-config-fixture.sh)を更新する。NFSが必要なら[group_vars](../../infrastructure/ansible/apps/group_vars/apps.yml)のmount / marker宣言も更新する。

初回追加はApps VMのcheckoutを更新した後、管理端末の最新checkoutから`make ansible-apply`を実行する。
Compose roleのGit taskは`update: false`で、Ansible自体は既存checkoutを進めない。
secret / AdGuard設定 / `compose.env`の変更を検出すると、cutover有効時に全13 projectsをforce-recreateする。

## image更新と管理用wrapper

stagingは定期実行の`stashpad-staging-image` workflowが更新する。publicな
`ghcr.io/koji-genba/stashpad:edge`のmanifest digestを解決し、変更するのは
`stashpad-staging/compose.yaml`だけである。productionはこのworkflowから編集せず、review済みcommitで
promotionする。workflowは書込可能なdeploy key（main限定environment `stashpad-staging-bot`のsecret）でSSH
pushする。main保護のrulesetを付けるときは`--allow-deploy-key-bypass`でDeployKeyだけをbypassに加える。
手順は[Hermes Agent運用](../../../docs/operations/hermes-agent.md#homelab-の-github-actions-による-main-更新)。

管理用Make wrapperは、version固定toolbox内でTerraform、Ansible、SOPS、age、linterを実行する。
repositoryをhost UID/GIDとしてmountし、`SSH_AUTH_SOCK`が設定されている場合だけSSH agentを渡す。
`AGE_IDENTITY_FILE`が指定された場合だけ、復旧したage identityを
`/run/secrets/age-identity`へread-onlyでmountする。state-backup worktree用にcontainerの`/tmp`は書込み可能
なままにする。wrapperはhost credential helperをmountしないため、HTTPSによるstate-backup pushはサポートしない。
SSH origin/push URLを設定してoptional agentを使う。credentialを丸ごとtoolboxやApps VMへmountしない。
