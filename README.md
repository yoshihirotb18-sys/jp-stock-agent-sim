# 日本株AIエージェント対決（フォワードテスト・シミュレーター）

AIエージェントが、実際の日本株の値動きに沿って50万円の仮想口座を運用します。
成績をTOPIXなどの比較対象とランキングで比べるシミュレーターです。API利用料はかかりません。

- **ダッシュボード**: https://yoshihirotb18-sys.github.io/jp-stock-agent-sim/

## 参加している口座
| 口座 | 判断の仕方 |
|---|---|
| モメンタム型（AI） | Claude Code が週1回、上昇トレンド・カタリスト重視で判断 |
| バリュー型（AI） | Claude Code が週1回、割安・高配当・財務健全性重視で判断 |
| TOPIX連動ETF（1306）を保有 | 最初に買って持ち続ける（判断の基準） |
| 日経225連動ETF（1321）を保有 | 最初に買って持ち続ける |
| ランダム売買（対照群） | 毎週、日経225からランダムに5銘柄を等金額で買い替える（AIの成績が運でないかの確認用） |

## 仕組み
```
金曜 大引け後 ── Claude Code のスケジュールタスク（エージェントごとに別セッション）
                  AGENT_GUIDE.md に従って調査し、orders/<ID>/<日付>.json をプッシュ
                         │
翌営業日 18:17 ── GitHub Actions（python -m sim.daily）
                  注文ファイルを取り込み → その日の始値で約定 → 損切り・利確 → 終値で評価
                  → state/ と docs/index.html を更新してコミット
                         │
              GitHub Pages でダッシュボードを公開
```
- 注文は、判断に使ったデータの日付より**後の営業日の始値**でしか約定しません（未来の価格を使ったズルを防ぐため）。
- ルール：日経225構成銘柄の現物のみ、1株単位、手数料0円、スリッページ0.1%、売却益・配当に20.315%課税（年内で損益通算）。
  損切り・利確ラインは毎営業日の高値・安値で判定します（同じ日に両方に届いた場合は損切りを優先）。
- 株価・指標は yfinance（非公式）から取得しています。欠損や誤差があり得ます。

## 費用
| 部分 | 使うもの | 費用 |
|---|---|---|
| 週次の判断 | Claude Code のスケジュールタスク | 0円（Claudeのプランの利用枠を使う） |
| 毎日の処理 | GitHub Actions | 0円（公開リポジトリ） |
| ダッシュボード | GitHub Pages | 0円（公開リポジトリ） |
| 株価データ | yfinance | 0円 |

## 初期設定
1. **Settings → Pages**：Source を「Deploy from a branch」、Branch を `main` / `/docs` にして保存する。
2. **Settings → Actions → General → Workflow permissions**：「Read and write permissions」を選んで保存する。
3. Claude Code のスケジュールタスクを、エージェントごとに毎週金曜の夜（例：20時）に登録する。

## 開発
```bash
pip install -r requirements.txt
python -m pytest -q          # テスト
python -m sim.daily          # 毎日の処理を手元で実行
python -m sim.cli brief momentum
```

> 本リポジトリはシミュレーションであり、投資助言ではありません。運用期間が短いうちは、成績の差の多くは運によるものです。
