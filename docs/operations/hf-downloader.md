# HF downloader運用

- 状態: 2026-10-27に本番反映、2026-10-28にNFSへの取得・権限・token使用を確認。ローカルではbrowser・queue・重み取得・停止/再投入も検証済み。本番での未検証項目は受け入れ確認に記録
- 対象: `hf-downloader` Compose project（`https://hf-downloader.kojigenba-srv.com`）
- 関連: [アプリ更新・promotion・rollback](application-lifecycle.md)、[NFS export契約](nfs-export.md)、
  [DGX Sparkストレージ運用](dgx-storage.md)

ブラウザのDagu UIからmodel / datasetをEnqueueし、AI共有へ1件ずつ取得する。

## 構成

```text
browser -> Caddy (TLS, trusted networks + Autheliaゲート)
        -> hf-downloader:8080 (Dagu UI / auth.mode: none)
Dagu scheduler -> hf-download queue (max_concurrency=1)
               -> Python helper -> ローカルflock -> hf download --local-dir
named volume: /var/lib/dagu (旧builtin管理者データ・履歴・ログ・キュー・HF_HOME・lock)
NFS server: 192.168.10.11:/mnt/tank-gen3/data/ai
NFS ai: /srv/homelab/nfs/ai -> /data/ai (ro、marker確認)
  models   -> /data/ai/models   (rw)
  datasets -> /data/ai/datasets (rw)
```

Host portは公開しない。実行UID/GIDは`10002:10002`、capabilityなし、rootfsはread-only。
volumeはimageから`10002:10002 0700`を引き継ぐ。DAG・設定・helperはcheckoutからread-only bindする。
共通DAG設定もcheckoutの`base.yaml`を`/etc/dagu/base.yaml`へread-only bindする。
Daguは`2.22.4`、huggingface_hubは`2.8.0`（hf-xet `1.8.2`）。image tagは`2.22.4-hf2.8.0`。
2026-12-24にCIで公開し、認証なしでのmanifest取得とdigest指定pullを確認してから、Composeのdigestを固定した。
2026-12-25に本番へ反映し、起動と新規取得を確認した。確認済みの範囲は後述の「hub 2.8.0の検証」を参照する。
Dagu coordinator、terminal、git sync、Cloud report / remote accessは無効。
`permissions.write_dags: false`でUIからDAGを変更できない。healthは`/api/v1/health`。
`public_url: https://hf-downloader.kojigenba-srv.com`でCaddy越しの公開originを指定する。
`auth.mode: none`でDagu内蔵ログインを無効にし、外側のゲートを必須とする。
既存volumeのbuiltin管理者データは残すが使わない。`/setup`での管理者作成は不要。
v2.22.4はIPと単一ラベル名を既定許可するため、内部health用の`127.0.0.1`・`hf-downloader`を`allowed_hosts`へ追加する必要はない。

## 登録・確認・停止・再実行

1. Autheliaにログインする。Dagu自身のsetup・loginは使わない。
2. ゲート通過後、`hf-download` DAGの起動フォームで**Enqueue**を選ぶ。Run IDは空欄のまま自動生成する。
3. 次のパラメータを入力しEnqueueする。パラメータを変えて何件でも追加できる。
4. queue画面でrunningが1件、残りがqueuedになることを確認する。run詳細の`download` stepでログを見る。
5. 実行中runはStopで停止する。待機中runの取り消しはDequeueを使う。
6. 失敗・停止runは**DAG全体のRetry**を使う。同じRun IDで再度queueへ入る。
   パラメータを変えたいときは新しくEnqueueする。

上記のbrowser操作は試験用Caddy越しのheadless Chromiumで確認済み。本番での確認範囲は下の受け入れ結果を参照する。

| パラメータ | 既定値 | 意味 |
| --- | --- | --- |
| `repo_id` | 必須 | `namespace/name`。各部分1〜96文字。英数字・`_`・`-`・`.`のみ。`--`、`..`、先頭末尾の`-`/`.`、末尾`.git`は禁止 |
| `repo_type` | `model` | `model` / `dataset` |
| `revision` | `main` | branch / tag / commit / `refs/pr/N`。空欄もmain。128文字以内、英数字・`_`・`.`・`/`・`-`。先頭`-`、`--`、`..`、`//`、先頭末尾`/`は禁止。`--`を含むbranchはcommit SHAを指定 |
| `include` | 空 | カンマ区切りの取得glob。例`*.json,*.safetensors` |
| `exclude` | 空 | カンマ区切りの除外glob |
| `max_workers` | `1` | 1〜4。1ジョブ内の並列取得数。HDD向けには1を維持 |

`repo_id` と `revision` は前後の空白を無視する。

globは前後の空白を除去する。各256文字、32件、入力全体4096文字まで。
先頭`-`/`/`、`..` segment、制御文字、空の要素は禁止。保存ルートや実行ファイルはUIで指定できない。

例:

- GGUF: `repo_id=unsloth/Qwen3-8B-GGUF`、`include=*Q4_K_M*`。量子化名がファイル直下でも
  subdirectory名でも一致する。大きいrepoは更新時にCLIの`--dry-run`で対象を先に確認する。
- dataset: `repo_id=lhoestq/demo1`、`repo_type=dataset`、`include=*.csv`。
- revision指定: `repo_id=org/repo`、`revision=refs/pr/42`なら
  `models/huggingface/org/repo@refs--pr--42/`に保存する。

## 進捗ログ

`download` stepのstdoutへ、開始時・30秒ごと・hf終了時に1行出す。成功時の最終行は100%になる。

```text
Progress: 412.6 / 1503.2 GB (27.4%)  files 38/131  now 108 MB/s  avg 96 MB/s  ETA 3h09m  current model-00039-of-00131.safetensors
```

取得量は対象の完了fileと取得中の`.incomplete`のサイズ。合計とfile件数は指定revisionの一覧に
include / excludeを適用したもの。対象外の既存fileは含まない。GBは10億bytes、MB/sは100万bytes/秒。
`files`は完了件数、`now`は前回表示からの速度、`avg`は今回の開始からの平均で、開始時の既存分を除く。
`ETA`は残量÷直近速度（速度0・不明なら`--`）、`current`は分かる範囲の取得中file名。
並列取得ではそのうち1件だけを表示する。再投入時は完了済みfileを最初から数える。
更新対象の古いfileは、取得が始まるまでは完了済みと区別できず、新しいサイズを上限に数える。取得中は`.incomplete`だけを数え、
完了件数から外す。このため取得開始時に量と割合が一度下がり、`avg`はその分だけ低く（0のままのことも）出る。
一覧取得が失敗してもhfを続行し、警告1行と、合計・割合なしの新規取得量／速度を出す。
この場合、対象を特定できない既存fileは量にも含めない。進捗処理の失敗も警告だけで取得を続ける。
保存先サイズからの推定なので、通信量そのものや厳密な残り時間ではない。
試験時だけcontainer環境変数`HFDL_PROGRESS_INTERVAL`で秒数を変えられる。UIのparamsでは指定できず、
本番Composeは既定30秒のまま。

## Startを使わない理由と排他

Startはqueueを通らないため、ブラウザ経由では403になる。CaddyはGET系の閲覧と、SSE購読更新・Enqueue・
停止・Dequeue・runのRetryだけをDaguへ直接通す。start-sync、任意spec実行/Enqueue、edit-retry、
reschedule等の更新API、`/mcp`、terminal、`/api/v1`以外のAPIも拒否する。

v2.22.4ではDAG全体Retryとステップ単位Retryが同じURLを使う。CaddyはJSON本文を検査しないため、
ステップ単位Retryも通る。Enqueue時のqueueなどの上書きもDaguへ渡る。これらの操作は名前付きqueueの
順番や同時実行枠を迂回し得るため、通常はEnqueueの既定queueとDAG全体Retryを使う。

helperはvolume内の共通flockを取得し、`hf`終了まで保持する。ステップ単位Retryやqueue上書き、
backendへの直接Startがあっても、`Waiting for download lock`で待ち、hfが2本同時に走ることはない。
Daguの表示上はlock待ちのrunもrunningになり得る。lockの取得順はqueueの投入順を保証しない。
上流更新時はUI clientとserver routeの両方を確認する。

## 保存先・権限・token

modelは`models/huggingface/<namespace>/<name>/`、datasetは`datasets/huggingface/<namespace>/<name>/`。
main以外は`<name>@<revision>`に分離し、revision内の`/`は`--`へ置き換える。
markerが`ai`で、aiルートと対象subtreeが別mountとして見え、filesystemがnfs/nfs4でなければ開始しない。
`create_host_path: false`でmodels / datasetsが無い場合の自動作成を禁止する。
Linux Docker（DinD）で欠落pathの作成拒否を確認済み。Docker Desktopでは欠落pathが自動作成されたため、
Desktopだけではこの契約を検証できない。
保存先のsymlinkとルート外への逸脱も拒否する。

helperは共通lockを持ったまま、hf起動前と子プロセス回収後（成功・失敗・停止）に、
その保存先の`.cache/huggingface/download/`配下の通常file `*.incomplete`だけを削除する。
symlinkはたどらず、`.metadata`・`.lock`や他の保存先は触らない。削除件数とbytesを1行でログへ出し、
削除できなかった場合は警告だけで取得を継続する。directoryが無ければ何もしない。

hf子プロセスだけumask `0000`。新規directoryは0777、fileは0666、所有者は10002:10002となる。
既存fileのmodeを一括変更しない。HF_HOME（xet cache含む）はローカルvolumeへ置き、NFSには
local-dir本体とその`.cache/huggingface/`だけを書く。helperはargvと保存先をログに出す。

HF tokenは技術的には任意だが、gated modelの取得と匿名より高いrate limitのため、この環境では設定する。
運用者が暗号化runtime bundleへ`hf_downloader.token`（read権限のtoken）を追加し、通常のsecret更新手順を使う。
gated modelは、tokenのアカウントでHugging Face上の利用条件に同意しておく。
Ansibleが`/etc/homelab/secrets/hf-downloader/hf-token`（10002:10002、0400）を作る。
directoryは10002:10002、0500で、directory全体をro bindする。bundleに値が無ければ空fileになる。
空fileなら匿名取得する。tokenをDaguのparams・argv・ログへ入力しない。
`HF_TOKEN_PATH`で読むためtokenの値を環境変数へ展開しない。bundle追加を含むsecret変更は
**全projectを再作成する**ので、実行中ジョブを終えてから行う。

## 初回反映（2026-10-27実施）

1. imageだけのPRを作る。Dockerfile、requirements、公開workflow、Dependabot設定を含める。
   PRのbuild成功を確認してmergeし、GHCRへの公開とjob summaryの実在するdigestを確認する。
   認証情報を持たない別環境で`docker pull ghcr.io/koji-genba/dagu-hf@<確認したdigest>`を実行し、
   匿名pullが成功することを確認する（2026-10-27の初回公開で、認証なしのmanifest取得とdigest指定のpullを確認済み。
   GHCRはpublicで作成された）。privateならGitHubのpackage設定で
   `ghcr.io/koji-genba/dagu-hf`をpublicにする。repoにはvisibilityを設定する仕組みが無い。
2. 別のCompose/連携PRにそのdigestを反映する。tagだけの参照のままではmergeしない。
3. Compose PRをmergeし、reconcileでApps VMのcheckoutを進める。
4. bundleへ`hf_downloader.token`を追加済みであることを確認し、運用者の承認を得て通常の`make ansible-apply`を行い、
   新projectのhelper、token directory、AdGuardの`@@||hf.co^`、
   DNS等を反映する。全projectが再作成され、実行中の取得も停止する。
5. Autheliaゲートを前提に下の受け入れ確認を行う。先行する監視設定は起動までdownになり得る。
   以下の初回反映記録はbuiltin認証時代の結果であり、現在は`/setup`を使わない。

2026-10-27の反映記録:

- PR #145をmergeし、CIが`ghcr.io/koji-genba/dagu-hf:2.22.4-hf2.3.0`を公開。GHCRは最初からpublicで、
  認証なしのmanifest取得・digest指定pullを確認後、PR #146でdigestを固定してmergeした。
- Apps VMのreconcileでdns / edge / homepage / monitoringを再作成し、すべてsuccess。
  続く`make ansible-apply`はfailed=0。AdGuard・secretの変更で全projectを再作成し、
  hf-downloaderのhealthy、Git宣言とdigest一致、token fileの10002:10002 / 0400・非空を確認した。
- 手順に無かった`/setup`の`host ... is not allowed`が発生した。v2.22.4のbuiltin認証は
  `POST /api/v1/auth/setup`だけでHostを検査する。PR #155で`public_url`を設定し、
  reconcileでhf-downloaderだけを再作成して解消、管理者を作成した。
- Caddy経由（LAN IP指定）でhealth 200、未認証API 401、直接Start・start-sync・`/mcp` 403、
  `/setup` 200を確認。AdGuardで`*.hf.co`（Xet・LFS・CDN）の名前解決も確認した。

## 更新

Dagu / huggingface_hubを上げるときもimage PRとdigest反映PRを分ける。
[image README](../../files/services/images/dagu-hf/README.md)の手順で同じUbuntu/Python版のcontainer内で
推移依存のwheel hashを再生成する。Dagu baseはtagだけでなくregistryから取得したdigestも更新する。
Dockerfile label、workflow tag、本書の版を揃える。

2026-11-01のhub 2.3.0 → 2.4.0確認（[release](https://github.com/huggingface/huggingface_hub/releases/tag/v2.4.0)、
[tag間差分](https://github.com/huggingface/huggingface_hub/compare/v2.3.0...v2.4.0)）:

- `hf download`の`--repo-type`・`--revision`・`--include`・`--exclude`・`--local-dir`・`--max-workers`・`--`終端と終了コード処理は変更なし。
  `list_repo_tree`と`utils.filter_repo_objects`を使用でき、snapshotと同じglobを適用できる。
- local-dirの`.cache/huggingface/`、metadataの再利用、一時fileの命名・rename・例外時削除は変更なし。
  一時fileは`<metadata名のSHA1のURL-safe Base64>.<etag>.<uuid8>.incomplete`（subdirectoryは保持）。
  形式が変わっても取得量には数えるが、対応づけできないfileは`current`のファイル名が出なくなる。
- `HF_TOKEN_PATH`・`HF_HUB_DISABLE_IMPLICIT_TOKEN`・`HF_HUB_DISABLE_TELEMETRY`・`HF_HUB_DISABLE_PROGRESS_BARS`は変更なし。
  `HF_HUB_DISABLE_UPDATE_CHECK=1`は従来の更新通知に加え、extensionの更新確認・通知も抑止する。
  cache参照時のpath traversal検証とcache verifyでlocal-dir metadataを除外する修正は、通常の取得手順を変えない。
- lock再生成でhf-xetは1.7.0 → 1.8.0、filelockは4.2.4 → 4.2.6。他の依存版は同じ。
  [hf-xet 1.7.1](https://github.com/huggingface/xet-core/releases/tag/v1.7.1)はdownload group構築失敗後のsession破損等を修正。
  [1.8.0](https://github.com/huggingface/xet-core/releases/tag/v1.8.0)は既知fileサイズを超える再構成要求と、
  書き込み失敗時に未完成fileを公開する問題を修正（明示的close成功時だけrenameし、drop時はabort）。
  S3直接uploadは実験的追加で、このdownload用途には使わない。
  [Xet差分](https://github.com/huggingface/xet-core/compare/v1.7.0...v1.8.0)の並列permit共有変更は複数requestのupload用で、
  downloaderの`max_workers`やdownload側の既定並列度を変える差分は見当たらなかった。

2026-12-24のhub 2.4.0 → 2.8.0確認（[2.5.0](https://github.com/huggingface/huggingface_hub/releases/tag/v2.5.0)・
[2.6.0](https://github.com/huggingface/huggingface_hub/releases/tag/v2.6.0)・
[2.7.0](https://github.com/huggingface/huggingface_hub/releases/tag/v2.7.0)・
[2.8.0](https://github.com/huggingface/huggingface_hub/releases/tag/v2.8.0)と、両版のインストール済みsourceの比較）。
#264の2.5.0は2.4.0のtagを上書きして公開されたが、Composeには固定していない:

- `hf download`の実装（`cli/download.py`）と`list_repo_tree`は同一。`utils.filter_repo_objects`、使用中の`HF_*`環境変数、
  `.incomplete`の命名も変更なし。破壊的変更はInference、`hf jobs run`、sandbox、`hf papers` / `card`等で、この用途では使わない。
- 更新対象の古いfileを先に消さず、取得完了後に置き換えるようになった（2.5.0、
  [#5353](https://github.com/huggingface/huggingface_hub/pull/5353)）。必要な空き容量と停止時の挙動は「制約・トラブルシュート」を参照。
  旧helperは新旧両方を数えて取得中も100%と表示したため、取得中は`.incomplete`だけを数えるよう直した。
- Xet token取得に10秒のtimeoutと期限前の更新が入った（2.8.0、[#5606](https://github.com/huggingface/huggingface_hub/pull/5606)。
  上流の説明では匿名の約510 GBの取得が約38 GBで止まる問題の修正）。Xet以外の取得は読み込み中の切断からも再開する（[#5588](https://github.com/huggingface/huggingface_hub/pull/5588)）。
- `HF_HUB_DISABLE_TELEMETRY`がhf-xetの転送レポートにも効くようになった（2.6.0、[#5496](https://github.com/huggingface/huggingface_hub/pull/5496)）。
- lock再生成でhf-xetは1.8.0 → 1.8.2（[chunk cacheのhangと長時間sessionのメモリ増加を修正](https://github.com/huggingface/xet-core/releases/tag/v1.8.2)）、
  filelockは4.2.6 → 4.7.0、httpx2 / httpcore2は2.16.0 → 2.18.2。anyio・click・idna・packaging・PyYAML・tqdmも更新し、package構成は同じ。

Dagu更新ではconfig/DAG schema、UIのStart / Enqueue / Retry client、serverの全API versionとrouteを確認し、
Caddyの許可ルールを見直す。ローカルで認証・権限・3件queue・直接起動時のflock・停止・Retry・
実ダウンロードを再確認する。公開後にComposeのdigestを更新し、静かな時間帯にreconcileする。
helper/DAG/config変更もreconcileでcontainer再作成になる。image用directoryだけの変更では再作成しない。
公開後にComposeのdigestを変更して初めて新しいimageへ切り替わり、取得を中断する。

## 受け入れ確認（2026-10-28〜11-01実施）

以下は現在の確認手順。過去のbuiltin認証での本番結果は後述の記録を参照する。

1. 内部healthが200、Caddy経由の未ログイン要求がupstreamへ届かず、Autheliaログイン後に
   `hf-download`だけが表示されることを確認する。
2. `hf-internal-testing/tiny-random-bert`を`include=config.json`でEnqueueし、modelsの正しいpathへ保存されることを確認する。
3. 3件を続けて投入し、running 1件・残りqueuedになることを確認する。
4. fileの10002:10002 / 0666、directoryの0777を確認する。再投入後に完了fileのmtimeが不変であることを確認する。
5. 存在しないrepoを投入し、失敗ログを読んでDAG全体Retryがqueueへ戻ることを確認する。
6. 実行中runをStopし、次のrunが進むことを確認する。Caddy経由のStartが403になり、step Retryもlockで直列化されることを確認する。
7. GatusのhealthとHomepageリンクを確認する。

2026-10-28の本番受け入れ結果:

- `Qwen/Qwen2.5-0.5B-Instruct`を`include=*.json`で取得し、json 5 fileだけを
  `models/huggingface/Qwen/Qwen2.5-0.5B-Instruct/`へ保存。10002:10002、file 0666 / directory 0777、
  `.incomplete`残り0件、ログのargv・保存先・清掃件数を確認した。
- gated（auto）の`orcarouter/Qwen3.8-Flash-Next-Uncensored-GGUF`を`include=*.md`で取得し、
  `README.md`を保存。未認証警告0件でtoken使用を確認し、Daguのログ・データにtokenらしき文字列は0件だった。
- HomepageのDaguリンクとアイコン表示を運用者が確認した。Gatusのhf-downloader監視は直近5回とも成功していた。
- 複数ジョブを積むと実行中1件・2件目以降がqueuedになることを、2026-10-31までに運用者が本番で確認した。
- 約1.5TBのmodelの取得完了を、2026-11-01までに運用者が本番で確認した。
- 2026-11-01: `Qwen/Qwen2.5-7B-Instruct`を途中でStopし、`Download stopped`と途中fileの清掃を確認。
  積み直すと、Stop前に完了していたshardのmtimeは変わらず、次のshardから取得した。
- 2026-11-01: 存在しないrepoは`not found`で失敗してstderrに理由が出て、DAG全体Retryでqueueへ戻り再び失敗した。
  `../../etc`は`Download refused`でhfを起動せずに拒否した。
- 2026-11-01: 手動承認型gatedの`google/gemma-3-1b-it`は、利用条件への同意前は`Access denied ... requires approval`で失敗し、
  同意後に積み直すと`model.safetensors`を含めて取得できた（10002:10002、0666 / 0777、`.incomplete`残り0件、ログにtokenらしき文字列0件）。

## ローカル検証（2026-10-26〜27）

Docker Desktop / WSL2の偽ai bindを使用し、mount種別だけ試験用overrideでext4を許可した。
本番Composeのnfs/nfs4、DNS設定は変更していない。

| 項目 | 結果 |
| --- | --- |
| image / DAG | Dagu 2.22.4、hf 2.3.0。validate成功、DAG errors空。フォームに型・enum・必須指定が表示される |
| browser | Playwright Python v1.58.0-nobleのChromiumから公式Caddy 2.11.2のHTTP site経由でsetup、login、3件Enqueue、queue確認、ログ閲覧、Stop、Retry、dequeue、logoutを確認 |
| queue | browserでrunning 1、queued 2を確認。mockの開始/終了記録でも取得の重複なし |
| Caddy | Startは403で、フォームに`Failed to start DAG execution.`と表示。通常操作のSSE購読更新に必要な`POST /api/v1/events/stream/topics`も許可。dequeueはv2.22.4ではGET。通常操作で必要な変更系APIの403は解消 |
| safetensors | `Qwen/Qwen2.5-0.5B-Instruct`のREADME/configと988,097,824 bytesのmodelを取得。途中Stop後に同じparamsを再Enqueueして完了。READMEと完了済みmodelのmtimeは再投入後も不変 |
| 迂回起動 | Caddy経由のstep Retry / queue overrideとbackend直接Startを受け付け、lock待機を確認。mock全区間でhf最大同時実行数1、終了後の残存プロセスなし |
| container停止 | 実行中hf PIDを確認してCompose stop。SIGTERM転送とhelperの`Download stopped`を確認、実取得は約0.53秒、最終90秒grace設定のmockは約0.43秒でexit 0、OOMなし |
| 一時file清掃 | SmolLM2-135M-Instructの269,060,552 bytesの重みで確認。Stop直後に`.incomplete`は0件、1件40,292,352 bytesの削除をログで確認。人工的な2件13 bytesも次の起動前に削除され、再Enqueueで完了。metadata / lock / 対象外fileは保持 |
| GGUF | 複数量子化を含む`bartowski/SmolLM2-135M-Instruct-GGUF`へ`include=*Q4_K_M*`。105,454,432 bytesの`SmolLM2-135M-Instruct-Q4_K_M.gguf`だけを実取得。GGUF magicも確認 |
| 所有者 / mode | 空tokenで取得。container内で10002:10002、file 0666 / directory 0777。safetensors headerも読み取り確認 |
| bind欠落 | privileged / 2GBの`docker:29.8.0-dind`内で同じlong syntaxを使用。createとupが欠落modelsをexit 1で拒否し、自動作成なし。directory作成後のcontrolは成功 |
| 事前拒否・失敗 | marker欠落/誤り、別mountでないpathをhelperが拒否。実在しないrepoのfailed、stderr閲覧、全体Retryでqueuedを確認 |

作業端末ではAdGuardのURL shortenerリストが`*.hf.co`をNXDOMAINにするため、試験用overrideだけに
`dns: [1.1.1.1, 8.8.8.8]`を指定した。通常設定のXetで重み取得が成功し、HTTP fallbackは使っていない。
本番Apps VMは既存のupstream DNSを使う。2026-10-27にAdGuardで`*.hf.co`（Xet・LFS・CDN）の名前解決を確認し、翌日に本番での取得を確認した。
初回の実取得試験の受信量は停止前1.31GB、再起動後約1.46GBで、合計3GB以内。
清掃追加試験の受信量は504,488,197 bytesで1.5GB以内。いずれも取得物は試験後に削除済み。

## 進捗・hub 2.4.0のローカル検証（2026-11-01）

Dagu 2.22.4 / hub 2.4.0 / hf-xet 1.8.0を`dagu-hf:local-test`でbuildし、実行版を確認。
2GB上限の試験container、匿名token、偽aiのbind mount、試験DNS、表示間隔5秒を使用した。
本番への接続・反映・image公開は行っていない。

- 単体試験30件（huggingface_hubなしのtoolbox、一覧取得はmock）、`make hf-downloader-test`・`make compose-config`・`make shellcheck`が成功。
- Qwen/Qwen2.5-0.5B-Instruct（988,097,824 bytesのsafetensors）を実際のEnqueue APIで投入し、途中進捗・Stop・再Enqueue・100%完了を確認。
  再投入は既存9/10 files、avg 0 MB/sから開始し、既存fileのmtimeは不変。Stop後の`.incomplete`は0件。
- `include=*.json`では5件・9,816,684 bytesだけ、さらに`exclude=tokenizer*`では3件・2,777,734 bytesだけを合計に数えた。
  GBの小数1桁ではこれらの小さい合計は0.0と表示される。
- 前後空白付きrepo/revisionは成功、`../../etc`は元入力付き`Download refused`で拒否。
  存在しないrepoは一覧警告後もhfを起動して失敗し、新規保存先・namespaceは残らなかった。
- 匿名のmeta-llama/Llama-3.2-1Bはapprovalエラー。通常指定で公開LICENSEを取得した場合は既存仕様どおり保持。
  `include=*.safetensors`で保護対象だけを指定した場合は、cache管理fileと空の保存先・namespaceを清掃した。
- 試験全体のcontainer受信量は約2.47GB（初回の再試行を含む）で3GB以内。試験container・volume・network・取得物は終了後に削除。

実ログ（再投入後）:

```text
Progress: 0.0 / 1.0 GB (1.2%)  files 9/10  now 0 MB/s  avg 0 MB/s  ETA --
Progress: 0.4 / 1.0 GB (41.4%)  files 9/10  now 54 MB/s  avg 40 MB/s  ETA 1m  current model.safetensors
Progress: 1.0 / 1.0 GB (100.0%)  files 10/10  now 63 MB/s  avg 49 MB/s  ETA 0m
```

新imageのCI公開と匿名pullは2026-11-01に確認した。同日、本番で`unsloth/gemma-4-31B-it-GGUF`（465 GB）の取得中に、
tokenありの一覧取得で合計465.0 GB・35 filesが出ること、NFS上で取得中fileを含めて取得量・速度・ETAが進むこと、
subdirectory内のfile名（`BF16/...`）が`current`に出ること、stderrが0行（hfの案内・進捗警告なし）であることを確認した。
過去の本番受け入れ記録・初回公開tagは履歴として旧版表記を保持する。

## hub 2.8.0の検証（2026-12-24〜25）

### ローカル（2026-12-24）

Dagu 2.22.4 / hub 2.8.0 / hf-xet 1.8.2をローカルでbuildし、2GB上限・read-only・capabilityなし・匿名token・
ext4の偽ai・表示間隔2〜3秒で試した。`*.hf.co`は通常のDNSで解決できた。

- 単体試験32件が成功。更新時の進捗の新しい試験は、修正前のhelperでは失敗する。
- helperの直接実行で、`hf-internal-testing/tiny-random-bert`の全10 filesとdataset `lhoestq/demo1`の`*.csv` 2 files（2並列）を取得。
  存在しないrepoは終了コード1で保存先・namespaceを残さず、匿名のmeta-llama/Llama-3.2-1B（`include=*.safetensors`）は
  approvalエラー後に管理fileと保存先を清掃、`../../etc`は`Download refused`。
- Qwen/Qwen2.5-0.5B-Instructの新規取得をSIGTERMで停止し、再実行で完了。既存6 filesのmtimeは不変、
  model.safetensorsのSHA256はHubの値と一致した。
- 更新時の挙動を両版で比較し、取得中と停止後に古いfileが残るのは2.8.0だけと確認した（2.4.0では消える）。
- 現行の`config.yaml`（`auth.mode: none`）でDaguを起動し、healthと一覧APIが200。container内からEnqueue APIで投入し、
  1.2 GBの古いmodel.safetensorsを988,097,824 bytesの新fileへ更新した。途中のstop-allでは古いfileが残り`.incomplete`は0件、
  再Enqueueで完了し、SHA256はHubの値と一致した。

実ログ（再Enqueue後の更新、抜粋）:

```text
Progress: 1.0 / 1.0 GB (100.0%)  files 10/10  now 0 MB/s  avg 0 MB/s  ETA --
Progress: 0.0 / 1.0 GB (1.2%)  files 9/10  now 0 MB/s  avg 0 MB/s  ETA --  current model.safetensors
Progress: 0.5 / 1.0 GB (54.8%)  files 9/10  now 67 MB/s  avg 0 MB/s  ETA 1m  current model.safetensors
Progress: 1.0 / 1.0 GB (100.0%)  files 10/10  now 90 MB/s  avg 0 MB/s  ETA 0m
```

### 本番（2026-12-25）

#329のmerge後、00:22のreconcileでhf-downloaderだけが再作成された。固定したdigestで起動してhealthy・再起動0回、
版はhub 2.8.0 / hf-xet 1.8.2、container内のhelperはmainと同一だった。

本番のtoken設定とNFS上のaiで`nvidia/NVIDIA-Nemotron-Labs-Dory2.0-4B-GGUF`を新規取得した（`max_workers=1`）。

- 8.2 GB・13 filesを1分55秒で取得してSucceeded。stderrは0行、`.incomplete`は0件。
- 全13 filesの名前とサイズがHubの一覧と一致。所有者は10002:10002、file 0666 / directory 0777。SHA256は照合していない。
- 進捗は次のとおりで、完了件数・速度・ETA・`current`も期待どおりだった。

```text
Progress: 0.0 / 8.2 GB (0.0%)  files 0/13  now 0 MB/s  avg 0 MB/s  ETA --
Progress: 2.7 / 8.2 GB (32.6%)  files 1/13  now 90 MB/s  avg 90 MB/s  ETA 2m  current NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf
Progress: 7.8 / 8.2 GB (94.4%)  files 1/13  now 84 MB/s  avg 86 MB/s  ETA 1m  current NVIDIA-Nemotron-Labs-Dory2.0-4B-BF16.gguf
Progress: 8.2 / 8.2 GB (100.0%)  files 13/13  now 19 MB/s  avg 72 MB/s  ETA 0m
```

**hub 2.8.0の本番で未確認:** 更新された古いfileの取り直しとその進捗表示、Stopと再開、失敗時の清掃、gated repo、数百GB規模の取得。

## 制約・トラブルシュート

- 失敗・停止時は新規保存先だけを清掃し、HF cache外にファイル等が無ければ管理ファイルも削除する。本体があれば空ディレクトリだけを削除し、既存保存先・既存namespaceは保持する。cache内のsymlink・特殊ファイルは清掃全体を見送り、清掃失敗は警告のみ。

- container再作成・image更新・secret更新では実行中downloadが止まる。停止は最大30秒のhf終了待ち、
  DAG cleanup 45秒。`signal_handling.enable_propagation: true`でservice停止時にも実行中DAGへSIGTERMを転送する。
  Compose stop graceはDAG cleanup 45秒と上流service終了待ち30秒を収める90秒。
  DAGとstepのtimeoutはともに7日、履歴保持は30日。
- 途中fileはバイト単位では再開しない。再実行では完了済みfileとlocal-dirのmetadataを再利用する。
  通常の停止後はhelperが一時fileを清掃する。containerのSIGKILLやhost障害などで清掃が走らなかった場合も、
  次に同じ保存先を取得するときに、lock取得後・hf起動前に古い`.incomplete`を削除する。
  `Incomplete cleanup warning`が出る場合は、その保存先の権限・mountを確認する。
  branchの参照先が変われば更新対象fileは取得される。hub 2.5.0以降は取得が終わるまで古いfileを残すため、
  途中で停止しても古いfileは消えない。代わりに、取得中のfileは新旧両方の空き容量が要る。
- lock取得後・hf起動直前に、保存先配下全体（`.cache/huggingface/`を含む）のsymlinkと特殊fileを拒否する。
  終了後にも検査し、発見時は警告する。実行中に共有側から差し込まれる競合までは防げないため、
  ai共有に書ける機器を信頼する前提とする。
- volumeにqueue情報は残るが、再作成後のqueue復元・実行中runの自動再開は保証しない。履歴を確認して再投入する。
- marker / mountエラー: NFSとmodels / datasetsの存在を運用者が確認する。pathを自動作成して回避しない。
- `Waiting for download lock`: 別runが取得中。直接Startを送ったclientが無いか履歴を確認し、必要ならrunをStopする。
  lock fileの削除はしない（別inodeで排他が分かれる）。
- 401/403: Authelia session、到達元制限、Enqueue / DAG全体Retryの選択を確認する。Startの403は仕様。
- private/gated repoの401/403: tokenの有無とHub側の利用承認を確認する。tokenをログへ表示しない。
- 起動時permissionエラー: named volumeの所有者を確認する。volume削除は管理者情報・履歴も失う。
- health成功はNFSの健全性を保証しない。download開始前のhelper検査と既存mount guardが別に必要。
- 事前検査で拒否したrunは`Download refused: <理由>`をstderrへ出し、hfを起動しない（`Executing:`行が無い）。UIのstepログはstderr側を開いて理由を確認する。

metadataだけ取れて本体の取得が止まる場合はDNSを確認する。HaGeZi URL Shortenerリストの`||hf.co^`は
`*.hf.co`（Xetの`cas-server.xethub.hf.co`・`transfer.xethub.hf.co`、`cdn-lfs.hf.co`など、HFのfile配信先）を
NXDOMAINにするため、`files/services/compose/dns/filters/allowlist.txt`に`@@||hf.co^`を置いている。
AdGuardをDNSに使う端末（作業端末・DGXなど）では、この例外が`make ansible-apply`で反映済みかを確認する。
Apps VM自体はhost resolverに公開DNS（`apps_upstream_dns_servers`）を使い、tailnet DNSも受けないため影響しない。

## ゲートとnoneへの切替

Authelia基盤のAnsible適用後にゲートを反映する。`authelia`・`edge`・`hf-downloader`の通常reconcileで切り替わり、
追加applyは不要。再作成で取得が中断するため静かな時間を選ぶ。旧builtin管理者のいるnamed volumeを
そのまま使い、削除・初期化はしない。`authelia_session`は検証後に除去し、アプリCookieは保持する。
`POST /api/v1/auth/(setup|login|change-password)`は許可リストから除き403にする。
DAG書込み禁止、terminal無効と既存のpath/method制限を維持する。同じDocker networkからの
backend直通はゲートを通らないため、そのnetworkに参加するcontainerは信頼する。

`make caddy-gate-check`は実imageと実設定でbuiltin管理者を作ったvolumeからnoneへ切り替え、
UI用の読取APIとSSE購読更新の通過、不要な更新APIの遮断を確認する。
`CADDY_GATE_BROWSER_MODULE`へインストール済みPlaywright moduleのpathを渡すと同じstackで
空のlocalStorageから一覧・DAG詳細・queue・run一覧をブラウザでも確認する。
ローカルの実imageで、これらの画面とSPA遷移の15種類のAPI（SSE購読更新を含む）が
認証エラーなく通ることを確認した。CIは同じ読取APIと許可リストを再検査する。
2026-12-23に本番のゲート後の利用で問題がないことを利用者が確認した。
ゲート導入後の実NFSへの取得、長時間SSEとsession失効後の接続終了は未検証。
