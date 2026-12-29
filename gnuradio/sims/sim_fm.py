#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A3: FM 调制解调闭环仿真(全 GNU Radio 标准块)。
发射: audio -> analog.frequency_modulator_fc(sens=2*pi*dev/fs) -> AWGN
接收: analog.quadrature_demod_cf(fs/(2*pi*dev)) -> 音频 LPF
判据: 解调音频与原音频相关系数 > 0.9;频谱可见 Carson 带宽
输出: sim_fm.png + sim_fm.log"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'sim_fm.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

FS     = 250e3
F_AUDIO= 1e3
DEV    = 25e3            # 最大频偏 (beta = dev/fa = 25, 窄基带演示)
SNR_DB = 20.0
DUR    = 0.5
SENS   = 2 * math.pi * DEV / FS     # frequency_modulator_fc 灵敏度 rad/sample
QGAIN  = FS / (2 * math.pi * DEV)   # quadrature_demod_cf 恢复增益 = 1/sens

def main():
    from gnuradio import gr, analog, blocks, filter as grfilter
    from gnuradio.fft import window

    n = int(FS * DUR)
    noise_amp = math.sqrt(10 ** (-SNR_DB / 10))   # FM 恒包络功率=1
    log('FM 闭环仿真: fs=%gk, faudio=%gk, dev=%gk, beta=%.0f, SNR=%gdB, sens=%.4f rad/样本'
        % (FS/1e3, F_AUDIO/1e3, DEV/1e3, DEV/F_AUDIO, SNR_DB, SENS))

    tb = gr.top_block('fm_sim')
    audio = analog.sig_source_f(FS, analog.GR_COS_WAVE, F_AUDIO, 1.0, 0)   # m(t), 幅度1
    fmod  = analog.frequency_modulator_fc(SENS)
    noise = analog.noise_source_c(analog.GR_GAUSSIAN, noise_amp)
    chan  = blocks.add_cc(1)
    qdem  = analog.quadrature_demod_cf(QGAIN)
    taps  = grfilter.firdes.low_pass(1.0, FS, 4e3, 2e3, window.WIN_HAMMING)
    lpf   = grfilter.fir_filter_fff(1, taps)
    head_tx = blocks.head(gr.sizeof_gr_complex, n)
    head_rx = blocks.head(gr.sizeof_float, n)
    head_ref= blocks.head(gr.sizeof_float, n)
    sink_tx = blocks.file_sink(gr.sizeof_gr_complex, os.path.join(HERE, 'fm_tx.cf32'))
    sink_rx = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, 'fm_rx.f32'))
    sink_ref= blocks.file_sink(gr.sizeof_float, os.path.join(HERE, 'fm_ref.f32'))

    tb.connect(audio, fmod)
    tb.connect(fmod, head_tx); tb.connect(head_tx, sink_tx)
    tb.connect(fmod, (chan, 0)); tb.connect(noise, (chan, 1))
    tb.connect(chan, qdem); tb.connect(qdem, lpf)
    tb.connect(lpf, head_rx); tb.connect(head_rx, sink_rx)
    tb.connect(audio, head_ref); tb.connect(head_ref, sink_ref)
    tb.run()

    ref = np.fromfile(os.path.join(HERE, 'fm_ref.f32'), np.float32).astype(np.float64)
    rx  = np.fromfile(os.path.join(HERE, 'fm_rx.f32'), np.float32).astype(np.float64)
    n_min = min(len(ref), len(rx))
    ref, rx = ref[:n_min], rx[:n_min]
    lag = _best_lag(ref, rx)
    if lag >= 0:
        ref_al, rx_al = ref[:len(rx)-lag], rx[lag:]
    else:
        ref_al, rx_al = ref[-lag:], rx[:len(ref)+lag]
    m = min(len(ref_al), len(rx_al)); ref_al, rx_al = ref_al[:m], rx_al[:m]
    ref0 = ref_al - ref_al.mean(); rx0 = rx_al - rx_al.mean()
    g = float(np.dot(ref0, rx0) / np.dot(ref0, ref0))
    corr = float(np.dot(ref0, rx0) / np.sqrt(np.dot(ref0, ref0) * np.dot(rx0, rx0)))
    # 解调增益校验: qdem 输出应≈m(t) -> g≈1
    log('群时延 lag=%d 样本 (%.0f us), 幅度拟合 g=%.4f' % (lag, abs(lag)/FS*1e6, g))
    log('相关系数 corr = %.5f   (判据 > 0.90)' % corr)
    log('Carson 带宽 2(dev+fa) = %g kHz' % (2*(DEV+F_AUDIO)/1e3))
    ok = corr > 0.90 and abs(g - 1.0) < 0.15

    import matplotlib.pyplot as plt
    tx = np.fromfile(os.path.join(HERE, 'fm_tx.cf32'), np.complex64)
    f = np.fft.fftshift(np.fft.fft(np.hanning(len(tx)) * tx.astype(np.complex128)))
    fax = np.fft.fftshift(np.fft.fftfreq(len(tx), 1/FS)) / 1e3
    psd = 20*np.log10(np.abs(f)/np.abs(f).max() + 1e-12)
    fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
    ax[0].plot(fax, psd, lw=0.4)
    ax[0].axvline(-2*(DEV+F_AUDIO)/1e3, ls=':', c='r'); ax[0].axvline(2*(DEV+F_AUDIO)/1e3, ls=':', c='r')
    ax[0].set_title('FM TX PSD, Carson 2(dev+fa)=%.0fk (dev=%dk, fa=%dk)' % (2*(DEV+F_AUDIO)/1e3, DEV/1e3, F_AUDIO/1e3))
    ax[0].set_xlabel('kHz'); ax[0].set_ylim(-60, 3); ax[0].grid(alpha=.3)
    t = np.arange(5000)/FS*1e3
    ax[1].plot(t, ref0[:5000], label='original m(t)')
    ax[1].plot(t, rx0[:5000], '--', label='demod')
    ax[1].set_title('original vs demod audio (corr=%.4f, g=%.3f)' % (corr, g))
    ax[1].set_xlabel('ms'); ax[1].legend(); ax[1].grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'sim_fm.png')
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)
    log('A3 FM 仿真: %s' % ('PASS' if ok else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok else 1

def _best_lag(ref, rx, max_lag=4000):
    n = min(20000, len(ref), len(rx))
    r = rx[:n+max_lag] - rx[:n+max_lag].mean()
    f = ref[:n] - ref[:n].mean()
    c = np.correlate(r, f, 'valid')
    return int(np.argmax(c))   # lag=i 即 rx 相对 ref 的延迟样本数

if __name__ == '__main__':
    sys.exit(main())
