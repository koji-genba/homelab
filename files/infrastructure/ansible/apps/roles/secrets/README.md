# 実行時secret

実行時secretの構造・編集・配置手順は[中央README](../../../../secrets/README.md)を参照する。
配置の実装はこのroleの[tasks/main.yml](tasks/main.yml)にある。

任意の`hf_downloader.token`はuid/gid `10002:10002`、mode `0400`の
`/etc/homelab/secrets/hf-downloader/hf-token`へ配置する。directoryは同じ所有者で`0500`とする。
keyを省略した場合も空fileを配置し、配置変更を`secrets_runtime_changed`へ含める。
既存bundleへの追加は[中央READMEの任意token手順](../../../../secrets/README.md#任意のhugging-face-token)に従う。
追加時も全13 projectsが再作成される。

Autheliaの検証は[validate.yml](tasks/validate.yml)をsiteのpre_tasksから実行する。
管理端末で復号・形式確認・RSA PEM検証・OIDC clientの平文/digest照合を終えるまで、
サービス停止やhost設定、fileの配布へ進まない。role単独での実行時も同じ検証を使う。

`/etc/homelab/secrets/authelia`は10003:10003 / 0500、配下のfileは0400。
`session-secret`、`storage-encryption-key`、`users.yml`に加え、OIDC用の`oidc-hmac-secret`、
`oidc-jwks.pem`、`oidc-subject`、3 clientの`*-client-secret-hash`も配る。
後段の設定ではtemplate filterの`secret`関数で読み、値をGitへ展開しない。
OIDC providerは未設定である。

Open WebUI用の平文secretはroot / 0600の`open-webui.env`へ配るが、Composeではまだ使っていない。
Caddyの`edge.env`には`ADGUARD_BASIC_AUTH`と`SILLYTAVERN_BASIC_AUTH`を配るが、注入は未設定である。
既存inventoryのAdGuard credentialはhashだけなので、`adguard.password`を追加した。
既存usernameの同じパスワードとbcryptを使う。両アプリのusernameに`:`がある場合は拒否する。管理端末のlibcryptでbcryptとの一致を検証する。
Proxmox/Hermesの平文client secretは定義・検証だけとし、利用先のpve1/agent rootでOIDC有効化時に配布を追加する。
値の形式・生成方法・復旧手順は[Authelia運用](../../../../../../docs/operations/authelia.md)を参照する。
