"""ダッシュボード（docs/index.html）の生成。GitHub Pagesで公開する静的ページ。"""
from __future__ import annotations

import html
import json
from datetime import datetime

import pandas as pd

from . import config, orders
from .ledger import load_account
from .metrics import account_metrics

KIND_LABEL = {"agent": "AI", "benchmark": "指数", "random": "対照"}
SIDE_LABEL = {"buy": "買い", "sell": "売り", "dividend": "配当", "split": "分割", "exit_rule": "ライン変更"}
TRIGGER_LABEL = {"order": "注文", "stop_loss": "損切り", "take_profit": "利確", "rejected": "却下",
                 "expired": "失効", "corporate_action": "権利"}
COLORS = {"momentum": "#d9480f", "value": "#1971c2", "topix": "#495057", "nikkei": "#868e96", "random": "#adb5bd"}


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _pct(x, signed: bool = True) -> str:
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return "—"
    cls = "pos" if x > 0 else "neg" if x < 0 else ""
    return f'<span class="{cls}">{x:+.2f}%</span>' if signed else f"{x:.2f}%"


def _num(x) -> str:
    return "—" if x is None or (isinstance(x, float) and pd.isna(x)) else f"{x:,.0f}"


def build(names: dict[str, str], now: datetime) -> None:
    acct_dir = config.STATE_DIR / "accounts"
    accts = {p.stem: load_account(p) for p in sorted(acct_dir.glob("*.json"))}
    eq = pd.read_csv(config.STATE_DIR / "equity.csv") if (config.STATE_DIR / "equity.csv").exists() else pd.DataFrame(columns=["date", "account", "total"])
    tr = pd.read_csv(config.STATE_DIR / "trades.csv", dtype={"code": str}) if (config.STATE_DIR / "trades.csv").exists() else pd.DataFrame(columns=["account", "side", "shares", "realized_pnl"])

    def series(aid):
        s = eq[eq["account"] == aid].set_index("date")["total"].sort_index()
        return s

    bench = series("topix")
    rows = []
    for aid, a in accts.items():
        m = account_metrics(series(aid), tr[tr["account"] == aid], bench if aid != "topix" else None)
        rows.append((aid, a, m))
    rows.sort(key=lambda r: -(r[2]["return_pct"] if r[2]["return_pct"] is not None else -1e9))

    # 資産推移グラフ（運用開始からの騰落率%）
    dates = sorted(eq["date"].unique().tolist())
    datasets = []
    for aid, a, _ in rows:
        s = series(aid).reindex(dates)
        datasets.append({
            "label": a.name, "data": [None if pd.isna(v) else round((v / config.INITIAL_CASH - 1) * 100, 2) for v in s],
            "borderColor": COLORS.get(aid, "#888"), "borderWidth": 3 if a.kind == "agent" else 1.5,
            "borderDash": [] if a.kind == "agent" else [6, 4], "pointRadius": 0, "spanGaps": True, "tension": 0.15,
        })
    chart = json.dumps({"labels": dates, "datasets": datasets}, ensure_ascii=False).replace("</", "<\\/")

    ranking = ""
    for i, (aid, a, m) in enumerate(rows, 1):
        win = "—" if m["win_rate_pct"] is None else f'{m["win_rate_pct"]:.0f}%'
        ranking += (
            f'<tr><td class="rank">{i}</td><td><a href="#{_e(aid)}">{_e(a.name)}</a> <span class="tag {a.kind}">{KIND_LABEL[a.kind]}</span></td>'
            f'<td class="n">{_pct(m["return_pct"])}</td><td class="n">{_pct(m["excess_pct"])}</td><td class="n">{_num(m["total"])}</td>'
            f'<td class="n">{_pct(m["max_dd_pct"])}</td><td class="n">{"—" if m["sharpe"] is None else m["sharpe"]}</td>'
            f'<td class="n">{win}</td><td class="n">{m["n_trades"]}</td></tr>'
        )

    cards = ""
    for aid, a, m in rows:
        hold = ""
        for code, p in sorted(a.positions.items(), key=lambda kv: -kv[1].shares * a.last_prices.get(kv[0], kv[1].avg_cost)):
            px = a.last_prices.get(code, p.avg_cost)
            hold += (f'<tr><td>{_e(code)} {_e(names.get(code, ""))}</td><td class="n">{p.shares:,}</td><td class="n">{p.avg_cost:,.1f}</td>'
                     f'<td class="n">{px:,.1f}</td><td class="n">{_num(px * p.shares)}</td><td class="n">{_pct((px / p.avg_cost - 1) * 100)}</td>'
                     f'<td class="n">{_num(p.stop_loss)} / {_num(p.take_profit)}</td></tr>')
        pend = "".join(f'<li>{SIDE_LABEL.get(o.side, o.side)} {_e(o.code)} {_e(names.get(o.code, ""))} {o.shares:,}株 — {_e(o.reason)}</li>' for o in a.pending)
        t = tr[tr["account"] == aid].tail(30).iloc[::-1]
        hist_rows = ""
        for _, r in t.iterrows():
            pnl = "" if pd.isna(r.get("realized_pnl")) else f'{r["realized_pnl"]:+,.0f}'
            hist_rows += (f'<tr><td>{_e(r["date"])}</td><td>{_e(TRIGGER_LABEL.get(r["trigger"], r["trigger"]))}</td>'
                          f'<td>{_e(SIDE_LABEL.get(r["side"], r["side"]))}</td><td>{_e(r["code"])} {_e(names.get(str(r["code"]), ""))}</td>'
                          f'<td class="n">{int(r["shares"]):,}</td><td class="n">{r["price"]:,.1f}</td><td class="n">{pnl}</td>'
                          f'<td class="reason">{_e(r["reason"])}</td></tr>')
        journal = ""
        if a.kind == "agent":
            files = orders.order_files(aid)[-4:]
            for f in reversed(files):
                journal += f'<details{" open" if f == files[-1] else ""}><summary>{_e(f.stem)} の判断</summary><div class="journal">{_e(orders.load(f)["journal"])}</div></details>'
            journal = f'<h4>投資日誌</h4>{journal or "<p class=muted>まだありません</p>"}'
        cards += f"""
<section class="card" id="{_e(aid)}">
  <h3><span class="dot" style="background:{COLORS.get(aid, '#888')}"></span>{_e(a.name)}</h3>
  <p class="muted">運用開始 {_e(a.started)} ／ 現金 {_num(a.cash)} 円 ／ 総資産 {_num(m['total'])} 円（{_pct(m['return_pct'])}）</p>
  <h4>保有銘柄</h4>
  <div class="scroll"><table><thead><tr><th>銘柄</th><th>株数</th><th>取得単価</th><th>現在値</th><th>評価額</th><th>損益</th><th>損切り/利確</th></tr></thead>
  <tbody>{hold or '<tr><td colspan="7" class="muted">保有なし</td></tr>'}</tbody></table></div>
  {f'<h4>約定待ちの注文</h4><ul class="pending">{pend}</ul>' if pend else ''}
  {journal}
  <h4>取引履歴（直近30件）</h4>
  <div class="scroll"><table><thead><tr><th>日付</th><th>種別</th><th>売買</th><th>銘柄</th><th>株数</th><th>価格</th><th>実現損益</th><th>理由</th></tr></thead>
  <tbody>{hist_rows or '<tr><td colspan="8" class="muted">まだありません</td></tr>'}</tbody></table></div>
</section>"""

    days = len(dates)
    page = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>日本株AIエージェント対決</title>
<style>
:root {{ --bg:#f8f9fa; --card:#fff; --fg:#212529; --muted:#6c757d; --line:#dee2e6; --pos:#c92a2a; --neg:#1864ab; --accent:#0b7285; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#141517; --card:#1f2124; --fg:#e9ecef; --muted:#9aa0a6; --line:#373a40; --pos:#ff8787; --neg:#74c0fc; --accent:#3bc9db; }} }}
:root[data-theme="dark"] {{ --bg:#141517; --card:#1f2124; --fg:#e9ecef; --muted:#9aa0a6; --line:#373a40; --pos:#ff8787; --neg:#74c0fc; --accent:#3bc9db; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:15px/1.6 -apple-system,BlinkMacSystemFont,"Hiragino Sans","Noto Sans JP",sans-serif; }}
main {{ max-width:1080px; margin:0 auto; padding:16px; }}
h1 {{ font-size:1.4rem; margin:.2em 0; }} h2 {{ font-size:1.1rem; margin:1.6em 0 .6em; }} h3 {{ margin:0 0 .3em; font-size:1.05rem; }} h4 {{ margin:1.2em 0 .4em; font-size:.95rem; }}
a {{ color:var(--accent); }}
.muted {{ color:var(--muted); font-size:.88rem; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; margin:12px 0; }}
.scroll {{ overflow-x:auto; -webkit-overflow-scrolling:touch; }}
table {{ border-collapse:collapse; width:100%; font-size:.88rem; }}
th, td {{ padding:6px 8px; border-bottom:1px solid var(--line); text-align:left; white-space:nowrap; vertical-align:top; }}
th {{ color:var(--muted); font-weight:600; }}
td.n {{ text-align:right; font-variant-numeric:tabular-nums; }}
td.rank {{ font-weight:700; }}
td.reason {{ white-space:normal; min-width:240px; }}
.pos {{ color:var(--pos); }} .neg {{ color:var(--neg); }}
.tag {{ font-size:.72rem; padding:1px 6px; border-radius:4px; border:1px solid var(--line); color:var(--muted); }}
.tag.agent {{ color:var(--accent); border-color:var(--accent); }}
.dot {{ display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px; }}
.journal {{ white-space:pre-wrap; font-size:.9rem; padding:8px 0; }}
details summary {{ cursor:pointer; color:var(--accent); }}
.pending {{ padding-left:1.2em; font-size:.9rem; }}
.chart-wrap {{ position:relative; height:320px; }}
.note {{ font-size:.82rem; color:var(--muted); }}
</style></head>
<body><main>
<h1>日本株AIエージェント対決</h1>
<p class="muted">更新 {now.strftime('%Y-%m-%d %H:%M')}（日本時間） ／ 記録 {days} 営業日 ／ 各口座の初期資金 {config.INITIAL_CASH:,} 円</p>

<section class="card">
<h2 style="margin-top:0">ランキング</h2>
<div class="scroll"><table>
<thead><tr><th>#</th><th>口座</th><th>リターン</th><th>対TOPIX</th><th>総資産(円)</th><th>最大下落</th><th>シャープ</th><th>勝率</th><th>取引数</th></tr></thead>
<tbody>{ranking}</tbody></table></div>
<p class="note">リターンは手数料・税引後。対TOPIX＝TOPIX連動ETFを保有し続けた場合との差。シャープ＝リスクあたりのリターン（年率換算、5営業日以上で表示）。勝率＝売却した取引のうち利益が出た割合。</p>
</section>

<section class="card">
<h2 style="margin-top:0">資産の推移（運用開始からの騰落率）</h2>
<div class="chart-wrap"><canvas id="chart"></canvas></div>
</section>

<h2>口座の詳細</h2>
{cards}

<section class="card note">
<p><b>ルール</b>：日経225構成銘柄の現物取引のみ（1株単位）。AIエージェントは週1回（金曜の大引け後）に判断し、注文は翌営業日の始値で約定（スリッページ{config.SLIPPAGE:.1%}）。損切り・利確ラインは毎営業日、高値・安値で判定。手数料0円、売却益・配当に{config.TAX_RATE:.3%}課税（年内で損益通算）。株価はyfinance（非公式）由来のため欠損・誤差の可能性があります。</p>
<p>運用期間が短いうちは、成績の差の多くは運によるものです。少なくとも半年程度のデータがたまるまでは、結果を過信しないでください。本ページは投資助言ではありません。</p>
</section>
</main>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.js"></script>
<script>
(function() {{
  var data = {chart};
  if (typeof Chart === "undefined") return;
  var css = getComputedStyle(document.documentElement);
  var fg = css.getPropertyValue("--muted").trim(), line = css.getPropertyValue("--line").trim();
  new Chart(document.getElementById("chart"), {{
    type: "line", data: data,
    options: {{ maintainAspectRatio: false, interaction: {{ mode: "index", intersect: false }},
      scales: {{ x: {{ ticks: {{ color: fg, maxTicksLimit: 8 }}, grid: {{ color: line }} }},
                 y: {{ ticks: {{ color: fg, callback: function(v) {{ return v + "%"; }} }}, grid: {{ color: line }} }} }},
      plugins: {{ legend: {{ labels: {{ color: fg, boxWidth: 14 }} }},
                 tooltip: {{ callbacks: {{ label: function(c) {{ return c.dataset.label + ": " + (c.parsed.y >= 0 ? "+" : "") + c.parsed.y + "%"; }} }} }} }} }}
  }});
}})();
</script>
</body></html>
"""
    config.DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (config.DOCS_DIR / "index.html").write_text(page, encoding="utf-8")
