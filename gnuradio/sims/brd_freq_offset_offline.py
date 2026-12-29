#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B5 离线频偏测量分析:板上 DDS 复音(+100kHz)SMA 环回采集的 sc16 4ch 文件。
文件格式: iio_readdev cf-ad9361-lpc, 4ch 交错 S16: [RX1_I, RX1_Q, RX2_I, RX2_Q]
方法: Hann FFT 峰值 + 对数抛物线插值 -> ΔLO = f_meas - 100kHz
判据: 峰纯度 > 20dB;ΔLO 报告(0.1s 记录精度约 ±3Hz)
输出: brd_freq_offset_offline.log + brd_freq_offset_offline.png"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'brd_freq_offset_offline.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

FS = 2500000.0       # 板上 ad9361 sampling_frequency 设定值(以读回值为准)
F_TONE = 100e3
N_SET = 250000       # iio_readdev -s

def main(path):
    raw = np.fromfile(path, np.int16)
    if len(raw) < 4000:
        log('FATAL: 文件过小 %d 样本' % len(raw))
        return 1
    n_sets = len(raw) // 4
    raw = raw[:n_sets*4].reshape(n_sets, 4)
    rx1 = raw[:, 0].astype(np.float64) + 1j * raw[:, 1].astype(np.float64)
    fs_eff = FS * n_sets / N_SET     # 若板上实际率与设定不同按比例修正不了,仅提示
    log('样本组=%d (期望 %d), 实际文件率=%gk (设定 %gM)' % (n_sets, N_SET, fs_eff/1e3, FS/1e6))
    rms = float(np.sqrt(np.mean(np.abs(rx1)**2)))
    log('RX1 rms=%.1f (满量程 32768)' % rms)
    if rms < 50:
        log('WARN: rms 过低——检查 TX 是否解禁/SMA 环回线是否接好')

    w = np.hanning(len(rx1))
    X = np.abs(np.fft.fft(w * rx1))
    # 峰搜索:DDS 寄存器先验窗 ±1kHz(读回 99984Hz;数字环回杂散直通,宽窗必被带偏)
    k0 = int((F_TONE-1e3)/FS*len(X)); k1 = int((F_TONE+1e3)/FS*len(X))
    k0, k1 = max(k0, 2), min(k1, len(X)-2)
    kk = k0 + int(np.argmax(X[k0:k1]))
    a, b, c = np.log(X[kk-1]), np.log(X[kk]), np.log(X[kk+1])
    delta = 0.5*(a - c) / (a - 2*b + c)
    f_meas = (kk + delta) * FS / len(X)
    # 音显著度:音带峰 / 杂散噪声带(20k..600kHz)中位数(>20dB 判据)
    nz = X[int(20e3/(FS/len(X))):int(600e3/(FS/len(X)))]
    sig_db = 20*math.log10(float(X[kk]) / float(np.median(nz)))
    d_lo = f_meas - F_TONE
    log('音测量值 = %.2f Hz (设定 %g Hz,先验窗 ±10kHz)' % (f_meas, F_TONE))
    log('** 本振频偏 ΔLO = RX_LO - TX_LO = %.2f Hz **' % d_lo)
    log('合成器偏差 = %.3f ppm @2.412GHz' % (d_lo / 2412e6 * 1e6))
    log('音显著度(峰/杂散中位) = %.1f dB (判据 > 20dB)' % sig_db)
    ok = sig_db > 20 and rms > 50

    import matplotlib.pyplot as plt
    band = slice(max(kk-1500,0), min(kk+1500,len(X)))
    fax = np.arange(len(X))/len(X)*FS/1e3
    fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
    ax[0].plot(fax[band], 20*np.log10(X[band]/X.max()+1e-12), lw=0.5)
    ax[0].axvline(F_TONE/1e3, ls=':', c='r')
    ax[0].set_title('loopback tone: dLO=%.2fHz (%.3fppm), sig %.1fdB' % (d_lo, d_lo/2412e6*1e6, sig_db))
    ax[0].set_xlabel('kHz'); ax[0].grid(alpha=.3)
    t = np.arange(2000)/FS*1e3
    ax[1].plot(t, np.abs(rx1[:2000]))
    ax[1].set_title('RX1 envelope (rms=%.1f)' % rms)
    ax[1].set_xlabel('ms'); ax[1].grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'brd_freq_offset_offline.png')
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)
    log('B5 离线频偏测量: %s' % ('PASS' if ok else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok else 1

if __name__ == '__main__':
    p = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'brd_fo_rx.bin')
    sys.exit(main(p))
