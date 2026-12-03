"""验收测试：
1. 每台虚拟机：解析引擎与逐扇区仿真引擎的读/写物理扇区数必须逐个相等；
2. 朴素判断（只看分区起点）与本工具的全层判断做对照，确认存在被朴素做法误判的样本；
3. 迁移后的孪生布局必须完全对齐且写放大不高于迁移前。
"""
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from storage_align.generator import generate
from storage_align.workload import make_workload
from storage_align.analysis import analyze, naive_verdict
from storage_align.engine import AnalyticEngine, BruteForceEngine
from storage_align.migration import build_twin


def _run_pair(vm, wl):
    a = AnalyticEngine(vm)
    b = BruteForceEngine(vm)
    for off, size in wl:
        a.submit(off, size)
        b.submit(off, size)
    return a, b


def test_engines_match_per_vm():
    vms = generate(seed=7, n_vms=36)
    assert len(vms) >= 30
    for i, vm in enumerate(vms):
        wl = make_workload(random.Random(7000 + i), vm)
        a, b = _run_pair(vm, wl)
        assert (a.reads, a.writes) == (b.reads, b.writes), (
            f'{vm.name}: 解析({a.reads},{a.writes}) != 仿真({b.reads},{b.writes})')


def test_naive_method_has_disagreements():
    vms = generate(seed=7, n_vms=36)
    disagree = 0
    for vm in vms:
        al = analyze(vm)
        real = al['aligned_4k'] and al['aligned_stripe']
        if naive_verdict(vm) != real:
            disagree += 1
    # 测试数据里必须存在朴素做法看不出来的错位（虚拟盘头/加密层/条带层）
    assert disagree > 0, '测试数据未覆盖朴素方法失效的场景'


def test_twin_aligned_and_not_worse():
    vms = generate(seed=7, n_vms=36)
    for i, vm in enumerate(vms):
        wl = make_workload(random.Random(7000 + i), vm)
        twin = build_twin(vm)
        al = analyze(twin)
        assert al['aligned_4k'] and al['aligned_stripe'], f'{vm.name} 孪生布局仍不对齐'
        a, _ = _run_pair(vm, wl)
        t, _ = _run_pair(twin, wl)
        assert t.total <= a.total, f'{vm.name} 迁移后反而更慢'


if __name__ == '__main__':
    test_engines_match_per_vm()
    print('✓ 双引擎逐台对账一致')
    test_naive_method_has_disagreements()
    print('✓ 朴素方法对照样本存在')
    test_twin_aligned_and_not_worse()
    print('✓ 迁移后布局全部对齐且不劣化')
