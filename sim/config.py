"""シミュレーター全体の設定値。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
DOCS_DIR = ROOT / "docs"
CACHE_DIR = ROOT / "data" / "cache"  # 公開リポジトリには含めない（.gitignore）
ORDERS_DIR = ROOT / "orders"        # エージェントが提出する注文ファイル
WORK_DIR = ROOT / "work"            # エージェント用の作業ファイル（.gitignore）

# --- 売買ルール ---
INITIAL_CASH = 500_000      # 1口座あたりの初期資金（円）
FEE_RATE = 0.0              # 売買手数料（約定代金に対する比率）。大手ネット証券の現物手数料0円を想定
SLIPPAGE = 0.001            # 約定価格のズレ。買いは始値+0.1%、売りは始値-0.1%で約定
TAX_RATE = 0.20315          # 譲渡益・配当にかかる税率（特定口座・源泉徴収ありを想定）
ORDER_BUFFER = 0.02         # 注文受付時の資金チェックで見込む値上がり幅（翌日始値までのギャップ対策）

# --- 対象銘柄 ---
NIKKEI225_CSV_URL = "https://indexes.nikkei.co.jp/nkave/archives/file/nikkei_stock_average_weight_jp.csv"

# --- 口座（エージェント・比較対象） ---
AGENTS = {
    "momentum": {
        "name": "モメンタム型",
        "style": (
            "あなたは日本株のモメンタム投資家です。上昇トレンドがはっきりしていて、出来高を伴って高値を更新している銘柄や、"
            "好決算・上方修正・新製品などのカタリストがある銘柄に乗ります。トレンドが崩れたら早めに損切りし、"
            "強い銘柄に資金を寄せます。想定する保有期間は数週間〜数か月です。"
        ),
    },
    "value": {
        "name": "バリュー型",
        "style": (
            "あなたは日本株のバリュー投資家です。PER・PBRが割安で財務が健全な銘柄、配当利回りが高い銘柄、"
            "業績回復や株主還元強化が見込める銘柄を選びます。短期の値動きには振り回されず、"
            "割安が解消されるまで数か月〜1年程度保有します。"
        ),
    },
}

BENCHMARKS = {
    "topix": {"name": "TOPIX連動ETF（1306）を保有", "code": "1306"},
    "nikkei": {"name": "日経225連動ETF（1321）を保有", "code": "1321"},
}
ETF_NAMES = {"1306": "TOPIX連動型上場投信", "1321": "日経225連動型上場投信"}

RANDOM_ACCOUNT = {"id": "random", "name": "ランダム売買（対照群）", "n_stocks": 5}

# 営業日カレンダーの基準にする銘柄（毎営業日必ず取引がある）
CALENDAR_CODE = "1306"
