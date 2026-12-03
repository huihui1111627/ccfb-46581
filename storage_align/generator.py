"""测试数据生成：若干台宿主、几十台虚拟机。

覆盖：老式 MBR(63扇区) / 现代 GPT(1MiB) / 扩容后柱面边界分区 / 中间一层 LUKS 加密 /
稀疏虚拟盘不同内部块与头长 / RAID5、RAID6、单盘 / 各层块大小不一。
"""
import random
from .model import (DiskCfg, RaidCfg, LuksCfg, LvmCfg, VdiskCfg, Partition,
                    FsCfg, VmCfg)
from .analysis import CYLINDER, LEGACY_LBA63

MIB = 1 << 20
GIB = 1 << 30


def _hosts():
    """四台宿主，阵列/加密/卷管理配置各不相同。"""
    h = []
    # H1：老 RAID5（5盘 64KiB 条带单元），无加密，老 LVM（pe_start 192KiB）
    h.append(dict(name='host-01 老RAID5',
                  raid=RaidCfg([DiskCfg(f'h1-d{i}') for i in range(5)], 64 * 1024, 1),
                  luks=None, lvm=LvmCfg(192 * 1024, 4 * MIB),
                  disk=None))
    # H2：RAID6（8盘 128KiB）+ LUKS（标准 2MiB payload）
    h.append(dict(name='host-02 RAID6+LUKS',
                  raid=RaidCfg([DiskCfg(f'h2-d{i}') for i in range(8)], 128 * 1024, 2),
                  luks=LuksCfg(2 * MIB, 512), lvm=LvmCfg(1 * MIB, 4 * MIB),
                  disk=None))
    # H3：单盘 4Kn，无阵列无加密
    h.append(dict(name='host-03 单盘',
                  raid=None, luks=None, lvm=LvmCfg(1 * MIB, 4 * MIB),
                  disk=DiskCfg('h3-d0')))
    # H4：RAID5（4+1，256KiB）+ LUKS（payload 2056 扇区，当年手工指定，歪 512B）
    h.append(dict(name='host-04 RAID5+LUKS(怪偏移)',
                  raid=RaidCfg([DiskCfg(f'h4-d{i}') for i in range(5)], 256 * 1024, 1),
                  luks=LuksCfg(2056 * 512, 512), lvm=LvmCfg(1 * MIB, 4 * MIB),
                  disk=None))
    return h


def _partition_profile(rng, kind, capacity):
    """返回 (主分区, 额外表, 文件系统, 描述)。"""
    if kind == 'legacy':
        p = Partition('p1', LEGACY_LBA63, capacity - LEGACY_LBA63, 'MBR')
        fs = FsCfg(rng.choice([1024, 2048, 4096]), 0, 'ext3')
        return p, [], fs, '老式 MBR，分区从第 63 扇区起'
    if kind == 'expanded':
        # 早年建的 p1，后来扩容磁盘，用老工具按柱面边界加了 p2（数据库在 p2）
        p1 = Partition('p1', 1 * MIB, 500 * GIB, 'GPT')
        k = (p1.start + p1.size) // CYLINDER + 1
        while k % 8 == 0:            # 保证落在 4KiB 错位的柱面边界上
            k += 1
        p2 = Partition('p2', k * CYLINDER, 200 * GIB, 'GPT')
        return p2, [p1], FsCfg(4096, 0, 'xfs'), '扩容后新增分区按老式柱面边界对齐'
    # modern
    p = Partition('p1', 1 * MIB, capacity - 2 * MIB, 'GPT')
    return p, [], FsCfg(4096, 0, 'ext4'), '现代 GPT，1MiB 对齐'


def generate(seed=7, n_vms=36):
    rng = random.Random(seed)
    hosts = _hosts()
    kinds = ['legacy', 'modern', 'expanded', 'modern', 'legacy', 'expanded']
    # 虚拟盘文件头长度（真实世界里各种格式都有；注意 63 扇区分区 + 512B 头
    # 恰好凑成 32KiB 的"负负得正"情形也包含在内）
    headers = {'legacy': [512, 1024, 4096, 1536, 8704],
               'modern': [1 * MIB, 4096, 512, 1024],
               'expanded': [4096, 512, 1 * MIB, 2048]}
    vms = []
    for i in range(n_vms):
        host = hosts[i % len(hosts)]
        kind = kinds[i % len(kinds)]
        used = rng.randrange(30, 300) * GIB
        capacity = used * 2 + 20 * GIB
        part, extra, fs, desc = _partition_profile(rng, kind, capacity)
        header = rng.choice(headers[kind])
        vdisk = VdiskCfg(
            header=header,
            block=rng.choice([64 * 1024, 128 * 1024, 1 * MIB]),
            zero_fill=rng.random() < 0.4,
            extent_base=rng.randrange(0, 1 << 22) * 4096,   # 4KiB 簇对齐，但不一定条带对齐
            capacity=capacity)
        lvm = LvmCfg(host['lvm'].pe_start, host['lvm'].pe_size,
                     lv_start_pe=rng.choice([0, 0, 0, 3]))   # 个别 LV 不在 PE0
        vm = VmCfg(
            name=f'vm-{i + 1:02d}', host=host['name'],
            fs=fs, partition=part, vdisk=vdisk, lvm=lvm,
            luks=host['luks'], raid=host['raid'],
            disk=host['disk'] or DiskCfg('unused'),
            used_bytes=used,
            allocated_bytes=int(used * rng.uniform(1.05, 1.3)),
            extra_partitions=extra)
        vm.desc = desc
        vms.append(vm)
    return vms
