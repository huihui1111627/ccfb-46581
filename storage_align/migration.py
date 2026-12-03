"""迁移规划：针对每台虚拟机给出挪到对齐布局的步骤，并构造"对齐后的孪生配置"
用于重算写入放大，预估收益。"""
import copy
from math import lcm
from .model import SECTOR, VmCfg, human

MIB = 1 << 20


def build_twin(cfg: VmCfg) -> VmCfg:
    """对齐后的目标布局：所有层的偏移都按 lcm(条带宽度, 1MiB) 对齐。"""
    t = copy.deepcopy(cfg)
    sw = cfg.raid.stripe_width if cfg.raid else SECTOR
    align = lcm(sw, MIB)
    t.fs.block = 4096
    t.fs.offset = 0
    t.partition.start = align
    t.partition.table = 'GPT'
    t.vdisk.header = align
    t.vdisk.extent_base = 0          # 新建专用卷，按条带宽度对齐分配
    t.vdisk.zero_fill = False        # 新格式虚拟盘（qcow2 元数据预分配类）无需整块清零
    t.lvm.pe_start = align
    t.lvm.lv_start_pe = 0
    if t.luks:
        t.luks.payload_offset = lcm(align, 2 * MIB)
    return t


def _eta(bytes_):
    """按 150 MiB/s 的有效拷贝速率粗估耗时。"""
    sec = bytes_ / (150 * MIB)
    if sec < 120:
        return f'{sec:.0f} 分钟' if sec >= 1 else '不足 1 分钟'
    return f'{sec / 3600:.1f} 小时'


def plan(cfg: VmCfg, al):
    """返回迁移步骤列表。online=True 表示可在线做。"""
    c = cfg
    steps = []
    sw = al['sw']

    # 宿主侧、可在线的先做
    if 'LVM 逻辑卷' in al['contrib4k'] or 'LVM 逻辑卷' in al['contribsw']:
        steps.append(dict(
            layer='LVM', online=True,
            action='新建按条带对齐的 PV（pe_start 对齐到条带宽度整数倍），pvmove 在线搬迁',
            copy=c.vdisk.capacity,
            note='pvmove 在线进行，对业务影响小'))
    if ('宿主卷上的文件数据区' in al['contrib4k']
            or '虚拟磁盘文件（头+内部块）' in al['contrib4k']
            or (not al['aligned_stripe'] and not al['contrib4k'])):
        steps.append(dict(
            layer='虚拟磁盘文件', online=True,
            action='新建头部按 1MiB/条带对齐的虚拟盘（新格式，首次写无需整块清零），'
                   '块级存储迁移（storage vMotion 类）在线拷贝，切换后删除旧文件',
            copy=c.allocated_bytes,
            note='稀疏盘只拷已分配块；目标卷按条带宽度对齐创建'))
    if c.luks and 'LUKS 加密层' in al['contrib4k']:
        steps.append(dict(
            layer='LUKS 加密层', online=False,
            action='用对齐的 --align-payload 重建加密卷并整卷拷贝（加密层无法在线改偏移）',
            copy=c.vdisk.capacity,
            note=f'需停机窗口，约 {_eta(c.vdisk.capacity)}'))

    # 客户机内部、需要停机的
    if any('分区' in n for n in al['contrib4k']):
        extra = '（顺带由 MBR 转 GPT）' if c.partition.table == 'MBR' else ''
        steps.append(dict(
            layer='分区表', online=False,
            action=f'停机，把分区起点迁到 1MiB 整数倍{extra}：新建对齐分区后按块拷贝，'
                   f'或用对齐工具整体平移',
            copy=c.used_bytes,
            note=f'需停机窗口，约 {_eta(c.used_bytes)}'))
    if c.fs.block < 4096:
        steps.append(dict(
            layer='客户机文件系统', online=False,
            action=f'备份后重建为 4KiB 块文件系统（当前 {c.fs.block}B 块），恢复数据',
            copy=c.used_bytes,
            note='可与分区对齐在同一停机窗口内完成'))
    if not steps:
        steps.append(dict(layer='—', online=True, action='各层已对齐，无需迁移',
                          copy=0, note=''))
    return steps
