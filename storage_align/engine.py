"""两个独立的写入代价计算引擎。

AnalyticEngine：区间算术。客户机写入逐层换算成 RAID 逻辑区间，按条带做
区间合并后直接用 floor/ceil 算出覆盖的物理扇区数、校验读改写次数。

BruteForceEngine：逐扇区仿真。把每次写拆成 512 字节小扇区，逐个点映射到
物理盘的 4KiB 扇区集合并去重计数，条带是否写满靠数覆盖的小扇区个数判断。

两者实现路径完全不同，验收时要求对同一负载算出的读/写扇区数逐个相等。
"""
from .model import (SECTOR, GUEST_SECTOR, VmCfg, point_to_disk)


def _merge(intervals):
    """合并重叠/相邻的 (a, b) 区间。"""
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


class _Base:
    def __init__(self, cfg: VmCfg):
        self.cfg = cfg
        self.allocated = set()     # 虚拟盘内部块分配状态（稀疏按需增长）
        self.reads = 0             # 物理 4KiB 扇区读（校验读改写）
        self.writes = 0            # 物理 4KiB 扇区写（含校验）
        self.parity_ops = 0        # 校验重算次数
        self.stripes = 0           # 跨条带总数
        self.ideal = 0             # 理想写扇区数（负载字节量 / 4KiB）
        self.records = []          # 每次写的明细
        if cfg.luks:
            assert cfg.luks.payload_offset % cfg.luks.sector == 0

    # -- 两个引擎共享的"换算规则"（层叠偏移），但各自独立实现落盘计数 --
    def _fs_window(self, off, size):
        """文件系统层：子块写放大到整块（脏块整块回写）。"""
        fsb = self.cfg.fs.block
        return (off // fsb) * fsb, -(-(off + size) // fsb) * fsb

    def _file_window(self, a, b):
        """分区 + 虚拟盘文件头：换算到虚拟盘文件坐标。"""
        c = self.cfg
        base = c.fs.offset + c.partition.start + c.vdisk.header
        return a + base, b + base

    def _host_shift(self):
        """文件坐标 -> RAID 逻辑坐标的总平移（extent + LVM + LUKS）。"""
        c = self.cfg
        return (c.vdisk.extent_base + c.lvm.lv_offset
                + (c.luks.payload_offset if c.luks else 0))

    @property
    def total(self):
        return self.reads + self.writes

    @property
    def wa(self):
        return self.total / self.ideal if self.ideal else 1.0

    def _finish(self, rec, off, size):
        self.reads += rec['reads']
        self.writes += rec['writes']
        self.parity_ops += rec['parity']
        self.stripes += rec['stripes']
        self.ideal += -(-size // SECTOR)
        rec['off'] = off
        rec['size'] = size
        self.records.append(rec)


class AnalyticEngine(_Base):
    """区间算术引擎。"""

    def submit(self, off, size):
        c = self.cfg
        a, b = self._fs_window(off, size)
        fa, fb = self._file_window(a, b)
        B = c.vdisk.block
        ranges = [(fa, fb)]
        # 稀疏虚拟盘：首次写到的内部块按需分配，必要时整块清零写
        for idx in range(fa // B, (fb - 1) // B + 1):
            if idx not in self.allocated:
                self.allocated.add(idx)
                if c.vdisk.zero_fill:
                    ranges.append((idx * B, (idx + 1) * B))
        ranges = _merge(ranges)
        shift = self._host_shift()
        ranges = [(x + shift, y + shift) for x, y in ranges]
        if c.luks:  # 加密层：按加密扇区取整
            ls = c.luks.sector
            ranges = _merge([((x // ls) * ls, -(-y // ls) * ls) for x, y in ranges])
        self._finish(self._account(ranges), off, size)

    def _account(self, ranges):
        c = self.cfg
        rec = dict(reads=0, writes=0, parity=0, stripes=0)
        if c.raid is None:
            do = c.disk.data_offset
            secs = [((x + do) // SECTOR, (y + do - 1) // SECTOR + 1) for x, y in ranges]
            rec['writes'] = sum(b2 - a2 for a2, b2 in _merge(secs))
            return rec
        r = c.raid
        sw = r.stripe_width
        psec = (r.chunk // SECTOR) * r.parity
        do = r.disks[0].data_offset
        per_stripe = {}
        for x, y in ranges:
            for s in range(x // sw, (y - 1) // sw + 1):
                lo, hi = max(x, s * sw), min(y, (s + 1) * sw)
                st = per_stripe.setdefault(s, {'covered': 0, 'iv': {}})
                st['covered'] += hi - lo
                pos = lo
                while pos < hi:
                    co = pos % r.chunk
                    ln = min(r.chunk - co, hi - pos)
                    ci = (pos % sw) // r.chunk
                    from .model import data_disk_of
                    d = data_disk_of(r, s, ci)
                    a2 = do + s * r.chunk + co
                    st['iv'].setdefault(d, []).append((a2, a2 + ln))
                    pos += ln
        rec['stripes'] = len(per_stripe)
        for s, st in per_stripe.items():
            touched = 0
            for d, ivs in st['iv'].items():
                for a2, b2 in _merge(ivs):
                    touched += (b2 - 1) // SECTOR - a2 // SECTOR + 1
            full = st['covered'] == sw
            rec['writes'] += touched + psec
            rec['parity'] += 1
            if not full:  # 部分条带：读旧数据 + 读旧校验，再写校验
                rec['reads'] += touched + psec
        return rec


class BruteForceEngine(_Base):
    """逐 512B 扇区仿真引擎：每个小扇区独立映射、集合并集计数。"""

    def submit(self, off, size):
        c = self.cfg
        a, b = self._fs_window(off, size)
        fa, fb = self._file_window(a, b)
        B = c.vdisk.block
        units = set(range(fa // GUEST_SECTOR, (fb - 1) // GUEST_SECTOR + 1))
        for idx in range(fa // B, (fb - 1) // B + 1):
            if idx not in self.allocated:
                self.allocated.add(idx)
                if c.vdisk.zero_fill:
                    units.update(range(idx * B // GUEST_SECTOR,
                                       (idx + 1) * B // GUEST_SECTOR))
        shift = self._host_shift()
        ls = c.luks.sector if c.luks else GUEST_SECTOR
        touched = set()            # (盘号, 物理扇区号)
        stripe_units = {}          # 条带 -> 覆盖到的条带内 512B 单元集合
        stripe_secs = {}           # 条带 -> (盘号, 物理扇区号) 集合
        sw = c.raid.stripe_width if c.raid else None
        for u in units:
            r0 = u * GUEST_SECTOR + shift
            q0 = (r0 // ls) * ls   # 加密扇区取整后逐小扇区展开
            for r2 in range(q0, q0 + ls, GUEST_SECTOR):
                if c.raid is None:
                    touched.add((0, (r2 + c.disk.data_offset) // SECTOR))
                else:
                    s, d, doff = point_to_disk(c.raid, r2)
                    sec = (doff + c.raid.disks[0].data_offset) // SECTOR
                    touched.add((d, sec))
                    stripe_units.setdefault(s, set()).add((r2 % sw) // GUEST_SECTOR)
                    stripe_secs.setdefault(s, set()).add((d, sec))
        rec = dict(reads=0, writes=0, parity=0, stripes=0)
        if c.raid is None:
            rec['writes'] = len(touched)
        else:
            psec = (c.raid.chunk // SECTOR) * c.raid.parity
            rec['stripes'] = len(stripe_units)
            for s, uset in stripe_units.items():
                dsec = len(stripe_secs[s])
                full = len(uset) == sw // GUEST_SECTOR
                rec['writes'] += dsec + psec
                rec['parity'] += 1
                if not full:
                    rec['reads'] += dsec + psec
        self._finish(rec, off, size)
