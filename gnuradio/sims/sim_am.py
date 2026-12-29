#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A2: AM-DSB/C 调制解调闭环仿真(全 GNU Radio 标准块)。
发射: audio+DC -> float_to_complex -> ×载波 -> AWGN
接收: analog.am_demod_cf(包络检测 + DC 阻隔 + 音频 LPF)
判据: 解调音频与原音频相关系数 > 0.9,调制度恢复 |mu_est/mu-1| < 10%
输出: sim_am.png + sim_am.log"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'sim_am.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

# ---------------- 参数 ----------------
FS       = 250e3        # 采样率
F_AUDIO  = 1e3          # 音频频率
F_CARRIER= 50e3         # 载波频率(复基带内)
MU       = 0.5          # 调制度
SNR_DB   = 20.0         # 信道信噪比
DUR      = 0.5          # 时长(s)
P_SIG    = 1 + MU*MU/2  # (1+mu·cos)^2 均值

def main():
    from gnuradio import gr, analog, blocks

    n = int(FS * DUR)
    noise_amp = math.sqrt(P_SIG * 10 ** (-SNR_DB / 10))
    log('AM-DSB/C 闭环仿真: fs=%gk, faudio=%gk, fcarrier=%gk, mu=%.2f, SNR=%gdB, N=%d'
        % (FS/1e3, F_AUDIO/1e3, F_CARRIER/1e3, MU, SNR_DB, n))

    tb = gr.top_block('am_sim')
    # ---- 发射链 ----
    audio  = analog.sig_source_f(FS, analog.GR_COS_WAVE, F_AUDIO, MU, 0)   # m(t)
    add_dc = blocks.add_const_vff([1.0])                                   # 1+mu·m(t)
    f2c    = blocks.float_to_complex(1)
    carrier= analog.sig_source_c(FS, analog.GR_COS_WAVE, F_CARRIER, 1.0, 0)
    mixer  = blocks.multiply_cc(1)
    # ---- 信道 ----
    noise  = analog.noise_source_c(analog.GR_GAUSSIAN, noise_amp)
    chan   = blocks.add_cc(1)
    # ---- 接收链 ----
    demod  = analog.am_demod_cf(FS, 1, 5e3, 7.5e3)   # 包络 + dc_blocker + LPF
    sink_tx  = blocks.file_sink(gr.sizeof_gr_complex, os.path.join(HERE, 'am_tx.cf32'))
    sink_tx.set_unbuffered(False)
    sink_ref = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, 'am_ref.f32'))
    sink_rx  = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, 'am_rx.f32'))
    # 无限源流图:每个 file_sink 前挂 head(n) 显式限长(GRC 标准做法)
    head_tx  = blocks.head(gr.sizeof_gr_complex, n)
    head_ref = blocks.head(gr.sizeof_float, n)
    head_rx  = blocks.head(gr.sizeof_float, n)

    tb.connect(audio, add_dc); tb.connect(add_dc, f2c)
    tb.connect(f2c, (mixer, 0)); tb.connect(carrier, (mixer, 1))
    tb.connect(mixer, head_tx); tb.connect(head_tx, sink_tx)
    tb.connect(mixer, (chan, 0)); tb.connect(noise, (chan, 1))
    tb.connect(chan, demod)
    tb.connect(audio, head_ref); tb.connect(head_ref, sink_ref)
    tb.connect(demod, head_rx); tb.connect(head_rx, sink_rx)
    tb.run()

    # ---------------- 后处理 ----------------
    ref = np.fromfile(os.path.join(HERE, 'am_ref.f32'), np.float32)
    rx  = np.fromfile(os.path.join(HERE, 'am_rx.f32'), np.float32)
    n_min = min(len(ref), len(rx))
    ref, rx = ref[:n_min].astype(np.float64), rx[:n_min].astype(np.float64)

    # 相关-滞后搜索(消 FIR/dc_blocker 群时延)
    lag = _best_lag(ref, rx)
    rx_al = rx[lag:] if lag >= 0 else rx
    ref_al = ref[:len(rx_al)] if lag >= 0 else ref[-lag:][:len(rx_al)]
    m = min(len(ref_al), len(rx_al)); ref_al, rx_al = ref_al[:m], rx_al[:m]
    # 去均值 + 最小二乘幅度拟合
    ref0 = ref_al - ref_al.mean(); rx0 = rx_al - rx_al.mean()
    g = float(np.dot(ref0, rx0) / np.dot(ref0, ref0))
    fit = g * ref0
    corr = float(np.dot(fit, rx0) / np.sqrt(np.dot(fit, fit) * np.dot(rx0, rx0)))
    # mu 恢复: am_demod_cf 内部 optfir 增益硬编码 0.5(输出设计满幅 [-1,+1]),
    # 故 rx = 0.5·mu·m_norm;ref=m(t)=mu·m_norm -> mu_est = MU·g/0.5
    AM_DEMOD_GAIN = 0.5
    mu_est = MU * g / AM_DEMOD_GAIN
    err_mu = abs(mu_est / MU - 1)

    log('群时延 lag=%d 样本 (%.1f us)' % (lag, abs(lag)/FS*1e6))
    log('相关系数 corr = %.5f   (判据 > 0.90)' % corr)
    log('调制度恢复 mu_est = %.4f (真值 %.2f), 相对误差 %.2f%%  (判据 < 10%%)'
        % (mu_est, MU, err_mu*100))
    ok = corr > 0.90 and err_mu < 0.10

    # ---------------- 图 ----------------
    import matplotlib.pyplot as plt
    tx = np.fromfile(os.path.join(HERE, 'am_tx.cf32'), np.complex64)
    f = np.fft.fftshift(np.fft.fft(np.hanning(len(tx)) * tx.astype(np.complex128)))
    fax = np.fft.fftshift(np.fft.fftfreq(len(tx), 1/FS)) / 1e3
    psd = 20*np.log10(np.abs(f) / np.abs(f).max() + 1e-12)

    fig, ax = plt.subplots(3, 1, figsize=(10, 9))
    ax[0].plot(fax, psd, lw=0.4)
    ax[0].set_title('AM TX PSD: carrier +/- %gk sidebands (mu=%.2f)' % (F_AUDIO/1e3, MU))
    ax[0].set_xlabel('kHz'); ax[0].set_ylim(-60, 3); ax[0].grid(alpha=.3)
    t = np.arange(5000) / FS * 1e3
    ax[1].plot(t, ref[:5000], label='original m(t)')
    ax[1].plot(t, rx0[:5000]/(abs(g) or 1) + ref0[:5000].mean(), '--', label='demod (lag-corrected)')
    ax[1].set_title('original vs demod audio (corr=%.4f)' % corr)
    ax[1].set_xlabel('ms'); ax[1].legend(); ax[1].grid(alpha=.3)
    env = np.abs(tx[:5000].astype(np.complex128))
    ax[2].plot(t, env)
    ax[2].set_title('RX envelope |x| (expect 1+%.1f*cos)' % MU)
    ax[2].set_xlabel('ms'); ax[2].grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'sim_am.png')
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)
    log('A2 AM 仿真: %s' % ('PASS' if ok else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok else 1

def _best_lag(ref, rx, max_lag=4000):
    """互相关峰值滞后(样本). valid 模式: c[i]=sum(rx[i+m]*ref[m]), lag=i 即 rx 相对 ref 的延迟."""
    n = min(20000, len(ref), len(rx))
    r = rx[:n+max_lag] - rx[:n+max_lag].mean()
    f = ref[:n] - ref[:n].mean()
    c = np.correlate(r, f, 'valid')
    return int(np.argmax(c))

if __name__ == '__main__':
    sys.exit(main())
