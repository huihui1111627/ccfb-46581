"""业务写入负载：数据库型 —— 8KiB 数据页随机写 + 4KiB 随机写 + 16KiB 顺序日志写。

数据库按页对齐写（8KiB 写在 8KiB 边界上），因此客户机内部本身是整齐的；
物理层是否错位完全取决于下面各层的平移——这正是要测的东西。
"""
import random


def make_workload(rng: random.Random, cfg, n8k=90, n4k=30, njournal=12):
    region = min(cfg.partition.size, cfg.used_bytes)
    writes = []
    for _ in range(n8k):
        off = rng.randrange(0, max(1, (region - 8192) // 8192)) * 8192
        writes.append((off, 8192))
    for _ in range(n4k):
        off = rng.randrange(0, max(1, (region - 4096) // 4096)) * 4096
        writes.append((off, 4096))
    j = rng.randrange(0, max(1, (region - 16 * 16384) // 16384)) * 16384
    for i in range(njournal):
        writes.append((j + i * 16384, 16384))
    rng.shuffle(writes)
    return writes
