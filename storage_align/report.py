"""HTML 报告：每台虚拟机一页卡片 —— 各层堆叠图（歪的位置标红）、
写入放大迁移前后对比、迁移步骤；另有汇总表、验收对账表、朴素方法对照。"""
import html
from .model import human, SECTOR

OK, BAD = '#2a9d8f', '#e63946'


def _esc(s):
    return html.escape(str(s))


def _bar(value, maxv, color, label):
    w = 4 + (value / maxv * 96 if maxv else 0)
    return (f'<div class="barrow"><div class="bar" style="width:{w:.1f}%;'
            f'background:{color}"></div><span>{_esc(label)}</span></div>')


def _ladder_svg(al):
    """各层堆叠对齐图：左条带窗口（格=条带单元），右 32KiB 窗口（格=4KiB 物理扇区）。"""
    layers = al['layers']
    sw = al['sw'] or 64 * 1024
    chunk = al['chunk'] or SECTOR
    W1, W2 = sw, 32 * 1024
    rowh, top = 26, 34
    x1, w1, x2, w2 = 200, 300, 540, 300
    h = top + rowh * len(layers) + 8
    out = [f'<svg width="860" height="{h}" class="ladder">']
    out.append(f'<text x="{x1}" y="16" class="ax">条带窗口（{human(sw)}，格={human(chunk)}）</text>')
    out.append(f'<text x="{x2}" y="16" class="ax">32KiB 窗口（格=4KiB 物理扇区）</text>')

    def grid(x0, w, win, step):
        n = win // step
        for i in range(n + 1):
            gx = x0 + i * w / n
            out.append(f'<line x1="{gx:.1f}" y1="{top - 6}" x2="{gx:.1f}" '
                       f'y2="{h - 8}" class="grid"/>')

    grid(x1, w1, W1, chunk)
    grid(x2, w2, W2, SECTOR)
    for i, l in enumerate(layers):
        y = top + i * rowh + rowh // 2
        bad4 = l['rem4k'] != 0
        badsw = l['remsw'] not in (None, 0)
        out.append(f'<text x="8" y="{y + 4}" class="lbl">{_esc(l["name"])}</text>')
        for (x0, w, win, bad, rem) in ((x1, w1, W1, badsw, l['remsw']),
                                       (x2, w2, W2, bad4, l['rem4k'])):
            cx = x0 + (l['abs'] % win) / win * w
            color = BAD if bad else OK
            tip = (f"{l['name']}\n绝对位置 {l['abs']:,}B\n窗口内余数 "
                   f"{rem if rem is not None else 0}B")
            out.append(f'<circle cx="{cx:.1f}" cy="{y}" r="6" fill="{color}">'
                       f'<title>{_esc(tip)}</title></circle>')
            out.append(f'<line x1="{cx:.1f}" y1="{y - 9}" x2="{cx:.1f}" y2="{y + 9}" '
                       f'stroke="{color}" stroke-width="1.5"/>')
    out.append('</svg>')
    return ''.join(out)


def _layer_table(al):
    rows = []
    for l in al['layers']:
        rem4 = f"{l['rem4k']}B" if l['rem4k'] else '0'
        rems = '—' if l['remsw'] is None else (f"{l['remsw']}B" if l['remsw'] else '0')
        bad = l['rem4k'] != 0 or l['remsw'] not in (None, 0)
        verdict = ('<span class="bad">未对齐</span>' if bad
                   else '<span class="ok">对齐</span>')
        rows.append(f'<tr><td>{_esc(l["name"])}</td><td>{human(l["offset"])}</td>'
                    f'<td>{l["abs"]:,}</td><td>{_esc(l["block"])}</td>'
                    f'<td>{rem4}</td><td>{rems}</td><td>{verdict}</td></tr>')
    return ('<table class="t"><tr><th>层（自顶向下）</th><th>本层偏移</th>'
            '<th>绝对位置(B)</th><th>块/条带</th><th>4KiB 余数</th>'
            '<th>条带余数</th><th>判定</th></tr>' + ''.join(rows) + '</table>')


def _vm_card(r):
    al, st, tw = r['al'], r['stats'], r['twin_stats']
    parts = [f'<div class="card" id="{r["cfg"].name}">']
    parts.append(f'<h3>{_esc(r["cfg"].name)} '
                 f'<small>{_esc(r["cfg"].host)} · {_esc(r["cfg"].desc)}</small></h3>')
    if al['tags']:
        parts.append('<div class="tags">' + '；'.join(_esc(t) for t in al['tags']) + '</div>')
    fc = al['first_crooked']
    parts.append('<p>从哪层开始歪：<b>%s</b>　客户机写入放大：<b>%.2f×</b> → 迁移后 <b>%.2f×</b>'
                 '（物理 IO 总量预计下降 %.0f%%）</p>'
                 % (_esc(fc) if fc else '各层均对齐', st.wa, tw.wa,
                    (1 - tw.total / st.total) * 100 if st.total else 0))
    parts.append(_ladder_svg(al))
    parts.append(_layer_table(al))
    # 负载统计
    parts.append('<table class="t"><tr><th>负载</th><th>理想写扇区</th><th>实际写扇区</th>'
                 '<th>多读扇区(RMW)</th><th>跨条带</th><th>校验重算</th><th>写入放大</th></tr>'
                 f'<tr><td>{len(st.records)} 次数据库写</td><td>{st.ideal}</td>'
                 f'<td>{st.writes}</td><td>{st.reads}</td><td>{st.stripes}</td>'
                 f'<td>{st.parity_ops}</td><td><b>{st.wa:.2f}×</b></td></tr></table>')
    # 最惨的三次写
    worst = sorted(st.records, key=lambda x: x['reads'] + x['writes'], reverse=True)[:3]
    rows = ''.join(
        f'<tr><td>@{w["off"]:,}</td><td>{human(w["size"])}</td><td>{w["writes"]}</td>'
        f'<td>{w["reads"]}</td><td>{w["stripes"]}</td><td>{w["parity"]}</td></tr>'
        for w in worst)
    parts.append('<details><summary>单次写代价最高的 3 次</summary>'
                 '<table class="t"><tr><th>客户机偏移</th><th>大小</th><th>写扇区</th>'
                 '<th>读扇区</th><th>跨条带</th><th>校验重算</th></tr>'
                 f'{rows}</table></details>')
    # 迁移步骤
    parts.append('<h4>迁移步骤</h4><ol class="steps">')
    for s in r['steps']:
        badge = ('<span class="online">在线</span>' if s['online']
                 else '<span class="offline">停机</span>')
        cp = f'，拷贝 {human(s["copy"])}' if s['copy'] else ''
        note = f' <small>{_esc(s["note"])}</small>' if s['note'] else ''
        parts.append(f'<li>{badge} <b>{_esc(s["layer"])}</b>：{_esc(s["action"])}{cp}{note}</li>')
    parts.append('</ol>')
    # 前后对比条
    mx = max(st.wa, tw.wa, 1.0)
    parts.append('<div class="cmp">'
                 + _bar(st.wa, mx, BAD, f'迁移前 {st.wa:.2f}×（读{st.reads}+写{st.writes} 扇区）')
                 + _bar(tw.wa, mx, OK, f'迁移后 {tw.wa:.2f}×（读{tw.reads}+写{tw.writes} 扇区）')
                 + '</div>')
    parts.append('</div>')
    return ''.join(parts)


CSS = """
body{font-family:-apple-system,"PingFang SC",sans-serif;margin:24px;color:#222;max-width:920px}
h1{font-size:22px}h2{font-size:18px;margin-top:36px;border-bottom:2px solid #ddd;padding-bottom:4px}
h3{font-size:16px;margin-bottom:4px}h4{margin:10px 0 4px}
small{color:#666;font-weight:normal}
table.t{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}
table.t th,table.t td{border:1px solid #ddd;padding:4px 8px;text-align:left}
table.t th{background:#f4f4f4}
.card{border:1px solid #ddd;border-radius:8px;padding:14px 18px;margin:18px 0;box-shadow:0 1px 3px #eee}
.tags{background:#fff3cd;border:1px solid #ffe08a;border-radius:6px;padding:6px 10px;margin:6px 0;font-size:13px}
.ok{color:#2a9d8f;font-weight:bold}.bad{color:#e63946;font-weight:bold}
.online{background:#2a9d8f;color:#fff;border-radius:4px;padding:1px 6px;font-size:12px}
.offline{background:#e63946;color:#fff;border-radius:4px;padding:1px 6px;font-size:12px}
.steps li{margin:4px 0;font-size:14px}
.barrow{position:relative;height:20px;background:#f0f0f0;border-radius:4px;margin:4px 0}
.barrow .bar{height:100%;border-radius:4px;opacity:.85}
.barrow span{position:absolute;left:8px;top:1px;font-size:12px;color:#111}
svg.ladder .grid{stroke:#ccc;stroke-width:1}
svg.ladder .lbl{font-size:12px}
svg.ladder .ax{font-size:11px;fill:#666}
details{font-size:13px;margin:6px 0}
.summary{display:flex;gap:14px;flex-wrap:wrap}
.kpi{border:1px solid #ddd;border-radius:8px;padding:10px 16px;font-size:14px}
.kpi b{font-size:20px;display:block}
"""


def render(results, accept_rows, naive_rows, path, meta):
    n = len(results)
    mis = sum(1 for r in results if not (r['al']['aligned_4k'] and r['al']['aligned_stripe']))
    io_b = sum(r['stats'].total for r in results)
    io_a = sum(r['twin_stats'].total for r in results)
    all_match = all(m for _, m in accept_rows)
    naive_bad = sum(1 for r in naive_rows if r['disagree'])

    doc = ['<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">',
           '<title>分层存储对齐检查与迁移规划</title>',
           f'<style>{CSS}</style></head><body>']
    doc.append('<h1>分层存储对齐检查与迁移规划报告</h1>')
    doc.append(f'<p><small>种子 {meta["seed"]} · {meta["n"]} 台虚拟机 · 负载：'
               f'90×8KiB 随机 + 30×4KiB 随机 + 12×16KiB 顺序日志 / 台</small></p>')
    doc.append('<div class="summary">'
               f'<div class="kpi"><b>{n}</b>虚拟机总数</div>'
               f'<div class="kpi"><b>{mis}</b>存在不对齐</div>'
               f'<div class="kpi"><b>{io_b} → {io_a}</b>物理扇区 IO（迁移前→后）</div>'
               f'<div class="kpi"><b>{(1 - io_a / io_b) * 100:.0f}%</b>预计 IO 总量下降</div>'
               f'<div class="kpi"><b>{"全部一致 ✓" if all_match else "有不一致 ✗"}</b>'
               f'解析 vs 逐扇区仿真对账</div>'
               f'<div class="kpi"><b>{naive_bad}</b>朴素判断（只看分区起点）误判台数</div>'
               '</div>')

    # 汇总表
    doc.append('<h2>每台虚拟机一览</h2><table class="t"><tr><th>虚拟机</th><th>宿主</th>'
               '<th>从哪层开始歪</th><th>迁移前 WA</th><th>迁移后 WA</th><th>IO 下降</th>'
               '<th>朴素判断</th><th>实际</th></tr>')
    for r in results:
        al = r['al']
        st, tw = r['stats'], r['twin_stats']
        fc = al['first_crooked'] or ('条带层错位' if not al['aligned_stripe'] else '—')
        real = al['aligned_4k'] and al['aligned_stripe']
        naive = r['naive']
        nv = '<span class="ok">对齐</span>' if naive else '<span class="bad">未对齐</span>'
        rv = '<span class="ok">对齐</span>' if real else '<span class="bad">未对齐</span>'
        mark = ' ⚠️' if naive != real else ''
        drop = (1 - tw.total / st.total) * 100 if st.total else 0
        doc.append(f'<tr><td><a href="#{r["cfg"].name}">{r["cfg"].name}</a></td>'
                   f'<td>{_esc(r["cfg"].host)}</td><td>{_esc(fc)}</td>'
                   f'<td>{st.wa:.2f}×</td><td>{tw.wa:.2f}×</td><td>{drop:.0f}%</td>'
                   f'<td>{nv}{mark}</td><td>{rv}</td></tr>')
    doc.append('</table>')

    # 验收对账
    doc.append('<h2>验收①：解析计算 vs 逐扇区仿真</h2>'
               '<p>同一负载分别用区间算术引擎和逐 512B 扇区仿真引擎各算一遍，'
               '读/写物理扇区数要求逐个相等。</p>'
               '<table class="t"><tr><th>虚拟机</th><th>解析（读/写）</th>'
               '<th>仿真（读/写）</th><th>一致</th></tr>')
    for name, m in accept_rows:
        r = next(x for x in results if x['cfg'].name == name)
        a, b = r['stats'], r['brute']
        doc.append(f'<tr><td>{name}</td><td>{a.reads} / {a.writes}</td>'
                   f'<td>{b.reads} / {b.writes}</td>'
                   f'<td>{"<span class=ok>✓</span>" if m else "<span class=bad>✗</span>"}</td></tr>')
    doc.append('</table>')

    # 朴素对照
    doc.append('<h2>验收②：与"只看分区起始位置"的朴素做法对比</h2>'
               '<p>朴素做法只检查分区起点是否 4KiB 对齐；本工具自顶向下换算所有层。</p>'
               '<table class="t"><tr><th>虚拟机</th><th>朴素判断</th><th>本工具判断</th>'
               '<th>差异原因</th></tr>')
    for r in naive_rows:
        doc.append(f'<tr><td>{r["name"]}</td><td>{r["naive_t"]}</td>'
                   f'<td>{r["real_t"]}</td><td>{_esc(r["why"])}</td></tr>')
    doc.append('</table>')

    doc.append('<h2>每台虚拟机详情</h2>')
    for r in results:
        doc.append(_vm_card(r))
    doc.append('</body></html>')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(doc))
