#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""board_ctl.py — MLK/Zynq-7020+AD9361 板卡串口控制（Windows 侧, COM9, pyserial）

所有 PHY 寄存器配置都走串口 iio_attr（本板 libiio 0.25(host)↔0.24(iiod) 的网络 attr 写入返回 -2，
网络口只用来搬运 IQ 数据）。

用法（Windows Python）:
  python board_ctl.py status
  python board_ctl.py setup --freq 2477000000 --rxgain 40 [--txgain -30] [--arm] [--bw 200000]
  python board_ctl.py txoff            # DDS 归零 + TX 满衰减（会话收尾必做）
  python board_ctl.py scan             # RX-only 频点占用扫描（全程不发射）
  python board_ctl.py run "shell 命令" # 任意只读命令

被 WSL 侧 theremin.py 通过 interop 调用：每条命令只打印 `OK ...` / `ERR ...` / `VAL ...` / `SCAN...` 行。
安全约定：setup 默认把 TX 留在 -89.75 dB（静默），只有显式 --arm 才把 TX 衰减设成工作值；
任何一次配置失败都自动把 TX 打回静默。
"""
import argparse
import re
import sys
import time

PORT = 'COM9'
BAUD = 115200
DDS_SCALE_REGS = [0x79024400, 0x79024408, 0x79024440, 0x79024448,
                  0x79024480, 0x79024488, 0x790244c0, 0x790244c8]
TX_SILENT = '-89.75'


def tx_gain_limit(freq_hz):
    """合规检查（准则 R1/R4）：返回该频点允许的最大 hardwaregain (dB)；不允许发射时返回 None。"""
    if 2400e6 <= freq_hz <= 2483.5e6:
        return -25.0
    if 433.05e6 <= freq_hz <= 434.79e6:
        return -35.0
    return None


class Board:
    def __init__(self, port=PORT, baud=BAUD, echo=False):
        import serial
        self.s = serial.Serial(port, baud, timeout=0.05, write_timeout=2)
        self.echo = echo
        self.n = 0
        self.s.reset_input_buffer()
        self.s.write(b'\r')
        self.s.flush()
        time.sleep(0.15)
        self.s.reset_input_buffer()

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass

    def run(self, cmd, timeout=20.0):
        """执行一条 shell 命令，返回 (rc, 输出文本)。输出行已去掉命令回显与 RC 标记行。"""
        self.n += 1
        tag = 'RCT%d' % self.n
        self.s.reset_input_buffer()
        self.s.write(('%s ; echo %s=$?\n' % (cmd, tag)).encode('latin-1'))
        self.s.flush()
        rx = re.compile(r'(?:^|[\r\n])%s=(\d+)' % tag)
        end = time.time() + timeout
        acc = ''
        while time.time() < end:
            d = self.s.read(4096)
            if d:
                acc += d.decode('latin-1')
                m = rx.search(acc)
                if m:
                    out = acc[:m.start()]
                    lines = [ln.strip() for ln in out.replace('\r', '\n').split('\n')]
                    lines = [ln for ln in lines if ln and tag + '=$?' not in ln and 'root@mlk_sdr' not in ln]
                    return int(m.group(1)), '\n'.join(lines)
            else:
                time.sleep(0.01)
        raise TimeoutError('serial timeout (%.0fs): %r' % (timeout, acc[-300:]))

    def val(self, cmd, timeout=20.0):
        """读一个值：返回最后一行非回显输出。"""
        rc, txt = self.run(cmd, timeout)
        lines = [ln for ln in txt.split('\n') if ln and not ln.startswith(cmd[:28])]
        if self.echo:
            print('   [%s] rc=%d %r' % (cmd, rc, txt))
        return rc, (lines[-1] if lines else '')

    # ---------- 基本操作 ----------
    def dds_clear(self):
        for a in DDS_SCALE_REGS:
            self.run('devmem 0x%08x 32 0' % a, 10)

    def dds_state(self):
        vals = []
        for a in (0x79024408, 0x79024448):
            rc, v = self.val('devmem 0x%08x' % a)
            vals.append(v)
        return vals

    def tx_silent(self, powerdown=False):
        self.dds_clear()
        self.run('iio_attr -c -o ad9361-phy voltage0 hardwaregain %s' % TX_SILENT, 10)
        if powerdown:
            self.run('iio_attr -c -o ad9361-phy altvoltage1 powerdown 1', 10)
        rc, g = self.val('iio_attr -c -o ad9361-phy voltage0 hardwaregain')
        return g.startswith(TX_SILENT) and all(v.strip() == '0x00000000' for v in self.dds_state())

    def tx_lo_wake(self):
        """若 TX LO 处于 powerdown，则唤醒并等待锁定与 QEC。"""
        rc, pd = self.val('iio_attr -c -o ad9361-phy altvoltage1 powerdown')
        if pd.strip() == '1':
            self.run('iio_attr -c -o ad9361-phy altvoltage1 powerdown 0', 10)
            time.sleep(0.5)

    def read_phy(self):
        keys = [
            ('fs', 'iio_attr -c -i ad9361-phy voltage0 sampling_frequency'),
            ('rxbw', 'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth'),
            ('rxlo', 'iio_attr -c -o ad9361-phy altvoltage0 frequency'),
            ('txlo', 'iio_attr -c -o ad9361-phy altvoltage1 frequency'),
            ('gainmode', 'iio_attr -c -i ad9361-phy voltage0 gain_control_mode'),
            ('rxgain', 'iio_attr -c -i ad9361-phy voltage0 hardwaregain'),
            ('rx2mode', 'iio_attr -c -i ad9361-phy voltage1 gain_control_mode'),
            ('rx2gain', 'iio_attr -c -i ad9361-phy voltage1 hardwaregain'),
            ('txgain', 'iio_attr -c -o ad9361-phy voltage0 hardwaregain'),
            ('rxport1', 'iio_attr -c -i ad9361-phy voltage0 rf_port_select'),
            ('rxport2', 'iio_attr -c -i ad9361-phy voltage2 rf_port_select'),
            ('ensm', 'iio_attr -d ad9361-phy ensm_mode'),
            ('temp', 'iio_attr -c -i ad9361-phy temp0 input'),
        ]
        d = {}
        for k, c in keys:
            try:
                d[k] = self.val(c)[1]
            except TimeoutError:
                d[k] = 'TIMEOUT'
        d['dds'] = ' '.join(self.dds_state())
        return d


def fnum(s):
    m = re.search(r'-?\d+(\.\d+)?', s)
    return float(m.group(0)) if m else float('nan')


def cmd_status(b, args):
    d = b.read_phy()
    for k, v in d.items():
        print('OK %-8s %s' % (k, v))


def cmd_run(b, args):
    rc, txt = b.run(' '.join(args.cmd), args.timeout)
    print(('OK rc=%d\n' % rc) + txt)


def cmd_txoff(b, args):
    ok = b.tx_silent(powerdown=args.powerdown)
    pd = b.val('iio_attr -c -o ad9361-phy altvoltage1 powerdown')[1]
    print('OK TXOFF dds=%s gain=%s powerdown=%s' % (
        ' '.join(b.dds_state()), b.val('iio_attr -c -o ad9361-phy voltage0 hardwaregain')[1], pd))
    if not ok:
        print('ERR TXOFF verify failed')
    return 0 if ok else 2


def cmd_setup(b, args):
    """配置为 CW 雷达收发状态并逐项回读校验。"""
    fs, bw = int(args.fs), int(args.bw)
    lim = tx_gain_limit(args.freq)
    if lim is None:
        print('ERR SETUP freq %.3f MHz outside allowed bands (433.05-434.79 or 2400-2483.5 MHz)' % (args.freq / 1e6))
        return 2
    if args.txgain > lim:
        print('ERR SETUP txgain %.2f exceeds compliance limit (%.1f dB max at %.2f MHz)' % (
            args.txgain, lim, args.freq / 1e6))
        return 2
    b.tx_silent()                                   # 先静默再动配置
    steps = [
        'iio_attr -c -i ad9361-phy voltage0 rf_port_select A_BALANCED',
        'iio_attr -c -i ad9361-phy voltage0 sampling_frequency %d' % fs,
        'iio_attr -c -o ad9361-phy voltage0 sampling_frequency %d' % fs,
        'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth %d' % bw,
        'iio_attr -c -o ad9361-phy voltage0 rf_bandwidth %d' % bw,
        'iio_attr -c -o ad9361-phy altvoltage0 frequency %d' % args.freq,
        'iio_attr -c -o ad9361-phy altvoltage1 frequency %d' % args.freq,
        'iio_attr -c -i ad9361-phy voltage0 gain_control_mode manual',
        'iio_attr -c -i ad9361-phy voltage0 hardwaregain %.1f' % args.rxgain,
        # 即使单通道模式也固定 RX2 为 manual，避免未接天线的 RX2 开 AGC 引入增益跳变/噪声泵浦
        'iio_attr -c -i ad9361-phy voltage1 gain_control_mode manual',
        'iio_attr -c -i ad9361-phy voltage1 hardwaregain %.1f' % args.rx2gain,
        'iio_attr -c -i ad9361-phy voltage1 rf_bandwidth %d' % bw,
        'sleep 1',
    ]
    bad = []
    for c in steps:
        rc, _ = b.run(c, 25)
        if rc != 0:
            bad.append(c)
    chk = b.read_phy()
    def ok(k, want, tol=0.0):
        v = fnum(chk[k])
        return abs(v - want) <= tol
    errs = list(bad)
    if not ok('fs', fs, 0.5): errs.append('fs=%s' % chk['fs'])
    if not ok('rxbw', bw, 0.5): errs.append('rxbw=%s' % chk['rxbw'])
    if not ok('rxlo', args.freq, 8): errs.append('rxlo=%s' % chk['rxlo'])
    if not ok('txlo', args.freq, 8): errs.append('txlo=%s' % chk['txlo'])
    if chk['gainmode'] != 'manual': errs.append('gainmode=%s' % chk['gainmode'])
    if not ok('rxgain', args.rxgain, 0.05): errs.append('rxgain=%s' % chk['rxgain'])
    rc2, rx2g = b.val('iio_attr -c -i ad9361-phy voltage1 hardwaregain')
    rc3, rx2m = b.val('iio_attr -c -i ad9361-phy voltage1 gain_control_mode')
    if not args.no_rx2:
        if rx2m.strip() != 'manual': errs.append('rx2mode=%s' % rx2m)
        if abs(fnum(rx2g) - args.rx2gain) > 0.05: errs.append('rx2gain=%s' % rx2g)
    if chk['dds'].strip() != '0x00000000 0x00000000': errs.append('dds=%s' % chk['dds'])
    if errs:
        b.tx_silent()
        print('ERR SETUP %s' % '; '.join(errs))
        return 2
    if args.arm:
        b.tx_lo_wake()
        rc, _ = b.run('iio_attr -c -o ad9361-phy voltage0 hardwaregain %.2f' % args.txgain, 10)
        chk['txgain'] = b.val('iio_attr -c -o ad9361-phy voltage0 hardwaregain')[1]
        if rc != 0 or abs(fnum(chk['txgain']) - args.txgain) > 0.05:
            b.tx_silent()
            print('ERR SETUP txgain=%s' % chk['txgain'])
            return 2
    # 发射前占用检查（RX-only）：工作频点 200 kHz 带内 RSSI 采样 1 s（已转为负 dBm，越低越安静）
    fmh = args.freq / 1e6
    rows = _rssi_series(b, [fmh], 40, 0.025, 0.3).get(fmh, [])
    rss = ('%.1f/%.1f/%.1f' % (min(rows), max(rows), sum(rows) / len(rows))) if rows else 'n/a'
    print('OK SETUP freq=%d fs=%d bw=%d rxgain=%s rx2gain=%s txgain=%s gainmode=%s dds=%s rssi=%s' % (
        args.freq, fs, bw, chk['rxgain'], rx2g, chk['txgain'], chk['gainmode'], chk['dds'], rss))
    return 0


def cmd_txgain(b, args):
    """只改 TX 衰减并回读（不重写本振，避免触发重调谐/QEC 校准）。"""
    if args.freq is not None:
        lim = tx_gain_limit(args.freq)
        if lim is None:
            print('ERR TXGAIN freq %.3f MHz outside allowed bands' % (args.freq / 1e6))
            return 2
    else:
        _, lo = b.val('iio_attr -c -o ad9361-phy altvoltage1 frequency')
        lim = tx_gain_limit(fnum(lo))
        if lim is None:
            lim = -25.0 if args.db <= -89.0 else None
        if lim is None:
            print('ERR TXGAIN current TX LO %s outside allowed bands' % lo)
            return 2
    if args.db > lim:
        print('ERR TXGAIN %.2f exceeds compliance limit (%.1f dB max)' % (args.db, lim))
        return 2
    if args.db > -89.0:
        b.tx_lo_wake()
    rc, _ = b.run('iio_attr -c -o ad9361-phy voltage0 hardwaregain %.2f' % args.db, 10)
    g = b.val('iio_attr -c -o ad9361-phy voltage0 hardwaregain')[1]
    if rc != 0 or abs(fnum(g) - args.db) > 0.05:
        b.tx_silent()
        print('ERR TXGAIN readback=%s' % g)
        return 2
    print('OK TXGAIN %s dds=%s' % (g, ' '.join(b.dds_state())))
    return 0


def _rssi_series(b, pts_mhz, n, gap_ms, settle_ms):
    """依次把 RX LO 调到各频点，各采 n 次 RSSI。返回 {MHz: [rssi_dBm...]}。
    注意：AD9361 IIO rssi 返回正衰减值（如 96.8 dB 表示 -96.8 dBm 安静，52.0 dB 表示 -52.0 dBm 强信号）；
    此处统一取负号为有符号 dBm，使得数值越低越安静、max-min 为突发幅度。"""
    loop = ('for FH in %s; do iio_attr -c -o ad9361-phy altvoltage0 frequency $FH >/dev/null; usleep %d; '
            'for i in $(seq %d); do echo S $((FH/1000000)).$((FH/100000%%10))MHz $(iio_attr -c -i ad9361-phy voltage0 rssi); usleep %d; done; done'
            % (' '.join(str(int(round(p * 1e6))) for p in pts_mhz), int(settle_ms * 1000), n, int(gap_ms * 1000)))
    rc, txt = b.run(loop, 30 + len(pts_mhz) * (settle_ms + n * gap_ms) / 1000.0)
    rows = {}
    for ln in txt.split('\n'):
        m = re.match(r'S (\d+)(?:\.(\d))?MHz (-?[\d.]+)', ln)
        if m:
            key = round(int(m.group(1)) + (int(m.group(2) or 0) / 10.0), 3)
            rows.setdefault(key, []).append(-abs(float(m.group(3))))
    return rows


def cmd_rssi(b, args):
    """当前频点（RX LO 现值，不换频）200 kHz 带内 RSSI 快照 n 次（有符号 dBm，越低越安静）。"""
    _, v = b.val('iio_attr -c -o ad9361-phy altvoltage0 frequency')
    hz = fnum(v)
    if hz != hz or hz < 70e6:                         # 支持 70 MHz - 6 GHz（修复 433 MHz 被误拒）
        print('ERR RSSI cannot read rx lo (%r)' % v)
        return 2
    mhz = round(hz / 1e6, 1)
    rows = _rssi_series(b, [mhz], args.n, 0.025, 0.3).get(mhz, [])
    if not rows:
        print('ERR RSSI no data')
        return 2
    print('OK RSSI f=%.3f min=%.2f max=%.2f mean=%.2f burst=%.2f n=%d' % (
        mhz, min(rows), max(rows), sum(rows) / len(rows), max(rows) - min(rows), len(rows)))
    return 0


def cmd_scan(b, args):
    """RX-only 占用扫描（全程 TX 静默）：
    ① 宽带 RSSI 看信道占用；② 候选点窄带 RSSI 时间序列（BW 200 kHz，1 s）看突发占用。
    RSSI 已规范化为有符号 dBm，越低越安静。"""
    b.tx_silent()
    if args.band == '433':
        wide_spec = args.wide or '428:440:1'
        wbw = args.wbw or 2000000
        lo_lim, hi_lim = 433.05, 434.79
    else:
        wide_spec = args.wide or '2400:2483:4'
        wbw = args.wbw or 20000000
        lo_lim, hi_lim = 2472.0, 2481.5
    f0, f1, st = [float(x) for x in wide_spec.split(':')]
    pts = []
    f = f0
    while f <= f1 + 1e-6:
        pts.append(round(f, 1))
        f += st
    for c in ('iio_attr -c -i ad9361-phy voltage0 rf_port_select A_BALANCED',
              'iio_attr -c -i ad9361-phy voltage0 gain_control_mode manual',
              'iio_attr -c -i ad9361-phy voltage0 hardwaregain %.1f' % args.rxgain,
              'iio_attr -c -i ad9361-phy voltage0 sampling_frequency 2500000',
              'iio_attr -c -i ad9361-phy voltage0 rf_bandwidth %d' % wbw,
              'iio_attr -c -i ad9361-phy voltage1 gain_control_mode manual',
              'iio_attr -c -i ad9361-phy voltage1 hardwaregain %.1f' % args.rx2gain):
        b.run(c, 25)
    wide = _rssi_series(b, pts, 8, 0.03, 0.3)
    for p in pts:
        v = wide.get(p, [])
        if v:
            print('SCANW %.3f min=%.2f max=%.2f mean=%.2f n=%d' % (p, min(v), max(v), sum(v) / len(v), len(v)))
    if not wide:
        print('ERR SCAN no data')
        return 2
    band = [p for p in pts if lo_lim <= p <= hi_lim] or pts
    if args.band == '433':
        # 433.05-434.79 窄带内取固定均匀候选点
        cands = sorted(set(band + [433.2, 433.6, 434.1]))
        cands = [p for p in cands if lo_lim <= p <= hi_lim][:4]
    else:
        cands = [p for p, _ in sorted(((p, wide[p]) for p in band if p in wide), key=lambda kv: max(kv[1]))][:3]
    quiet_all = sorted(wide.items(), key=lambda kv: max(kv[1]))
    b.run('iio_attr -c -i ad9361-phy voltage0 rf_bandwidth 200000', 25)
    narrow = _rssi_series(b, cands, 40, 0.025, 0.3)
    rows = []
    for p in cands:
        v = narrow.get(p, [])
        if not v:
            continue
        rows.append((p, min(v), max(v), sum(v) / len(v)))
        print('SCANN %.3f min=%.2f max=%.2f mean=%.2f burst=%.2f n=%d' % (p, min(v), max(v), sum(v) / len(v), max(v) - min(v), len(v)))
    # 评价：窄带 max（突发峰值，负 dBm 越低越安静）越低越好
    rows.sort(key=lambda r: r[2])
    if rows:
        best = rows[0]
        # 修复历史 1000 倍频率 bug（原 %d000000 % int(best[0]*1000) 会写成 THz）
        b.run('iio_attr -c -o ad9361-phy altvoltage0 frequency %d' % int(round(best[0] * 1e6)), 25)
        print('OK SCAN best=%.3f (narrow max %.2f dBm, burst %.2f dB); band-cands=%s; all-quietest=%s' % (
            best[0], best[2], best[2] - best[1], ' '.join('%.2f' % r[0] for r in rows),
            ' '.join('%.3f' % p for p, _ in quiet_all[:3])))
    else:
        print('ERR SCAN narrow no data')
        return 2
    return 0


def main():
    ap = argparse.ArgumentParser(description='MLK Zynq+AD9361 board control over serial (COM9)')
    ap.add_argument('--port', default=PORT)
    sub = ap.add_subparsers(dest='cmd')
    sub.add_parser('status').set_defaults(fn=cmd_status)
    p = sub.add_parser('setup')
    p.add_argument('--freq', type=int, default=2477000000)
    p.add_argument('--fs', type=int, default=2500000)
    p.add_argument('--bw', type=int, default=200000)
    p.add_argument('--rxgain', type=float, default=40.0)
    p.add_argument('--rx2gain', type=float, default=30.0,
                   help='RX2 manual gain dB (also fixed in single-channel mode to prevent AGC noise pumping)')
    p.add_argument('--txgain', type=float, default=-30.0)
    p.add_argument('--no-rx2', action='store_true', help='skip RX2 verification (single-channel mode)')
    p.add_argument('--arm', action='store_true', help='wake TX LO and set TX attenuation to working value')
    p.set_defaults(fn=cmd_setup)
    p = sub.add_parser('txoff')
    p.add_argument('--powerdown', action='store_true', help='also set altvoltage1 powerdown=1')
    p.set_defaults(fn=cmd_txoff)
    p = sub.add_parser('txgain')
    p.add_argument('--db', type=float, required=True, help='TX hardwaregain dB')
    p.add_argument('--freq', type=float, default=None, help='optional freq Hz for band-limit check')
    p.set_defaults(fn=cmd_txgain)
    p = sub.add_parser('rssi')
    p.add_argument('--n', type=int, default=40, help='采样次数（每次间隔 25 ms）')
    p.set_defaults(fn=cmd_rssi)
    p = sub.add_parser('scan')
    p.add_argument('--band', choices=['2400', '433'], default='2400')
    p.add_argument('--wide', default=None)
    p.add_argument('--wbw', type=int, default=None)
    p.add_argument('--rxgain', type=float, default=40.0)
    p.add_argument('--rx2gain', type=float, default=30.0)
    p.set_defaults(fn=cmd_scan)
    p = sub.add_parser('run'); p.add_argument('cmd', nargs='+'); p.add_argument('--timeout', type=float, default=30)
    p.set_defaults(fn=cmd_run)
    args = ap.parse_args()
    try:
        b = Board(args.port)
    except Exception as e:
        print('ERR serial %r' % e)
        return 3
    try:
        rc = args.fn(b, args)
        return rc or 0
    except TimeoutError as e:
        print('ERR %r' % e)
        return 4
    finally:
        b.close()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.exit(main() or 0)
