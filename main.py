"""主入口：生成测试虚拟机 -> 对齐分析 -> 双引擎对账 -> 迁移规划 -> HTML 报告。"""
import argparse
import random

from storage_align.generator import generate
from storage_align.workload import make_workload
from storage_align.analysis import analyze, naive_verdict
from storage_align.engine import AnalyticEngine, BruteForceEngine
from storage_align.migration import plan, build_twin
from storage_align import report


def run(seed=7, n_vms=36, out='alignment_report.html'):
    vms = generate(seed, n_vms)
    results, accept_rows, naive_rows = [], [], []

    for i, vm in enumerate(vms):
        rng = random.Random(seed * 1000 + i)
        wl = make_workload(rng, vm)

        al = analyze(vm)

        eng = AnalyticEngine(vm)
        for off, size in wl:
            eng.submit(off, size)

        bf = BruteForceEngine(vm)
        for off, size in wl:
            bf.submit(off, size)

        twin = build_twin(vm)
        te = AnalyticEngine(twin)
        for off, size in wl:
            te.submit(off, size)

        steps = plan(vm, al)
        naive = naive_verdict(vm)
        real = al['aligned_4k'] and al['aligned_stripe']

        match = (eng.reads, eng.writes) == (bf.reads, bf.writes)
        accept_rows.append((vm.name, match))

        why = ''
        if naive != real:
            if naive and not real:
                bad = al['contrib4k'] or [f'{n}（条带级）' for n in al['contribsw']]
                why = '分区起点对齐，但 ' + '、'.join(bad[:2]) + ' 引入了错位'
            else:
                why = '分区起点歪，但下方层的偏移恰好把它补回了对齐位置'
        naive_rows.append(dict(name=vm.name, naive=naive, real=real,
                               disagree=naive != real,
                               naive_t='对齐' if naive else '未对齐',
                               real_t='对齐' if real else '未对齐', why=why))

        results.append(dict(cfg=vm, al=al, stats=eng, brute=bf,
                            twin_stats=te, steps=steps, naive=naive))

    report.render(results, accept_rows, naive_rows, out,
                  meta=dict(seed=seed, n=n_vms))

    # 终端摘要
    n_match = sum(1 for _, m in accept_rows if m)
    print(f'虚拟机: {len(results)} 台')
    print(f'验收① 解析 vs 逐扇区仿真: {n_match}/{len(accept_rows)} 台读写数完全一致')
    for name, m in accept_rows:
        if not m:
            print(f'  ✗ {name} 不一致')
    n_dis = sum(1 for r in naive_rows if r['disagree'])
    print(f'验收② 朴素判断（只看分区起点）误判: {n_dis} 台')
    for r in naive_rows:
        if r['disagree']:
            print(f"  ⚠ {r['name']}: 朴素={r['naive_t']} 实际={r['real_t']} — {r['why']}")
    io_b = sum(r['stats'].total for r in results)
    io_a = sum(r['twin_stats'].total for r in results)
    print(f'迁移后物理 IO 总量: {io_b} -> {io_a} 扇区 '
          f'({(1 - io_a / io_b) * 100:.0f}% 下降)')
    print(f'报告已写入 {out}')
    return 0 if n_match == len(accept_rows) else 1


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--vms', type=int, default=36)
    ap.add_argument('--out', default='alignment_report.html')
    a = ap.parse_args()
    raise SystemExit(run(a.seed, a.vms, a.out))
