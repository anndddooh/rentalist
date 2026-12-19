# CLAUDE.md

このリポジトリで作業する際の Claude 向けメモ。
マンガレンタル管理アプリ。`frontend/`（React/Vite/Tailwind）と `mobile/`（Expo SDK 57 + NativeWind v4 + expo-router）の独立2コードベース + Django REST API。
詳細な知識は knowledge wiki の `wiki/projects/rentalist.md` に累積している。

<!-- BEGIN claude-knowledge (distill 自動管理 / この外側は温存) -->
## 既知の決定・ハマり所（自動蒸留 / 2026-12-17 更新）

- **URL・認証（2026-12-12 棚卸し）**: Web 本番 `https://rentalist.annndddddooooooo.workers.dev` / staging `https://rentalist-staging.annndddddooooooo.workers.dev`。ログインはユーザー名＋パスワード、登録は招待リンクのみ。API は JWT（読み取り専用キーは無い）。
- **依存更新・Dependabot（2026-12-13）**: 12/13 に Django 5.2.20 / DRF 3.18.2 / Pillow 13 ほかを本番反映済み（アラート 236 → 6、残りは mobile の decode-uri-component・glob・css-what で据え置き）。更新版は「全アラート解消版」を照合して選ぶ（5.2.17 は不足だった）。Dependabot は main 基準なので develop マージでは閉じない。**PR #20（expo-router for SDK 58）はマージ禁止**、SDK 58 移行時に対応。残アラート 6 件は SDK 57 では直せない（css-what は react-native-svg が修正版未対応で実影響なし、glob は jest 内部のみ）。PR #15〜#17 は閉じ済み。
- **表紙の画像アップロードは廃止（2026-12-14）**: 手動の表紙は「画像URL」だけ。Web/iOS の項目・API・`USE_R2`・django-storages を削除した。API は `image_file` を受け取ると 400 を返す（無視すると、配布済みの旧 iOS からの送信で `image_url` が空になり既存の表紙が消えるため）。DB の `image_file` 列と `source=upload` は既存データと過去バックアップの復元用に残してあるので、Pillow も必要。R2 は DB バックアップ（`BACKUP_R2_*`）だけで使う。

- **貸出状況（貸出あり/なし/未確認）の切替は必ず共通キューを通す（2026-10-31）**: Web `frontend/src/lib/availabilitySync.js` / iOS `mobile/src/lib/availabilitySync.ts`。楽観的更新（iOS は一覧・詳細など全キャッシュを書き換え）＋ショップ単位の直列送信（通信中の押下は最終状態のみ）＋失敗時ロールバック。`setAvailability` を画面から直接呼ぶと、連打で到着順が入れ替わり画面遷移後に古い値へ戻る。同期処理化は応答待ちが残るため不採用。
- **本番 API の Dokku デプロイ（`git push dokku main`）は Claude からは権限拒否される**: ユーザーが手元で実行する。本番に何が出ているかは `ssh dokku@167.172.65.18 config:get rentalist-api GIT_REV` で確認できる（2026-11-12 時点で main の 420fb2b、10/31 のクエリ削減も反映済み）。
- **外部の読書記録の取り込みは `import_reading_log`（2026-11-11 Readee 移行で追加）**: デフォルト dry-run、`--commit` で反映、`--covers` で 1 巻と次巻の表紙取得。`dokku run` はコンテナに標準入力を渡さないので入力 JSON は `--payload "$(gzip -9c x.json | base64 | tr -d '\n')"` で渡す。既存シリーズとは正規化タイトル＋別名の完全一致のみで照合し、似た名前は警告だけ出すので dry-run の「似た既存シリーズ」「一致しなかった既存シリーズ」を見て別名を足す。変換スクリプトは `../readee-rescue/to_rentalist.py`。本番実行はユーザー手元（`../readee-rescue/run_import.sh backup` → dry-run → `commit`）で、Readee に無い既存巻の日付には触れない・Readee の抜け巻は直後の巻の日付で補完する方針（2026-11-11、本番実行は未完了の可能性あり）。
- **古い（絶版）ISBN は楽天ブックスの ISBN 検索でも 0 件、openBD も書影なし、NDL サムネイルは VPS から 403**（2026-11-11 確認）。旧版の 1 巻表紙はアプリから手動で設定する。
- **iOS の再配布は `cd mobile && eas build --platform ios --profile production --auto-submit` だけ（2026-10-22）**: ビルド後の TestFlight グループ追加・審査提出はワークフローが自動で行うので手作業は案内しない。TestFlight ビルドは 90 日で失効する。App Store Connect のアプリ名は「Rentalist ha」（「Rentalist」が使用済みのため）。eas-cli から submit の成否は見えないので submissions の URL か App Store Connect で確認する。
- **ローカル 5173/8000 は別アプリ（Cardfolio）が使うことがある**: 触らず別ポートで Rentalist を起動して Playwright 検証する。

- **シリーズ検索・表紙取得は楽天ブックス＋楽天 Kobo の併用（2026-10-30 本番反映）**: 紙の書籍検索は `title` 部分一致でひらがな・カタカナ読み・表記ゆれに弱く（表記ゆれ42クエリで 18/42）、**Kobo 検索は 42/42**。Kobo は `seriesName` が本物のシリーズ名・`authorKana`・表紙あり（ISBN なし、出版社は電子配信元のことがある → 候補に「電子版」ラベル）。候補はシリーズ単位に集約し、両方にある作品は紙の出版社を優先。楽天は1秒間隔でも 429 を返すことがあり1回だけ再試行する。Google Books（キー必須）・NDL（タイムアウト多発）は見送り済みなので再調査しない。英語タイトル作品をカタカナで検索すると関連本が上に来る（例「ワンピース」）のは既知の未対応事項。

- **シリーズ追加時の全巻数の自動入力は見送り（2026-11-11 決定）**: 楽天ブックス・Kobo とも完結フラグが無く、`itemCaption` の「完結」「最終巻」も記載が不定・「第1部完結」等の誤判定があり決定的に判定できないため。既刊最大巻数の下書き案も不採用。再調査しない。

- **Web/iOS の UX は揃える**: 操作結果（成功・エラー）は両アプリとも画面上部トーストで出す（フォーム内メッセージは使わない）。iOS は Web の移植で、改善が片方にだけ入ることがあったので、片方を直したらもう片方の同パターンを grep する。
- **ダークモードの「濃色地＋白文字」反転に注意**: チップ・統計カード・サイドバーのカート・表紙上の巻数ラベルで読めなくなった。UI 修正後は Playwright でライト/ダーク × スマホ/PC 幅を撮って確認する（履歴グラフの棒が出ない既存バグもこれで発見）。
- **`develop` ブランチあり（2026-10-25 新設）**: develop から作業ブランチを切り、develop → main は `--no-ff`。マージ済み作業ブランチは `git branch -d` で削除できる（2026-10-30 確認）。
- **Web 本番は GitHub 連携で main への push が即デプロイ**。iOS は EAS Build → TestFlight が別途必要。

- **表示が遅い主因は Neon が us-east-1（VPS はシンガポール、1 クエリ約 0.2s）＋ gunicorn が sync 1 ワーカー**（2026-10-22 実測）。手順は `plans/perf-slow-page-load-handoff.md`。性能改善では N+1 より先に「DB 距離」と「ワーカー並列化」を疑う。Neon 移行時は新リージョンで新規プロジェクト作成（リージョン変更不可）。
- **対策1〜4（gthread / Neon シンガポール移行 / 起動時の /auth/me/ 省略 / 表紙の未取得結果キャッシュ）は 2026-10-25 に本番反映済み**（DB は Neon ap-southeast-1 の新プロジェクト。経緯は `plans/perf-slow-page-load-handoff.md`）。staging は新 Neon プロジェクトの `rentalist_staging` DB を使用中。staging 用 Web は `cd frontend && npm run deploy:staging`（https://rentalist-staging.annndddddooooooo.workers.dev）。
- **`conn_health_checks=True` は DB が VPS と同リージョンである前提**: DB が米国にあった間は確認クエリの往復で +0.23 秒/リクエスト悪化した（staging 実測）。ブランチでは移行に合わせて有効化済み（01d83a2）。
- 並列化の効果は「同時 N 本送信」で測る（1 本だけでは差が出ない）。
- Claude Code からは本番 VPS への root SSH・本番 `dokku run`・本番ログ読み取り・amend が権限拒否される。計測は curl と `dokku config:get` で行い、試験変更は一時ブランチで試す。楽天 API など VPS の IP 登録が要る API の実データ検証は staging の `dokku run rentalist-api-staging python -c ...` で行える（引数は dokku が eval し直すので base64 化＋括弧・引用符のエスケープが必要）。

- **Dokku の release（migrate 自動実行）には `ps:set <app> procfile-path backend/Procfile` が必要（2026-11-15 判明）**: Dokku はリポジトリ直下の `Procfile` を探すが、Procfile は `backend/` にあるため、未設定だとデプロイ時に migrate が走らない（Web は buildpack が backend/ を直下にコピーするので動いてしまい気付きにくい）。staging は設定済み。デプロイ出力に「Executing release task from Procfile」が出れば有効。
- **Python のバージョンは `backend/.python-version`（`3.12`）で指定（2026-12-14 に runtime.txt から移行）**: パッチ番号は固定せず、デプロイ時に 3.12 系の最新が入る（デプロイ出力の「Installing Python 3.12.x」で確認）。
- **デプロイは Dokku（DigitalOcean VPS 167.172.65.18, Singapore）**: `git push dokku main` で buildpack 自動デプロイ。**`dokku config:set` で env を変えた後は `dokku ps:rebuild <app>` が必要**（buildpack が env をビルド時に焼き込むため、config:set だけでは反映されない）。ステージングは `rentalist-api-staging.167.172.65.18.nip.io` + Neon staging ブランチ。
- **VPS の OS・セキュリティ更新（2026-11-21 整備）**: Ubuntu 24.04（noble）・タイムゾーン UTC。前段の nginx は apt の Ubuntu パッケージ（`nginx -v` は 1.24.0 のまま、修正は `1.24.0-2ubuntu7.xx` に backport されるので **CVE の該当可否は `apt changelog nginx` で判断**する）。unattended-upgrades が毎日 UTC 06〜07 時に security 更新を自動適用し、再起動が要る更新のときだけ **UTC 17:00（JST 2:00）に自動再起動**（`/etc/apt/apt.conf.d/52unattended-reboot`、消せば無効）。17:00 はバックアップ cron（UTC 18:15〜）・cardfolio の Dokku cron（20:00 / 22:40 / 23:00 / 3:40 / 9:40）と重ならない時刻として選んだので、VPS に cron を足すときはこの枠を避ける。再起動後は全アプリが自動復帰する（起動直後 1〜2 分は 502）。`noble-updates` のカーネル・systemd は `apt upgrade` で保留になるので、手動メンテ時は `dist-upgrade` → reboot。root 作業はユーザーが手元で行う（Claude からの root SSH は権限拒否）。初回の自動再起動の動作確認は `uname -r; last -x reboot | head -3` で行える。
- **DigitalOcean のセキュリティアラートメール**は全顧客向けの一斉通知。VPS の全 Dokku アプリ（rentalist / income-and-expense / cardfolio と各 staging）は Python なので PHP・Java 系は対象外で、関係するのは nginx・OS 側（2026-11-21 の NGINX HTTP/2 RCE は 7.20 で修正済みだった）。
- **Neon DB**: Django 本番は Pooled URL（`-pooler`）で可。ただし **`pg_restore` は Direct URL（`-pooler` なし）必須**（pgbouncer transaction mode は startup parameters 不可）。
- **楽天 API の3つの罠**: ① UUID 形式 applicationId は **accessKey + VPS の IP 登録が必須セット**（外すと `accessKey must be present`）。② `seriesName` はレーベル名（「ジャンプコミックス」等）が入るためシリーズ判定に使わない。③ エラーログに API キーが漏れるので `logger.warning("%s", exc)` 禁止 → `_log_api_failure()` ヘルパーを使う。スロットリングは 0.2s（`threading.Lock`）。
- **DRF グローバル `PAGE_SIZE: 100` が全 ViewSet に波及**: 全件返却が必要な ViewSet（カート・履歴等）は `pagination_class = None` で明示上書き。フロントが `data.results ?? data` だと 101 件目以降がサイレントに消える。
- **N+1 は bulk_create で潰す**: Neon RTT が大きいため、100件超のループ `get_or_create()` は gunicorn 30s timeout になる。`bulk_create(items, ignore_conflicts=True)` に集約する（checkout / bulk_add_history で実績）。
- **実機確認は EAS Build → TestFlight**: Expo Go は SDK 57 未対応。`eas build --platform ios --profile production`。owner `anndddoooo` / bundle ID `com.ando.Rentalist`。`app.config.ts` に `usesNonExemptEncryption: false` 設定済み（無いとビルド毎にプロンプト）。
- **デザインは Claude Design「1a Refined」**: ライト `#f6f5f9`/`#fff`/`#1e1b2e`/`#5b21b6`、ダーク `#161226`/`#221c38`/`#f1eefb`/`#8b5cf6`。Tailwind セマンティックトークン経由でライト/ダーク切替。**UI リスタイル時はロジック（ハンドラ・データフェッチ・ルーティング）を変更しない**。
- **Playwright での API 認証**: `RefreshToken.for_user(user)` でトークン生成 → `page.evaluate()` で localStorage に注入（パスワード不要）。CORS は `localhost` 限定のため `127.0.0.1` 不可。
- **DB バックアップ（`backup_db` → R2 `rentalist-backups/db-backups/`、30 世代）は毎日 03:15 JST に VPS の cron で稼働中、復元も検証済み（2026-11-12）**: R2 の API トークンは VPS の IP 限定で、Mac から `aws s3 cp` 等は `AccessDenied`（迂回しない）。復元用ダンプは Cloudflare ダッシュボードから手動ダウンロードし、使い捨て PostgreSQL に gunzip → `migrate` → `loaddata` で戻して件数を照合する（手順は DEPLOY.md 7-4）。普段の `db.sqlite3` と `.env` の DB には触れず、終わったらダンプを削除する。
<!-- END claude-knowledge -->
