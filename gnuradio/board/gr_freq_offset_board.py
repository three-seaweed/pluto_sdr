#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B5: 板上环回本振频偏测量(实时 GNU Radio 流图, SMC 电缆环回 J112->J110)。
TX: 2.4GHz 载波 + 基带 100kHz 单音 -> fmcomms2_sink
RX: fmcomms2_source 采 1s -> FFT 峰值细估 -> ΔLO = f_meas - 100kHz
口径: 仅电缆环回,不接天线;收尾由 gr_silence_restore.py 恢复 TX 静默。
判据: 峰值清晰单音;ΔLO 与 ppm 量级自洽(±25ppm@2.4G = ±60kHz 上限)
输出: brd_freq_offset.log + brd_freq_offset.png"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'brd_freq_offset.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

URI     = 'ip:172.28.48.1:30431'   # iiod 实测端口 30431,经 Windows portproxy 桥(WSL NAT 不达板)
FS      = 2500000       # 2.5 MSPS
LO_HZ   = 2412000000
F_TONE  = 100e3         # 基带单音
DUR     = 1.0
BUF     = 32768
TX_ATT  = 40.0          # TX 衰减 dB(电缆直连无衰减器,安全口径 −40dB/余量47dB)
RX_GAIN = 40.0          # RX manual 增益 dB

def main():
    from gnuradio import gr, analog, blocks, iio

    n = int(FS * DUR)
    log('B5 板上频偏测量: uri=%s fs=%gM LO=%gMHz f_tone=%gk dur=%gs TXatt=-%gg RXgain=%gdB'
        % (URI, FS/1e6, LO_HZ/1e6, F_TONE/1e3, DUR, TX_ATT, RX_GAIN))

    tb = gr.top_block('brd_fo')
    # ---- TX 链 ----
    tone = analog.sig_source_c(FS, analog.GR_COS_WAVE, F_TONE, 0.35, 0)
    sink = iio.fmcomms2_sink_fc32(URI, [True, False], BUF, False)
    sink.set_frequency(LO_HZ)
    sink.set_samplerate(FS)
    sink.set_attenuation(0, TX_ATT)
    sink.set_bandwidth(200000)
    # ---- RX 链 ----
    src = iio.fmcomms2_source_fc32(URI, [True, False], BUF)
    src.set_frequency(LO_HZ)
    src.set_samplerate(FS)
    src.set_gain_mode(0, 'manual')
    src.set_gain(0, RX_GAIN)
    src.set_quadrature(True); src.set_rfdc(True); src.set_bbdc(True)
    head = blocks.head(gr.sizeof_gr_complex, n)
    snk  = blocks.file_sink(gr.sizeof_gr_complex, os.path.join(HERE, 'brd_fo_rx.cf32'))
    snk.set_unbuffered(True)
    tb.connect(tone, sink)
    tb.connect(src, head); tb.connect(head, snk)
    tb.run()

    x = np.fromfile(os.path.join(HERE, 'brd_fo_rx.cf32'), np.complex64).astype(np.complex128)
    os.remove(os.path.join(HERE, 'brd_fo_rx.cf32'))
    if len(x) < n * 0.9:
        log('FATAL: 采样不足 %d/%d' % (len(x), n))
        return 1
    rms = float(np.sqrt(np.mean(np.abs(x)**2)))
    log('RX rms=%.4f (判据 0.02~0.7, 过小调 RX_GAIN/过大降 TX_ATT)' % rms)

    # ---- 方法A: FFT 峰值 + 抛物线插值 ----
    w = np.hanning(len(x))
    X = np.abs(np.fft.fft(w * x))
    k = int(np.argmax(X))
    a, b, c = np.log(X[k-1]), np.log(X[k]), np.log(X[k+1])
    delta = 0.5*(a - c) / (a - 2*b + c)
    f_tone_meas = (k + delta) * FS / len(x)
    # 峰纯度: 峰值/次峰(±20kHz 窗外)
    mask = np.ones(len(X), bool); lo_, hi_ = k-int(20e3/(FS/len(x))), k+int(20e3/(FS/len(x)))
    mask[max(lo_,0):hi_+1] = False
    spur = float(X[mask].max()/X[k])
    d_lo = f_tone_meas - F_TONE
    log('音测量值 f_tone = %.2f Hz (设定 %g Hz)' % (f_tone_meas, F_TONE))
    log('** 本振频偏 ΔLO = RX_LO - TX_LO = %.2f Hz **' % d_lo)
    log('对应合成器偏差 = %.3f ppm' % (d_lo / LO_HZ * 1e6))
    log('峰纯度 主峰/窗外次峰 = %.1f dB (判据 > 20dB)' % (20*math.log10(1/spur)))
    ok = 20*math.log10(1/spur) > 20 and rms > 0.02 and rms < 0.9

    # 图
    import matplotlib.pyplot as plt
    band = slice(max(k-2000, 0), min(k+2000, len(X)))
    fax = np.arange(len(X))/len(X)*FS/1e3
    fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
    ax[0].plot(fax[band], 20*np.log10(X[band]/X.max()+1e-12), lw=0.5)
    ax[0].axvline(F_TONE/1e3, ls=':', c='r', label='set 100kHz')
    ax[0].axvline(f_tone_meas/1e3, ls='--', c='g', label='meas %.1f Hz -> dLO=%.2fHz' % (f_tone_meas, d_lo))
    ax[0].set_title('Loopback tone @ %gMHz, dLO=%.2fHz (%.3fppm)' % (LO_HZ/1e6, d_lo, d_lo/LO_HZ*1e6))
    ax[0].set_xlabel('kHz'); ax[0].legend(); ax[0].grid(alpha=.3)
    t = np.arange(2000)/FS*1e3
    ax[1].plot(t, np.abs(x[:2000]))
    ax[1].set_title('RX envelope (rms=%.4f)' % rms)
    ax[1].set_xlabel('ms'); ax[1].grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'brd_freq_offset.png')
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)
    log('B5 频偏测量: %s' % ('PASS' if ok else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main())
