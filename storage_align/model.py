"""分层存储模型：物理盘 -> RAID -> LUKS -> LVM -> 宿主卷 -> 虚拟磁盘文件 -> 分区 -> 客户机文件系统。

所有偏移、块大小单位均为字节，取值照真实环境（4KiB 物理扇区、64/128/256KiB 条带单元、
4MiB PE、2MiB LUKS payload、512B/4KiB 加密扇区、63 扇区老式 MBR、1MiB 现代分区等）。
"""
from dataclasses import dataclass, field
from typing import List, Optional

SECTOR = 4096          # 物理扇区（新盘 4Kn）
GUEST_SECTOR = 512     # 客户机侧传统 LBA 扇区


@dataclass
class DiskCfg:
    name: str
    sector: int = SECTOR
    data_offset: int = 0          # 盘片起始保留（阵列元数据区），字节


@dataclass
class RaidCfg:
    disks: List[DiskCfg]
    chunk: int                    # 条带单元（每盘），字节
    parity: int = 1               # 1=RAID5, 2=RAID6

    @property
    def n(self):
        return len(self.disks)

    @property
    def data_disks(self):
        return self.n - self.parity

    @property
    def stripe_width(self):
        return self.chunk * self.data_disks

    @property
    def level(self):
        return 5 if self.parity == 1 else 6


@dataclass
class LuksCfg:
    payload_offset: int           # 数据区起始（头部之后），字节
    sector: int = 512             # 加密扇区大小


@dataclass
class LvmCfg:
    pe_start: int                 # PV 数据区起始
    pe_size: int                  # PE 大小
    lv_start_pe: int = 0          # LV 起始 PE 序号

    @property
    def lv_offset(self):
        return self.pe_start + self.lv_start_pe * self.pe_size


@dataclass
class VdiskCfg:
    header: int                   # 虚拟盘文件头长度（客户机字节0在文件内的偏移）
    block: int                    # 内部按需分配块（qcow2 cluster / VMDK grain）
    zero_fill: bool               # 首次分配是否整块清零写
    extent_base: int              # 文件数据区在宿主卷上的起始位置（extent 基址）
    capacity: int                 # 虚拟盘容量


@dataclass
class Partition:
    name: str
    start: int                    # 分区起始，字节
    size: int
    table: str                    # 'MBR' | 'GPT'


@dataclass
class FsCfg:
    block: int                    # 文件系统块大小
    offset: int = 0               # 数据区在分区内的偏移
    kind: str = 'ext4'


@dataclass
class VmCfg:
    name: str
    host: str
    fs: FsCfg
    partition: Partition
    vdisk: VdiskCfg
    lvm: LvmCfg
    luks: Optional[LuksCfg]
    raid: Optional[RaidCfg]
    disk: DiskCfg                 # 无 RAID 时的单盘
    used_bytes: int               # 文件系统内已用数据量（迁移拷贝量估算用）
    allocated_bytes: int          # 虚拟盘已分配量
    extra_partitions: List[Partition] = field(default_factory=list)


# ---------------- RAID 几何（两个引擎共用的"被测系统"） ----------------

def parity_disks_of(raid: RaidCfg, stripe: int):
    """左对称布局的校验盘位置。"""
    n = raid.n
    p1 = (n - 1) - (stripe % n)
    res = {p1}
    if raid.parity == 2:
        res.add((n - 1) - ((stripe + 1) % n))
    return res


def data_disk_of(raid: RaidCfg, stripe: int, chunk_idx: int) -> int:
    par = parity_disks_of(raid, stripe)
    return [d for d in range(raid.n) if d not in par][chunk_idx]


def point_to_disk(raid: RaidCfg, r: int):
    """RAID 逻辑字节地址 -> (条带号, 盘号, 盘内数据区偏移)。"""
    sw = raid.stripe_width
    s = r // sw
    within = r % sw
    ci = within // raid.chunk
    off = within % raid.chunk
    return s, data_disk_of(raid, s, ci), s * raid.chunk + off


def human(n):
    n = float(n)
    for u in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if abs(n) < 1024 or u == 'TiB':
            return f'{n:.0f} {u}' if u == 'B' else f'{n:.1f} {u}'
        n /= 1024
