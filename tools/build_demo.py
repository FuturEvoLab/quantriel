"""生成 GitHub Pages 在线演示版（静态网页，没有后端）。

用法：
    python3 tools/build_demo.py docs

做的事：
1. 把 static/ 复制到输出目录，在 index.html 里插入 demo.js（拦截 /api/ 请求，用录好的数据快照回答）
2. 用一个全新的临时数据目录直接调用 server.py 的函数录数据：默认自选、默认基金列表、空的提醒记录，
   不读取 data/ 里的任何个人设置、自选、提醒或新闻记录，也不用任何 API Key（EIA 用公共 DEMO_KEY，宏观用 Yahoo 收益率）
3. 聪明钱（SEC）需要联系邮箱，演示版不录，页面会显示“需要填写邮箱”的说明
需要联网，大约 1 分钟。
"""
import json
import os
import re
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for k in ("FRED_API_KEY", "EIA_API_KEY", "FINNHUB_API_KEY", "SEC_EMAIL"):  # 演示数据不能用到任何人的 Key / 邮箱
    os.environ.pop(k, None)
sys.path.insert(0, ROOT)
import server as s  # noqa: E402

HEADERS = """/*
  Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()
  Strict-Transport-Security: max-age=31536000
  Cross-Origin-Opener-Policy: same-origin
  Cross-Origin-Resource-Policy: same-origin

# 字体文件名不带版本号：缓存 30 天，不标 immutable
/fonts/*
  Cache-Control: public, max-age=2592000

/vendor/*
  Cache-Control: public, max-age=604800

/og.jpg
  ! Cross-Origin-Resource-Policy
  Cross-Origin-Resource-Policy: cross-origin
"""
SITE = "https://quantriel.futurevolab.com"
DESC = ("Quantriel (クオンツ株神 / 量化股神) — a free, open-source market monitor for US and Hong Kong stocks, rates, "
        "gold and oil, with insider and 13F filings, CFTC positioning and news impact. Runs locally on free public data.")
META = f"""<meta name="description" content="{DESC}">
<link rel="canonical" href="{SITE}/">
<meta name="theme-color" content="#04070b">
<link rel="apple-touch-icon" href="apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Quantriel">
<meta property="og:title" content="Quantriel — market monitor demo">
<meta property="og:description" content="{DESC}">
<meta property="og:url" content="{SITE}/">
<meta property="og:image" content="{SITE}/og.jpg">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:site" content="@FuturEvoLab">"""
PAGES = ("", "about.html", "disclaimer.html", "privacy.html", "legal.html")
# 404 页用完整网址引用样式和首页：GitHub Pages 备用地址（/quantriel/ 子路径下）也能正常显示
NOT_FOUND = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>404 — Quantriel</title><meta name="robots" content="noindex"><link rel="stylesheet" href="{SITE}/legal.css?v=1"></head>
<body><main class="legal-main" style="padding-top:12vh"><article><h1>404</h1>
<p>このページは見つかりません · 页面不存在 · Page not found</p><p><a href="{SITE}/">← Quantriel</a></p></article></main></body></html>
"""
TICKER = ("^GSPC", "^HSI", "GC=F", "CL=F", "^VIX")  # 和 /api/ticker 一致


def main(out):
    out = os.path.abspath(out)
    tmp = tempfile.mkdtemp(prefix="qsg-demo-")
    s.DATA, s.CACHE = tmp, os.path.join(tmp, "cache")
    os.makedirs(s.CACHE)
    try:
        data = record()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = quality_problems(data)
    if bad:  # 数据源大面积失败（被限流、网络问题）：不覆盖输出目录，线上继续用上一份快照
        sys.exit("快照不完整，没有生成：\n  " + "\n  ".join(bad))
    for w in optional_problems(data):  # 非核心数据缺失：照常发布，但在 GitHub 运行结果里显示黄色警告
        print(("::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "警告：") + w)

    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "static"), out, ignore=shutil.ignore_patterns("._*", ".DS_Store"))
    for f in ("demo.js", "demo.css", "og.jpg", "apple-touch-icon.png"):
        shutil.copy(os.path.join(ROOT, "demo", f), out)
    html = open(os.path.join(out, "index.html"), encoding="utf-8").read()
    html, n = re.subn(r'(<script src="boot\.js[^"]*"></script>)', rf'\1\n<script src="demo.js" data-generated="{data["generated"]}"></script>', html, count=1)
    assert n == 1, "index.html 里找不到 boot.js"
    html, n = re.subn(r"<title>量化股神</title>", lambda m: "<title>Quantriel · クオンツ株神 · 量化股神 — Demo</title>\n" + META, html, count=1)
    assert n == 1, "index.html 的 <title> 变了：分享用的 meta 标签会整组丢失"
    # GitHub Pages 备用地址不支持 _headers，用 meta 补上 CSP（meta 里不能写 frame-ancestors）
    csp = re.search(r"Content-Security-Policy: (.*)", HEADERS).group(1).replace("frame-ancestors 'none'; ", "")
    html, n = re.subn(r"(<meta charset[^>]*>)", rf'\1\n<meta http-equiv="Content-Security-Policy" content="{csp}">', html, count=1)
    assert n == 1, "index.html 里找不到 <meta charset>"
    open(os.path.join(out, "index.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(out, ".nojekyll"), "w").close()  # 让 GitHub Pages 原样发布，不经过 Jekyll
    # 自定义域名 quantriel.futurevolab.com 由 Cloudflare（wrangler.jsonc，发布 docs/）提供；
    # GitHub Pages 继续用 futurevolab.github.io/quantriel/ 作备用地址，所以这里不写 CNAME
    # 安全响应头：Cloudflare 读取 _headers（GitHub Pages 会忽略它，作为普通文件发布，无害）
    open(os.path.join(out, "_headers"), "w").write(HEADERS)
    open(os.path.join(out, "404.html"), "w", encoding="utf-8").write(NOT_FOUND)
    day = time.strftime("%Y-%m-%d", time.gmtime(data["generated"]))
    urls = "".join(f"<url><loc>{SITE}/{p.removesuffix('.html')}</loc><lastmod>{day}</lastmod></url>" for p in PAGES)
    open(os.path.join(out, "sitemap.xml"), "w").write(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
    # wrangler 上传 docs/ 时跳过这些：exFAT 磁盘上每个文件都有 macOS 的 ._ 元数据副本，不能发布出去
    open(os.path.join(out, ".assetsignore"), "w").write("._*\n.DS_Store\n.nojekyll\n")
    json.dump(data, open(os.path.join(out, "demo-data.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    size = os.path.getsize(os.path.join(out, "demo-data.json")) // 1024
    print(f"演示版已生成：{out}（{len(data)} 份接口数据，demo-data.json {size} KB）")


OPTIONAL = (("/api/eia", lambda: s.eia(), "EIA 能源库存"), ("/api/macro", lambda: s.macro(), "宏观利率"),
            ("/api/southbound", lambda: s.southbound(), "港股通南向资金"))


def grouped(errs):
    """{项: 错误} → “a、b、c：同一个错误；d：另一个错误”，同样的错误只写一次"""
    by = {}
    for k, e in errs.items():
        by.setdefault(e, []).append(k)
    return "；".join(f"{'、'.join(ks)}：{e}" for e, ks in by.items())


def optional_problems(d):
    """非核心数据（EIA、宏观、南向资金）缺了哪些：不拦发布，只给出警告文字"""
    out = []
    for key, _, name in OPTIONAL:
        v = d.get(key) or {}
        errs = v.get("errors") or {}
        if v.get("error"):
            out.append(f"{name}整项缺失：{v['error']}")
        elif key == "/api/eia" and len(v.get("series") or []) < len(s.EIA_SERIES):
            out.append(f"{name}缺 {len(s.EIA_SERIES) - len(v.get('series') or [])} 项（共 {len(s.EIA_SERIES)} 项）：" + grouped(errs))
        elif key == "/api/southbound" and errs:
            out.append(f"{name}有 {len(errs)} 个交易日没取到：" + grouped(dict(sorted(errs.items()))))
        elif errs:
            out.append(f"{name}缺 {len(errs)} 项：" + grouped(errs))
    return out


def quality_problems(d):
    """核心数据至少要有大部分：行情、自选、品种详情、新闻、COT。南向资金、EIA（公共 DEMO_KEY 常被用完）等失败不拦，页面会显示各自的错误"""
    m = d.get("/api/market") or {}
    quotes = [x for x in m.get("indices", []) + m.get("commods", []) if x.get("price") is not None]
    rows = [r for r in d.get("/api/watchlist/refresh") or [] if not r.get("error")]
    checks = (("行情", len(quotes), 10), ("自选", len(rows), 4), ("品种详情", sum(k.startswith("detail|") for k in d), 12),
              ("大宗商品新闻", len((d.get("/api/news") or {}).get("items", [])), 30),
              ("科技新闻", len((d.get("/api/technews") or {}).get("items", [])), 30),
              ("COT", len((d.get("/api/cot") or {}).get("markets", [])), 3))
    return [f"{name}只有 {n} 项（至少需要 {need}）" for name, n, need in checks if n < need]


def record():
    now = int(time.time())
    data = {"generated": now}
    print("行情 / 市场总览…")
    data["/api/market"] = s.market()
    data["/api/ticker"] = []
    for sym in TICKER:
        x = s.quote_summary(sym)
        data["/api/ticker"].append({"sym": sym, "name": x["name"], "price": x["price"], "chg1d": x["chg1d"]})
    print("自选（默认列表）…")
    data["/api/watchlist"] = s.watchlist()
    data["/api/watchlist/refresh"] = s.refresh_watchlist()
    print("品种详情…")
    syms = {w["sym"] for w in data["/api/watchlist"]} | set(s.INDICES) | set(s.COMMODS)
    for sym in sorted(syms):
        try:
            data[f"detail|{sym}"] = s.detail(sym)
        except Exception as e:  # noqa: BLE001 — 个别品种失败就不放进演示
            print("  跳过", sym, e)
    print("量化实验室…")
    for sym in sorted(syms):
        for st in s.STRATEGIES:
            try:
                data[f"backtest|{sym}|{st}"] = s.backtest(sym, st, "5y")
            except Exception as e:  # noqa: BLE001
                print("  跳过回测", sym, st, e)
        try:
            data[f"signals|{sym}"] = s.signals(sym)
        except Exception as e:  # noqa: BLE001
            print("  跳过预测检验", sym, e)
        try:
            data[f"forecast|{sym}"] = s.forecast(sym)
        except Exception as e:  # noqa: BLE001
            print("  跳过统计区间", sym, e)
    print("相关性…")
    for days in s.CORR_DAYS:
        data[f"corr|{days}"] = s.corr(days)
    print("COT / EIA / 宏观…")
    data["/api/cot"] = s.cot()
    for key, fn, _ in OPTIONAL:  # 非核心数据整项取不到时也继续：记下错误，页面显示“暂时不可用”
        try:
            data[key] = fn()
        except Exception as e:  # noqa: BLE001
            data[key] = {"error": str(e)[:200]}
    print("新闻…")
    data["/api/news"] = s.news()
    data["/api/technews"] = s.tech_news()
    data["/api/news/accuracy"] = s.news_accuracy()
    data["/api/news/alerts"] = s.news_alert_status()
    data["/api/digest"] = s.digest_status()
    data["/api/portfolio"] = s.portfolio()  # 临时目录里没有持仓：录到的是空列表
    data["/api/managers"] = s.managers()
    data["/api/status"] = s.source_status()
    data["/api/config"] = {k: False for k in s.KEY_FIELDS}
    data["/api/alerts"] = {**s.alert_settings(), "last_run": None, "last_error": None, "running": False, "skipped": [], "next_run": None, "history": []}
    data["/api/version"] = {"version": s.VERSION, "started": now, "server_mtime": now - 60, "static_mtime": now - 60, "port": 8767, "platform": "demo",
                            "autostart": False, "log": "—"}
    return s.finite(data)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
