"""对齐分析：把每一层的起始位置换算到物理扇区坐标，找出从哪一层开始歪。"""
from .model import SECTOR, VmCfg, human

LEGACY_LBA63 = 63 * 512            # 老式 MBR 第一分区
CYLINDER = 255 * 63 * 512          # 老式柱面边界（255磁头/63扇区）


def analyze(cfg: VmCfg):
    c = cfg
    sw = c.raid.stripe_width if c.raid else None
    chunk = c.raid.chunk if c.raid else None
    disk_off = (c.raid.disks[0].data_offset if c.raid else c.disk.data_offset)

    # 自顶向下每一层的"自身偏移"（本层起点在下一层坐标里的位置）
    ds = [('客户机文件系统', c.fs.offset, f'{human(c.fs.block)} 块'),
          (f'分区（{c.partition.table} {c.partition.name}）', c.partition.start, '512B LBA'),
          ('虚拟磁盘文件（头+内部块）', c.vdisk.header, f'{human(c.vdisk.block)} 分配块'),
          ('宿主卷上的文件数据区', c.vdisk.extent_base, '4KiB 簇'),
          ('LVM 逻辑卷', c.lvm.lv_offset, f'{human(c.lvm.pe_size)} PE')]
    if c.luks:
        ds.append(('LUKS 加密层', c.luks.payload_offset, f'{c.luks.sector}B 加密扇区'))
    if c.raid:
        ds.append((f'RAID{c.raid.level} 条带层', 0,
                   f'{human(chunk)} 条带单元 × {c.raid.data_disks}'))
    ds.append(('物理盘', disk_off, f'{c.disk.sector // 1024}KiB 扇区'))

    # 绝对位置 = 本层及以下各层偏移之和（RAID 逻辑坐标 + 盘内保留区）
    layers = []
    acc = 0
    abs_of = {}
    for name, d, blk in reversed(ds):
        acc += d
        abs_of[name] = acc
    for name, d, blk in ds:
        a = abs_of[name]
        layers.append(dict(
            name=name, offset=d, abs=a, block=blk,
            rem4k=a % SECTOR,
            remsw=(a % sw) if sw else None,
        ))

    # 哪一层"引入"了歪：自身偏移不是 4KiB 整数倍的最顶层
    contrib4k = [l['name'] for l in layers if l['offset'] % SECTOR != 0]
    contribsw = [l['name'] for l in layers if sw and l['offset'] % sw != 0]
    first_crooked = contrib4k[0] if contrib4k else None

    # 特征识别
    tags = []
    p = c.partition
    if p.table == 'MBR' and p.start == LEGACY_LBA63:
        tags.append('老式 MBR 分区从第 63 扇区开始（XP/2003 时代遗留，32256B 不是 4KiB 整数倍）')
    elif p.start % CYLINDER == 0 and p.start % SECTOR != 0:
        tags.append('按老式柱面（255磁头/63扇区）边界对齐的分区，对 4KiB 物理扇区错位')
    if p.table == 'MBR' and p.start != LEGACY_LBA63 and p.start % SECTOR != 0 \
            and p.start % CYLINDER != 0:
        tags.append('非标准 MBR 分区起始位置')
    if c.vdisk.header % SECTOR != 0:
        tags.append(f'虚拟盘文件头 {human(c.vdisk.header)} 不是 4KiB 整数倍，'
                    f'客户机数据整体平移 {c.vdisk.header % SECTOR}B')
    if c.luks and c.luks.payload_offset % SECTOR != 0:
        tags.append('LUKS 数据区偏移非 4KiB 对齐（疑似手工 --align-payload 或旧版默认值）')

    a_top = layers[0]['abs']
    return dict(
        layers=layers, sw=sw, chunk=chunk,
        first_crooked=first_crooked,
        contrib4k=contrib4k, contribsw=contribsw,
        tags=tags,
        aligned_4k=(a_top % SECTOR == 0),
        aligned_stripe=(a_top % sw == 0) if sw else True,
        top_abs=a_top,
    )


def naive_verdict(cfg: VmCfg):
    """对照组：只看分区起始位置的朴素判断。"""
    return cfg.partition.start % SECTOR == 0
