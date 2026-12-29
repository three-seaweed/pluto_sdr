#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""STEP7: 439MHz 低功率单音 TX + AD9361 RX — RTL-SDR 外测频偏的板端部分

链路口径(G3/STEP6 实测通过的同一条链, 不引入新机制):
  TX: ctypes libiio -> cf-ad9361-dds-core-lpc cyclic buffer(无缝循环) 软件复单音
      本板 DDS iio_attr 写入静默失败且 DDS/DMA 数据相加(dds-pitfalls 记忆),
      故单音一律软件生成; 板端先跑 step7_tone_board_prep.txt 硬清 DDS 残留
  RX: ctypes refill 拉流 -> cf32 落盘
  测量: B5 PASS 判据原样移植(Hann FFT 峰 + 对数抛物线插值, ±1kHz 先验窗),
      与 analyze_fo_narrow/brd_freq_offset_offline 同口径; 纯单音无解调,
      数据搬运走 ctypes 是 libiio0.25<->iiod0.24 gr-iio 段错误的已验证绕行(G3)

射频口径:
  RF 载波 = TX_LO(默认 439MHz) + 基带单音(默认 +100kHz) => 439.1MHz 纯载波
  偏移 100kHz 的原因: (1) 避开 RX 端 DC 偏置与 LO 泄漏, 板内 FFT 才能测峰
  (2) 避开 RTL-SDR 中心 DC 尖峰。若要恰好 439.000MHz 载波: --tone 0
  (此时 RX 侧频偏测量失效, 只保留采数, 频偏交由 RTL-SDR)

合规(TX发射_频段合规与干扰防控准则.md, 任何 TX 实验的强制前置):
  默认 P0 有线自环(拔天线, TX1 SMA -> 电缆/衰减器 -> RX1 SMA), 零辐射
  --air 天线辐射: 439MHz 违反 R1 红线(准则只允许 2400-2483.5MHz), 必须另加
      --confirm 并自备合法依据(业余执照/准则修订/屏蔽房/频率许可);
      hardwaregain<=-25dB(R4), hold<=60s 自动停(R5), finally 满衰减置静,
      全程在岗(R6), 事后填记录单(R10)

用法(WSL Ubuntu, 需 numpy/matplotlib):
  python3 gr_tone439.py                       # P0 自环, 439MHz+100kHz
  python3 gr_tone439.py --tone 0              # 恰好 439.000MHz 载波
  python3 gr_tone439.py --air --confirm --hold 30   # 天线模式(见上方合规门禁)
"""
import argparse, ctypes, math, os, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
FS = 2500000            # G3 同款采样率(范围 [2083333, 61440000])
LO_HZ = 439000000
F_TONE = 100000.0
AMP = 8000              # TX int16 幅度(B5 验证同族)
TX_ATT = -40.0          # dB, G3 同款"小功率"档; 准则 R4 辐射上限 -25dB
RX_GAIN = 40.0
DUR = 1.0               # RX 采集秒数
HOLD_CAP = 60           # 准则 R5: 单次连续辐射 <= 60s

_log = []
def log(s=''):
    print(s, flush=True)
    _log.append(str(s))

def fnum(s):
    return float(str(s).split()[0])

class IIO(object):
    """ctypes libiio 0.x C-API(网络 context); 版本错配下唯一验证可用的路径"""
    def __init__(self, host, port):
        lib = ctypes.CDLL('libiio.so.0')
        lib.iio_create_network_context.restype = ctypes.c_void_p
        lib.iio_create_network_context.argtypes = [ctypes.c_char_p, ctypes.c_int]
        lib.iio_context_get_devices_count.restype = ctypes.c_uint
        lib.iio_context_get_devices_count.argtypes = [ctypes.c_void_p]
        lib.iio_context_get_device.restype = ctypes.c_void_p
        lib.iio_context_get_device.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        lib.iio_device_get_name.restype = ctypes.c_char_p
        lib.iio_device_get_name.argtypes = [ctypes.c_void_p]
        lib.iio_device_find_channel.restype = ctypes.c_void_p
        lib.iio_device_find_channel.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_bool]
        lib.iio_channel_enable.argtypes = [ctypes.c_void_p]
        lib.iio_device_create_buffer.restype = ctypes.c_void_p
        lib.iio_device_create_buffer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_bool]
        lib.iio_buffer_refill.restype = ctypes.c_ssize_t
        lib.iio_buffer_refill.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        lib.iio_buffer_push.restype = ctypes.c_ssize_t
        lib.iio_buffer_push.argtypes = [ctypes.c_void_p]
        lib.iio_buffer_destroy.argtypes = [ctypes.c_void_p]
        lib.iio_buffer_first.restype = ctypes.c_void_p
        lib.iio_buffer_first.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.iio_channel_attr_write.restype = ctypes.c_ssize_t
        lib.iio_channel_attr_write.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.iio_channel_attr_write_longlong.restype = ctypes.c_ssize_t
        lib.iio_channel_attr_write_longlong.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_longlong]
        lib.iio_channel_attr_write_double.restype = ctypes.c_ssize_t
        lib.iio_channel_attr_write_double.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_double]
        lib.iio_channel_attr_read.restype = ctypes.c_ssize_t
        lib.iio_channel_attr_read.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.iio_context_destroy.argtypes = [ctypes.c_void_p]
        self.lib = lib
        self.ctx = lib.iio_create_network_context(host.encode(), int(port))
        if not self.ctx and host != '<gw>':
            # WSL 网关 IP 在 WSL 重启后可能变化(ethernet-iiod 记忆) -> 取默认网关重试
            try:
                out = subprocess.check_output(['ip', 'route', 'show', 'default'],
                                              stderr=subprocess.DEVNULL).decode()
                gw = out.split('via')[1].split()[0] if 'via' in out else ''
                if gw and gw != host:
                    log('ctx NULL @%s -> 重试默认网关 %s' % (host, gw), )
                    self.ctx = lib.iio_create_network_context(gw.encode(), int(port))
            except Exception:
                pass
        assert self.ctx, 'iiod ctx NULL: 先跑 probe_iiod.py 验链路(portproxy 对可能需重配)'
        self.host = host

    def find_dev(self, name):
        lib = self.lib
        for i in range(lib.iio_context_get_devices_count(self.ctx)):
            d = lib.iio_context_get_device(self.ctx, i)
            if lib.iio_device_get_name(d) == name.encode():
                return d
        raise RuntimeError('%s not found' % name)

    def chan(self, dev, name, out):
        c = self.lib.iio_device_find_channel(dev, name.encode(), bool(out))
        assert c, 'channel %s(out=%s) not found' % (name, out)
        return c

    def wr(self, chan, attr, val, kind='ll'):
        lib = self.lib
        a = attr.encode()
        if kind == 'll':
            r = lib.iio_channel_attr_write_longlong(chan, a, int(val))
        elif kind == 'db':
            r = lib.iio_channel_attr_write_double(chan, a, float(val))
        else:
            r = lib.iio_channel_attr_write(chan, a, str(val).encode())
        if r < 0:
            raise RuntimeError('attr write %s=%s rc=%d' % (attr, val, r))

    def rd(self, chan, attr):
        buf = ctypes.create_string_buffer(512)
        r = self.lib.iio_channel_attr_read(chan, attr.encode(), buf, 512)
        if r < 0:
            raise RuntimeError('attr read %s rc=%d' % (attr, r))
        return buf.value.decode()

def config_phy(iio, att0, args):
    """phy 配置全部走读回验证(libio-attr 记忆: 写后必回读)"""
    phy = iio.find_dev('ad9361-phy')
    ch_rx0 = iio.chan(phy, 'voltage0', False)   # RX1; TX 采样率跟随(教训: 通道属性)
    iio.wr(ch_rx0, 'sampling_frequency', FS, 'll')
    time.sleep(1.0)
    fs_rb = fnum(iio.rd(ch_rx0, 'sampling_frequency'))
    log('sampling_frequency: 设 %g 读回 %g' % (FS, fs_rb))
    assert abs(fs_rb - FS) < FS * 0.05, '采样率未生效(拒绝继续, 防率错配假象)'
    ch_txlo = iio.chan(phy, 'altvoltage1', True)
    ch_rxlo = iio.chan(phy, 'altvoltage0', True)   # RX_LO 也是 output 通道(sysfs out_ 前缀)
    iio.wr(ch_txlo, 'frequency', args.freq, 'll')
    iio.wr(ch_rxlo, 'frequency', args.freq, 'll')
    time.sleep(2.5)                              # QEC 校准窗口(准则 §7.2)
    txlo_rb = int(iio.rd(ch_txlo, 'frequency'))
    rxlo_rb = int(iio.rd(ch_rxlo, 'frequency'))
    log('TX_LO 读回 %d / RX_LO 读回 %d (设 %d)' % (txlo_rb, rxlo_rb, args.freq))
    assert abs(txlo_rb - args.freq) < 1000 and abs(rxlo_rb - args.freq) < 1000, \
        'LO 读回偏差 >1kHz, 拒绝继续(防写进禁带, 准则 §7.3)'
    ch_tx1 = iio.chan(phy, 'voltage0', True)
    ch_tx2 = iio.chan(phy, 'voltage1', True)
    iio.wr(ch_tx2, 'hardwaregain', -89.75, 'db')     # TX2 不用, 满衰减
    iio.wr(ch_tx1, 'hardwaregain', att0, 'db')
    att_rb = fnum(iio.rd(ch_tx1, 'hardwaregain'))
    log('TX1 hardwaregain: 设 %.2f 读回 %.2f dB' % (att0, att_rb))
    assert abs(att_rb - att0) <= 0.26, 'TX 衰减未生效, 拒绝继续'
    iio.wr(ch_rx0, 'gain_control_mode', 'manual', 'str')
    iio.wr(ch_rx0, 'hardwaregain', args.gain, 'db')
    g_rb = fnum(iio.rd(ch_rx0, 'hardwaregain'))
    log('RX1: manual %.1f dB 读回 %.1f dB' % (args.gain, g_rb))
    return phy, ch_tx1, ch_tx2, ch_rx0

def push_tone(iio, f_tone, amp):
    """cyclic 无缝单音: N 取整使 N*f/FS 为整数, 循环拼接点零相位跳变"""
    dev = iio.find_dev('cf-ad9361-dds-core-lpc')
    if f_tone > 0:
        p = max(1, int(round(20000 * f_tone / FS)))       # 目标 ~20k 样本
        n = int(round(p * FS / f_tone))
        f_act = p * FS / n
        assert abs(f_act - f_tone) < 0.5, '单音周期整化失败'
    else:
        n, f_act = 2500, 0.0
    k = np.arange(n)
    tone = amp * np.exp(2j * np.pi * f_act / FS * k)
    raw = np.empty(n * 2, np.int16)
    raw[0::2] = np.round(tone.real).astype(np.int16)
    raw[1::2] = np.round(tone.imag).astype(np.int16)
    for c in (0, 1):
        iio.lib.iio_channel_enable(iio.lib.iio_device_get_channel(dev, c))
    buf = iio.lib.iio_device_create_buffer(dev, n, True)   # True=cyclic, G3 同款
    assert buf, 'TX buffer create 失败'
    p0 = iio.lib.iio_buffer_first(buf, iio.lib.iio_device_get_channel(dev, 0))
    ctypes.memmove(p0, raw.tobytes(), n * 4)
    r = iio.lib.iio_buffer_push(buf)
    log('TX cyclic push ret=%d (N=%d, f_act=%.3f Hz, amp=%d)' % (r, n, f_act, amp))
    assert r >= 0, 'TX push 失败'
    return buf, f_act

def capture(iio, n_rx):
    """cf-ad9361-lpc RX1 refill 拉流(G3 同款), 返回 complex64"""
    dev = iio.find_dev('cf-ad9361-lpc')
    nbuf = 8192
    for c in (0, 1):
        iio.lib.iio_channel_enable(iio.lib.iio_device_get_channel(dev, c))
    buf = iio.lib.iio_device_create_buffer(dev, nbuf, False)
    assert buf, 'RX buffer create 失败'
    p = iio.lib.iio_buffer_first(buf, iio.lib.iio_device_get_channel(dev, 0))
    acc = np.empty(n_rx * 2, np.int16)
    filled = 0
    t0 = time.time()
    while filled < n_rx * 2:
        n = iio.lib.iio_buffer_refill(buf, 0, nbuf)
        if n <= 0:
            log('refill err %d' % n)
            break
        want = min(nbuf * 2, n_rx * 2 - filled)
        acc[filled:filled + want] = np.frombuffer(
            (ctypes.c_char * (want * 2)).from_address(p), np.int16)
        filled += want
    dt = time.time() - t0
    iio.lib.iio_buffer_destroy(buf)
    log('RX %.2fs 实收 %.2fMsmp (%.2f Msps)' % (dt, filled / 2 / 1e6, filled / 2 / dt / 1e6))
    iq = acc[:filled].astype(np.float32) / 32768.0
    return (iq[0::2] + 1j * iq[1::2]).astype(np.complex64)

def analyze(x, f_tone, fs, tag, lo_hz=433.15e6):
    """B5 PASS 判据原样: Hann FFT + 对数抛物线插值, ±1kHz 先验窗"""
    rms = float(np.sqrt(np.mean(np.abs(x.astype(np.complex128)) ** 2)))
    log('RX rms=%.4f (满量程 1.0)' % rms)
    w = np.hanning(len(x))
    X = np.abs(np.fft.fft(w * x))
    bin_hz = fs / len(x)
    def peak(center, half):
        k0 = max(int((center - half) / bin_hz), 2)
        k1 = min(int((center + half) / bin_hz) + 1, len(X) - 2)
        kk = k0 + int(np.argmax(X[k0:k1]))
        a, b, c = np.log(X[kk - 1]), np.log(X[kk]), np.log(X[kk + 1])
        d = 0.5 * (a - c) / (a - 2 * b + c)
        return kk + d, (kk + d) * bin_hz
    kfrac, f_meas = peak(f_tone, 1e3)
    _, f_fine = peak(f_meas, 300)             # 窄窗复测(±300Hz, analyze_fo_narrow 口径)
    sig_db = None
    if f_tone > 0:
        nz = X[int(20e3 / bin_hz):int(600e3 / bin_hz)]
        sig_db = 20 * math.log10(float(X[int(f_tone / bin_hz)]) / float(np.median(nz)) + 1e-12)
    d_lo = f_meas - f_tone
    log('音测量值 = %.2f Hz, 窄窗复测 = %.2f Hz (差 %.3f Hz)' % (f_meas, f_fine, f_fine - f_meas))
    log('** ΔLO = RX_LO - TX_LO = %.2f Hz = %.4f ppm @%.2fMHz **'
        % (d_lo, d_lo / lo_hz * 1e6, lo_hz / 1e6))
    if sig_db is not None:
        log('音显著度(峰/杂散中位) = %.1f dB (B5 判据 > 20dB)' % sig_db)
    # 图(B5 同款两联)
    try:
        os.environ.setdefault('MPLBACKEND', 'Agg')
        import matplotlib.pyplot as plt
        band = slice(max(int(f_tone / bin_hz) - 1500, 0), min(int(f_tone / bin_hz) + 1500, len(X)))
        fax = np.arange(len(X)) / len(X) * fs / 1e3
        fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
        ax[0].plot(fax[band], 20 * np.log10(X[band] / X.max() + 1e-12), lw=0.5)
        ax[0].axvline(f_tone / 1e3, ls=':', c='r')
        ax[0].set_title('%s: f=%.2fHz dLO=%.2fHz%s' %
                        (tag, f_meas, d_lo, '' if sig_db is None else ' sig %.1fdB' % sig_db))
        ax[0].set_xlabel('kHz'); ax[0].grid(alpha=.3)
        ax[1].plot(np.arange(2000) / fs * 1e3, np.abs(x[:2000]))
        ax[1].set_title('RX1 envelope (rms=%.4f)' % rms)
        ax[1].set_xlabel('ms'); ax[1].grid(alpha=.3)
        fig.tight_layout()
        png = os.path.join(HERE, tag + '_rx.png')
        fig.savefig(png, dpi=110); plt.close(fig)
        log('图: %s' % png)
    except Exception as e:
        log('绘图跳过: %s' % e)
    ok = rms > 0.002 and (sig_db is None or sig_db > 20)
    log('%s: %s' % (tag.upper(), 'PASS' if ok else 'FAIL'))
    return ok

def main():
    ap = argparse.ArgumentParser(description='STEP7 439MHz 低功率单音 TX/RX')
    ap.add_argument('--uri', default='172.28.48.1')
    ap.add_argument('--port', type=int, default=30431)
    ap.add_argument('--freq', type=float, default=LO_HZ, help='TX/RX LO Hz')
    ap.add_argument('--tone', type=float, default=F_TONE, help='基带单音 Hz(0=纯 LO 载波)')
    ap.add_argument('--amp', type=int, default=AMP)
    ap.add_argument('--att', type=float, default=TX_ATT, help='TX1 hardwaregain dB')
    ap.add_argument('--gain', type=float, default=RX_GAIN, help='RX manual gain dB')
    ap.add_argument('--dur', type=float, default=DUR, help='RX 采集秒数')
    ap.add_argument('--hold', type=float, default=0, help='air 模式 TX 保持秒数')
    ap.add_argument('--cap', type=float, default=HOLD_CAP,
                    help='总辐射上限秒数(默认 60=R5; >60 为记录在案的准则偏差)')
    ap.add_argument('--air', action='store_true', help='天线辐射模式(违反准则 R1, 见 banner)')
    ap.add_argument('--confirm', action='store_true', help='air 模式合规确认')
    ap.add_argument('--tag', default='tone439')
    args = ap.parse_args()
    tag = args.tag
    f_tone = float(args.tone)
    att = float(args.att)

    if args.air:
        rf_c = args.freq + f_tone
        log('=' * 72)
        if 433.05e6 <= rf_c <= 434.79e6:
            log('警告: 天线辐射模式。RF ≈ %.3f MHz 位于 433.05-434.79 MHz 微功率免许可' % rf_c)
            log('频段(52号公告限值 EIRP≤10dBm, 本次估算远低于限值), 但仍突破准则 R1 自设')
            log('红线, 属受控工程实验: 会前占用扫描/功率最小/时长最短/自发自收。')
        else:
            log('警告: 天线辐射模式。RF ≈ %.3f MHz 在准则 R1 红线之外(只允许 2400-2483.5MHz)。' % rf_c)
            log('合法依据须自备: 业余电台执照(430-440MHz 业余频段)/准则修订/屏蔽房/频率许可。')
            log('无依据请改回 P0 自环(默认, 拔天线), 或选 433.05-434.79 内空点。')
        log('R4 hardwaregain<=-25dB; R5 hold<=60s 自动停; R6 全程在岗; R10 事后填记录单。')
        log('=' * 72)
        if not args.confirm:
            log('拒绝执行: --air 必须与 --confirm 同用')
            return 2
        if att > -25.0:
            log('拒绝执行: air 模式 hardwaregain %.2f dB 超过 R4 上限 -25dB' % att)
            return 2
        cap = float(args.cap)
        if cap > HOLD_CAP:
            log('!! R5 偏差(记录在案): 总辐射上限 %d s -> %g s, 操作人明确授权;' % (HOLD_CAP, cap))
            log('   管控不变: 功率仍 %g dB, 频点仍免许可带内空点, 会后复扫, finally 自动置静' % att)
        hold = min(float(args.hold), cap - args.dur - 3)
        if hold != args.hold:
            log('hold 由 %g 收紧为 %g s (总辐射上限 %gs)' % (args.hold, hold, cap))
        att0 = -89.75    # 先静默 push, 发射功率从 0 缓升(准则 §7.4)
    else:
        log('P0 有线自环(零辐射): 拔下两根 433MHz 天线, TX1 SMA -> 电缆/衰减器 -> RX1 SMA')
        log('(G3 同口径; 首次在 439MHz 点位发射, 按准则 R8 必须 P0 先行)')
        hold = 0.0
        att0 = att

    iio = IIO(args.uri, args.port)
    buf_tx = None
    x = None
    f_act = None
    ch_tx1 = ch_tx2 = None
    try:
        phy, ch_tx1, ch_tx2, ch_rx0 = config_phy(iio, att0, args)
        buf_tx, f_act = push_tone(iio, f_tone, args.amp)
        if args.air:
            iio.wr(ch_tx1, 'hardwaregain', -60.0, 'db'); time.sleep(0.5)
            iio.wr(ch_tx1, 'hardwaregain', att, 'db');   time.sleep(0.5)
            att_rb = fnum(iio.rd(ch_tx1, 'hardwaregain'))
            log('缓升至 %.2f dB 读回 %.2f (估算 EIRP ~ %.0f dBm, 远低于准则 -10dBm 预算)'
                % (att, att_rb, 2 + att + 2))
        time.sleep(0.5)
        x = capture(iio, int(args.dur * FS))
        cf32 = os.path.join(HERE, tag + '_rx.cf32')
        x.tofile(cf32)
        log('saved %s (%d 样本)' % (cf32, len(x)))
        rssi = iio.rd(ch_rx0, 'rssi')
        log('RX1 RSSI = %s' % rssi)
        if hold > 0:
            log('TX 保持 %g s 供 RTL-SDR 外测(Ctrl+C 随时停, finally 自动置静)...' % hold)
            t_end = time.time() + hold
            step = 15.0 if hold > 60 else 1.0
            nxt = time.time() + step
            while time.time() < t_end:
                time.sleep(min(1.0, max(0.0, t_end - time.time())))
                if time.time() >= nxt:
                    log('  剩余 %.0fs' % max(0, t_end - time.time()))
                    nxt += step
    finally:
        if buf_tx:
            iio.lib.iio_buffer_destroy(buf_tx)
        if ch_tx1 is not None:
            try:
                iio.wr(ch_tx1, 'hardwaregain', -89.75, 'db')
                iio.wr(ch_tx2, 'hardwaregain', -89.75, 'db')
                log('TX 已置静: hardwaregain -89.75 dB (准则 §6 会后置静)')
            except Exception as e:
                log('!! 置静失败, 请板端手动: iio_attr -c -o ad9361-phy voltage0 hardwaregain -89.75')
                log('   %s' % e)
        try:
            iio.lib.iio_context_destroy(iio.ctx)
        except Exception:
            pass

    if x is None:
        log('异常中止: 无 RX 数据')
        return 2
    if f_tone > 0:
        ok = analyze(x, f_act, FS, tag, lo_hz=args.freq)
        log('RTL-SDR 外测口径: f_RF = TX_LO真值 + %.0f Hz; ppm = (f_rtlsdr - %.3fMHz) / %.3fMHz * 1e6'
            % (f_act, (args.freq + f_act) / 1e6, (args.freq + f_act) / 1e6))
        log('(RTL-SDR 自身偏差需另行校准, 公式差值 = AD9361 偏差 + RTL-SDR 偏差)')
    else:
        log('--tone 0: 纯 LO 载波, 板内 RX 侧频偏测量失效(DC 处), 频偏交由 RTL-SDR; 采数已存盘')
        ok = True
    with open(os.path.join(HERE, tag + '_rx.log'), 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_log) + '\n')
    if args.air:
        log('R10: 请填写 TX 会话记录单并归档(准则 §6 模板)')
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main())
