# jp-stock-agent-sim

AIエージェント（Claude Codeのセッション）が日本株を仮想売買するフォワードテスト・シミュレーター。

- 週1回の売買判断を頼まれたら、**AGENT_GUIDE.md の手順に従う**。書き込んでよいのは `orders/<担当ID>/` だけ。
- 毎営業日の約定・損切り・時価評価・ダッシュボード更新は GitHub Actions（`python -m sim.daily`）が行う。`state/` と `docs/` は Actions が更新するので手で編集しない。

## 構成
- `sim/ledger.py` 口座・約定・税金・損切りの処理（ネットワーク非依存）
- `sim/orders.py` 注文ファイルの取り込み（ファイルの日付より後の営業日に約定）
- `sim/market.py` yfinance からの株価・指標取得、日経225の銘柄一覧
- `sim/daily.py` 毎営業日の処理、`sim/strategies.py` 比較対象（ETF保有・ランダム）
- `sim/cli.py` エージェント用コマンド（brief / screen / detail / check）
- `sim/dashboard.py` `docs/index.html` の生成、`sim/metrics.py` 成績指標
- `sim/config.py` 売買ルール・口座の設定

## 開発
- テスト: `python -m pytest -q`
- 日経の銘柄一覧CSVは転載不可のため、リポジトリに含めない（`data/cache/` は .gitignore）。
