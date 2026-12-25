# Hermes Agent 派生イメージ

上流 `v0.23.4` の標準イメージに、固定 commit の Hindsight integration（plugin 2.1.3）と
その依存（`hindsight-client`・`hindsight-embed` 1.4.1）、remote MEDIA の session key と SSH backend の
Move to Project を修正する patch、想起した記憶の注記を「ユーザーについての記録」に
改め、漏れた注記の除去も追随させる patch、設定で有効にした記憶 provider の tool
（`hindsight_create_page`）を呼べるようにする patch、自動想起の打ち切りを 8 秒から
12 秒に延ばす patch を追加する。
標準イメージに gateway とブラウザ用 Webapp bundle が含まれるため、
Bot Screen 用の追加パッケージを含む `-desktop` は使わない。
固定先は `Dockerfile` を正とする。公開タグは上流のリリースタグに派生イメージの
改版番号を付け、今回は `v0.23.4-5` とする。
Compose の本番 digest 更新は別の変更で行う。

Python 3.14 の sealed venv への依存の追加は、Hermes の PM にビルド時だけ任せる。
`provider-environment.py` が provider を PM の workspace member として扱い、
hash 付きの `uv.lock` から `uv sync --frozen` で入れ、PM の stamp を記録する。
provider の `pyproject.toml` は書き換えない。`hindsight-embed` も宣言どおり入るが、
`local_external` では起動しない。ベースの既存パッケージの版が変わればビルドは失敗する。
stamp は provider のファイル全体を含むため、記録した後に provider を変更しない。
最後に上流の `docker.build_agent` で source binding と launcher を再作成する。
運用設定では `plugins.enabled: [memory/hindsight]` も要る。ないと起動時に
`venv: out of sync with uv.lock` の警告が出る（動作と利用可否の表示には影響しない）。
実行時の lazy install は上流では既定で許可されるため、運用設定で
`security.allow_lazy_installs: false` を明示する。

## 依存ロックの再生成

ベースか provider の revision を変えたら、repo root で実行する。ビルドの中で本物の
ベース環境を使って解決するため、ホスト側の Python や uv は使わない。

```bash
docker build --platform linux/amd64 --target lock \
  --output files/services/images/hermes-agent files/services/images/hermes-agent
```

ベースの `uv.lock` を種にして provider の依存だけを足す。既存パッケージの版が
動く解決になった場合と、`uv.lock` が宣言と合わない場合は失敗する。

## ローカル検証

```bash
image=homelab-hermes-agent:v0.23.4-5-test
docker build --platform linux/amd64 --memory 6g --tag "$image" \
  --file files/services/images/hermes-agent/Dockerfile files/services/images/hermes-agent
docker run --rm --init --platform linux/amd64 --memory 6g --network none --entrypoint hermes "$image" --version
docker run --rm --init --platform linux/amd64 --memory 6g --network none --entrypoint hermes "$image" webapp --help
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-image-fixture.py
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-remote-media-fixture.py
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-workspace-move-fixture.py
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-memory-context-fixture.py
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-memory-tool-routing-fixture.py
docker run --rm --init -i --platform linux/amd64 --memory 6g --network none --entrypoint python "$image" - < scripts/tests/hermes-prefetch-timeout-fixture.py
docker image inspect --platform linux/amd64 "$image" --format '{{.Id}} {{.Size}}'
```

PR の validate ジョブもイメージをローカルに load して同じ検査を行う。
fixture は provider の import と `register()`、PM の stamp と利用可否の表示、Webapp の HTML/JS bundle、
patch の引数と呼び出しを検査する。MEDIA fixture はネットワークを使わず、
session context 消去後の配送、context の優先、配送制限の維持を検査する。
workspace fixture は、gateway に存在しない絶対パスを SSH backend の session が
保持して次の turn の cwd 検査を通ることと、local backend で存在確認が残ることを検査する。
memory-context fixture は、想起結果を包む注記が新しい文言であること、旧文言が残らないこと、
空入力で空文字を返すこと、`sanitize_context` が新旧の注記（fence なしの漏れを含む）を除去することを検査する。
memory-tool-routing fixture は、provider の初期化で増えた tool を呼び出せること、消えた tool が残らないこと、
core の tool 名を奪わないこと、同じ名前は先に登録した provider が持つこと、`page_create_tool` の有無が
`hindsight_create_page` の振り分けに反映されることを検査する。
prefetch-timeout fixture は、既定の設定で 9 秒かかる想起の結果が捨てられずに返ることと、
短い打ち切り時間を渡すと遅い provider を打ち切って空文字を返すことを検査する。
Hindsight API への実接続、ブラウザでの認証・WebSocket・画面操作はこの検査に含まない。

上流と派生イメージの両方で、`hermes webapp --help` は pnpm がない旨の警告を
出すが、help の表示は成功する。派生イメージの gateway が同梱 HTML と JavaScript を
loopback で配信することも確認した。

追加の `uv pip check` では、固定ベース自体に `browser-harness` が要求する
`pillow==12.3.0` と、導入済み `13.0.0` の不一致があることを確認した。
派生イメージでも同じ不一致が残る。上流依存を維持するため、ここでは変更しない。
ブラウザ harness の実動作への影響は未検証。

## Webapp 内の terminal

固定先の `hermes_cli/web_server_surface.py` は Webapp の `host_terminal` を
定数 `True` にしており、設定で止めるスイッチは確認できない。
手動 terminal は Runner の SSH backend と独立してコンテナ内の shell を起動する。
このイメージでは上流の動作を維持する。
代替策は Caddy で `/api/host-terminal` の WebSocket upgrade を拒否するか、
上流の surface policy に無効化設定を追加すること。Caddy の拒否だけでは
backend 直アクセスを止められないため、Agent の公開ポートの送信元制限も必要になる。
これらの代替策の実動作は未検証。
