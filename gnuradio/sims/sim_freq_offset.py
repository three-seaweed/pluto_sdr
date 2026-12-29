#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A4: 频偏估计器仿真验证(环回本振频偏测量的算法基线)。
场景: 接收单音 f_t,收发本振存在真实偏移 Δf(复乘 e^{-j2*pi*df*t} 模拟),加白噪声。
方法A: numpy Hann 加窗 FFT 峰值 + 3 点抛物线插值(离线细估)
方法B: GNU Radio 流图 —— 混频(-f_t) -> quadrature_demod_cf(1) -> 均值(相位斜率法)
       (B 是将来板上环回实测的同一套流图)
方法C(尽力而为,不判据): analog.pll_freqdet_cf 锁相环测频
判据: 方法B 对 Δf ∈ {10Hz,100Hz,1kHz,10kHz} 估计误差 < 1Hz(1s@250kSPS, SNR=30dB)
输出: sim_freq_offset.png + sim_freq_offset.log"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'sim_freq_offset.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

FS, N = 250e3, 250000        # 1 s @ 250 kSPS
F_TONE = 100e3
SNR_DB = 30.0
DFS = [10.0, 100.0, 1000.0, 10000.0]
SKIP = 5000                  # 方法B 去首尾暂态

def synthesize(df):
    """复单音 f_t + 本振偏移 df + 复高斯噪声 -> complex64."""
    t = np.arange(N) / FS
    x = np.exp(2j*np.pi*(F_TONE + df)*t)                    # 单位功率
    p = np.random.default_rng(20261126)
    sig_p = 10 ** (-SNR_DB / 10)
    nz = (p.standard_normal(N) + 1j*p.standard_normal(N)) * math.sqrt(sig_p/2)
    return (x + nz).astype(np.complex64)

def est_a(x):
    """方法A: FFT 峰值 + 对数幅度抛物线插值 -> (f_est, err)."""
    w = np.hanning(len(x))
    X = np.abs(np.fft.fft(w * x.astype(np.complex128)))
    k = int(np.argmax(X))
    a, b, c = np.log(X[k-1]), np.log(X[k]), np.log(X[k+1])
    delta = 0.5*(a - c) / (a - 2*b + c)                     # 抛物线顶点偏移
    return (k + delta) * FS / len(x)

def est_b(x):
    """方法B: GNU Radio 流图(混频+正交解调均值) -> df_est."""
    from gnuradio import gr, analog, blocks
    raw = os.path.join(HERE, '_fo_rx.cf32')
    out = os.path.join(HERE, '_fo_phi.f32')
    x.tofile(raw)
    tb = gr.top_block('fo_b')
    src = blocks.file_source(gr.sizeof_gr_complex, raw, False)
    lo  = analog.sig_source_c(FS, analog.GR_COS_WAVE, -F_TONE, 1.0, 0)
    mix = blocks.multiply_cc(1)
    qd  = analog.quadrature_demod_cf(1.0)
    snk = blocks.file_sink(gr.sizeof_float, out)
    snk.set_unbuffered(True)
    tb.connect(src, (mix, 0)); tb.connect(lo, (mix, 1))
    tb.connect(mix, qd); tb.connect(qd, snk)
    tb.run()          # file_source 有限长,自然结束
    phi = np.fromfile(out, np.float32).astype(np.float64)
    return float(np.mean(phi[SKIP:-SKIP]) * FS / (2*np.pi))

def est_c(x):
    """方法C: pll_freqdet_cf 直接测频(输出 rad/样本,含 f_t 本底)."""
    from gnuradio import gr, analog, blocks
    raw = os.path.join(HERE, '_fo_rx.cf32')
    out = os.path.join(HERE, '_fo_pll.f32')
    x.tofile(raw)
    loop_bw = 2*np.pi*200/FS
    tb = gr.top_block('fo_c')
    src = blocks.file_source(gr.sizeof_gr_complex, raw, False)
    pll = analog.pll_freqdet_cf(loop_bw, -0.9, 0.9)
    snk = blocks.file_sink(gr.sizeof_float, out)
    snk.set_unbuffered(True)
    tb.connect(src, pll); tb.connect(pll, snk)
    tb.run()
    f = np.fromfile(out, np.float32).astype(np.float64)
    return float(np.mean(f[SKIP:-SKIP]) * FS / (2*np.pi))

def main():
    log('频偏估计器仿真: fs=%gk, N=%d(1s), f_tone=%gk, SNR=%gdB'
        % (FS/1e3, N, F_TONE/1e3, SNR_DB))
    log('%-8s | %-12s %-10s | %-12s %-10s | %-12s' %
        ('df_true', 'A_est(Hz)', 'A_err', 'B_est(Hz)', 'B_err', 'C_est(Hz)'))
    ok_all = True
    rows = []
    for df in DFS:
        x = synthesize(df)
        fa = est_a(x); ea = fa - (F_TONE + df)
        fb = est_b(x); eb = fb - df
        try:
            fc = est_c(x); ec = fc - (F_TONE + df)
            cs = '%12.3f' % ec
        except Exception as e:
            fc = float('nan'); ec = float('nan'); cs = '   n/a'
        ok_b = abs(eb) < 1.0
        ok_all &= ok_b
        log('%-8.0f | %12.3f %10.3f | %12.3f %10.3f | %s %s' %
            (df, fa, ea, fb, eb, cs, '' if ok_b else '  <-- B超标'))
        rows.append((df, fa, fb))

    log('判据: 方法B 全部 |err|<1Hz -> %s' % ('PASS' if ok_all else 'FAIL'))
    ok = ok_all

    # ---------------- 图(取 df=1kHz 案例) ----------------
    import matplotlib.pyplot as plt
    x = synthesize(1000.0)
    w = np.hanning(N)
    X = np.abs(np.fft.fft(w * x.astype(np.complex128)))
    band = slice(int((F_TONE-2e3)/FS*N), int((F_TONE+2e3)/FS*N))
    fax = np.arange(N)/N*FS/1e3
    fig, ax = plt.subplots(2, 1, figsize=(10, 6.5))
    ax[0].plot(fax[band], 20*np.log10(X[band]/X[band].max()+1e-12), lw=0.5)
    ax[0].axvline((F_TONE+1000)/1e3, ls=':', c='r', label='true f_t+df')
    for df, fa, fb in rows:
        ax[0].axvline(fa/1e3, ls='--', alpha=.6)
    ax[0].set_title('RX PSD @30dB, FFT peak+parabolic estimates (dashed)')
    ax[0].set_xlabel('MHz? kHz'); ax[0].set_xlabel('kHz'); ax[0].legend(); ax[0].grid(alpha=.3)
    # 方法B 的相位斜率轨迹(观感)
    from gnuradio import gr, analog, blocks
    raw = os.path.join(HERE, '_fo_rx.cf32'); out = os.path.join(HERE, '_fo_phi.f32')
    x.tofile(raw)
    tb = gr.top_block('fo_plot')
    src = blocks.file_source(gr.sizeof_gr_complex, raw, False)
    lo = analog.sig_source_c(FS, analog.GR_COS_WAVE, -F_TONE, 1.0, 0)
    mix = blocks.multiply_cc(1); qd = analog.quadrature_demod_cf(1.0)
    snk = blocks.file_sink(gr.sizeof_float, out); snk.set_unbuffered(True)
    tb.connect(src, (mix, 0)); tb.connect(lo, (mix, 1)); tb.connect(mix, qd); tb.connect(qd, snk)
    tb.run()
    phi = np.fromfile(out, np.float32).astype(np.float64)
    t = np.arange(len(phi))/FS*1e3
    ax[1].plot(t[:20000], phi[:20000]*FS/(2*np.pi), lw=0.5)
    ax[1].axhline(1000, ls=':', c='r')
    ax[1].set_title('method B instantaneous offset estimate (rad/sample->Hz), true=1000Hz')
    ax[1].set_xlabel('ms'); ax[1].grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'sim_freq_offset.png')
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)
    for f_ in ('_fo_rx.cf32', '_fo_phi.f32', '_fo_pll.f32'):
        try: os.remove(os.path.join(HERE, f_))
        except OSError: pass
    log('A4 频偏估计器: %s' % ('PASS' if ok else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok else 1

if __name__ == '__main__':
    sys.exit(main())
