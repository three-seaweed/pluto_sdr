#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B6+B7: 板上 AM/FM 实时调制解调闭环(SMA 电缆环回 J112->J110, FDD 同流图收发)。
每实验: TX 音频调制 -> fmcomms2_sink || fmcomms2_source -> 解调 -> 文件
       -> 与调制器输入的原始音频(同流图采样)相关对齐判据。
AM: audio 1kHz mu=0.5 -> 复包络 -> am_demod_cf
FM: audio 1kHz dev=25k -> frequency_modulator_fc -> quadrature_demod_cf
判据: 各自 corr > 0.8;AM mu 恢复误差 < 15%;FM 幅度拟合 g≈1±0.2
输出: brd_amfm.log + brd_am.png / brd_fm.png"""
import os, sys, math
os.environ.setdefault('MPLBACKEND', 'Agg')
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'brd_amfm.log')
_lines = []
def log(s=''):
    print(s)
    _lines.append(str(s))

URI     = 'ip:172.28.48.1:30431'   # iiod 实测端口 30431,经 Windows portproxy 桥
FS      = 2500000
LO_HZ   = 2412000000
F_AUDIO = 1e3
DUR     = 1.0
BUF     = 32768
TX_ATT  = 40.0          # 电缆直连无衰减器,安全口径 −40dB/余量47dB
RX_GAIN = 40.0
CARRIER = 50e3          # AM 复基带载波
DEV     = 25e3          # FM 频偏
AM_DEMOD_GAIN = 0.5     # am_demod_cf optfir 固定增益(仿真阶段实测确认)

def _run_exp(kind):
    """kind: 'am'|'fm'. 返回 (ref, rx, corr, g, extra_dict)."""
    from gnuradio import gr, analog, blocks, filter as grfilter, iio
    from gnuradio.fft import window

    n = int(FS * DUR)
    tb = gr.top_block('brd_%s' % kind)
    audio = analog.sig_source_f(FS, analog.GR_COS_WAVE, F_AUDIO, 1.0, 0)
    sink = iio.fmcomms2_sink_fc32(URI, [True, False], BUF, False)
    sink.set_frequency(LO_HZ)
    sink.set_samplerate(FS)
    sink.set_attenuation(0, TX_ATT)
    sink.set_bandwidth(200000)
    src = iio.fmcomms2_source_fc32(URI, [True, False], BUF)
    src.set_frequency(LO_HZ)
    src.set_samplerate(FS)
    src.set_gain_mode(0, 'manual')
    src.set_gain(0, RX_GAIN)
    src.set_quadrature(True); src.set_rfdc(True); src.set_bbdc(True)

    scale = blocks.multiply_const_cc([0.35])
    head_tx = blocks.head(gr.sizeof_gr_complex, n)
    sink_tx = blocks.file_sink(gr.sizeof_gr_complex, os.path.join(HERE, '_brd_tx.cf32'))
    head_ref = blocks.head(gr.sizeof_float, n)
    sink_ref = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, '_brd_ref.f32'))
    head_rx = blocks.head(gr.sizeof_gr_complex, n)
    sink_raw = blocks.file_sink(gr.sizeof_gr_complex, os.path.join(HERE, '_brd_rxraw.cf32'))

    tb.connect(audio, head_ref); tb.connect(head_ref, sink_ref)
    if kind == 'am':
        add_dc = blocks.add_const_vff([1.0])
        f2c = blocks.float_to_complex(1)
        carrier = analog.sig_source_c(FS, analog.GR_COS_WAVE, CARRIER, 1.0, 0)
        mixer = blocks.multiply_cc(1)
        tb.connect(audio, add_dc); tb.connect(add_dc, f2c)
        tb.connect(f2c, (mixer, 0)); tb.connect(carrier, (mixer, 1))
        tb.connect(mixer, scale)
        demod = analog.am_demod_cf(FS, 1, 5e3, 7.5e3)
        head_dem = blocks.head(gr.sizeof_float, n)
        sink_dem = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, '_brd_rx.f32'))
        tb.connect(src, demod); tb.connect(demod, head_dem); tb.connect(head_dem, sink_dem)
    else:
        sens = 2 * math.pi * DEV / FS
        fmod = analog.frequency_modulator_fc(sens)
        tb.connect(audio, fmod); tb.connect(fmod, scale)
        qgain = FS / (2 * math.pi * DEV)
        qdem = analog.quadrature_demod_cf(qgain)
        taps = grfilter.firdes.low_pass(1.0, FS, 4e3, 2e3, window.win_type.WIN_HAMMING)
        lpf = grfilter.fir_filter_fff(1, taps)
        head_dem = blocks.head(gr.sizeof_float, n)
        sink_dem = blocks.file_sink(gr.sizeof_float, os.path.join(HERE, '_brd_rx.f32'))
        tb.connect(src, qdem); tb.connect(qdem, lpf)
        tb.connect(lpf, head_dem); tb.connect(head_dem, sink_dem)

    tb.connect(scale, head_tx); tb.connect(head_tx, sink_tx)
    tb.connect(src, head_rx); tb.connect(head_rx, sink_raw)
    tb.run()

    ref = np.fromfile(os.path.join(HERE, '_brd_ref.f32'), np.float32).astype(float)
    rx  = np.fromfile(os.path.join(HERE, '_brd_rx.f32'), np.float32).astype(float)
    raw = np.fromfile(os.path.join(HERE, '_brd_rxraw.cf32'), np.complex64)
    rms = float(np.sqrt(np.mean(np.abs(raw[:len(raw)//2])**2)))
    for f_ in ('_brd_tx.cf32', '_brd_rxraw.cf32', '_brd_ref.f32', '_brd_rx.f32'):
        try: os.remove(os.path.join(HERE, f_))
        except OSError: pass

    m = min(len(ref), len(rx))
    ref, rx = ref[:m], rx[:m]
    lag = _best_lag(ref, rx, max_lag=60000)
    ref_al, rx_al = ref[:m-lag], rx[lag:]
    k = min(len(ref_al), len(rx_al)); ref_al, rx_al = ref_al[:k], rx_al[:k]
    ref0 = ref_al - ref_al.mean(); rx0 = rx_al - rx_al.mean()
    g = float(np.dot(ref0, rx0) / np.dot(ref0, ref0))
    corr = float(np.dot(ref0, rx0) / np.sqrt(np.dot(ref0, ref0) * np.dot(rx0, rx0)))
    extra = {'rms': rms, 'lag': lag}
    if kind == 'am':
        mu_est = g * AM_DEMOD_GAIN * (1.0 / AM_DEMOD_GAIN) * 1.0
        # ref=1*m(amp1); demod=0.5*(env-DC)=0.5*mu*m*硬件缩放(rms 相关, 由 g 归一)
        # 硬件链路缩放对 corr 无影响;mu 恢复需要绝对定标: demod/0.5 = mu*m*g_hw
        # g_hw=链路增益(0.35*RX链) 未知绝对值 -> 用 env(raw 包络) 恢复 mu 更稳:
        env = np.abs(raw[:min(400000, len(raw))].astype(np.complex128))
        mu_hw = (env.max() - env.min()) / (env.max() + env.min())
        extra['mu_est'] = mu_hw
    return ref_al, rx_al, corr, g, extra

def _best_lag(ref, rx, max_lag=4000):
    n = min(40000, len(ref), len(rx))
    r = rx[:n+max_lag] - rx[:n+max_lag].mean()
    f = ref[:n] - ref[:n].mean()
    c = np.correlate(r, f, 'valid')
    return int(np.argmax(c))

def main():
    from gnuradio import gr, analog, blocks
    ok_all = True
    log('B6/B7 板上 AM/FM 实时闭环: uri=%s fs=%gM LO=%gM TXatt=-%gg RXgain=%gdB'
        % (URI, FS/1e6, LO_HZ/1e6, TX_ATT, RX_GAIN))

    # ---------- AM ----------
    ref, rx, corr, g, ex = _run_exp('am')
    mu_est = ex.get('mu_est', float('nan'))
    log('[B6 AM] rx rms=%.4f lag=%d corr=%.5f (判据>0.8) | 包络恢复 mu=%.3f (真值0.5, 判据±0.15)'
        % (ex['rms'], ex['lag'], corr, mu_est))
    ok_am = corr > 0.8 and abs(mu_est - 0.5) < 0.15
    ok_all &= ok_am
    _plot('am', ref, rx, corr, ok_am)

    # ---------- FM ----------
    ref, rx, corr, g, ex = _run_exp('fm')
    log('[B7 FM] rx rms=%.4f lag=%d corr=%.5f (判据>0.8) | 幅度拟合 g=%.3f (判据0.8~1.2)'
        % (ex['rms'], ex['lag'], corr, g))
    ok_fm = corr > 0.8 and 0.8 < g < 1.2
    ok_all &= ok_fm
    _plot('fm', ref, rx, corr, ok_fm)

    log('B6/B7 AM/FM 实时闭环: %s' % ('PASS' if ok_all else 'FAIL'))
    with open(LOG, 'w', encoding='utf-8') as fp:
        fp.write('\n'.join(_lines) + '\n')
    return 0 if ok_all else 1

def _plot(kind, ref, rx, corr, ok):
    import matplotlib.pyplot as plt
    n = min(20000, len(ref), len(rx))
    t = np.arange(n) / FS * 1e3
    ref0 = ref[:n] - ref[:n].mean(); rx0 = rx[:n] - rx[:n].mean()
    gg = np.dot(ref0, rx0)/np.dot(ref0, ref0)
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.plot(t, ref0, label='TX audio m(t)')
    ax.plot(t, rx0/(abs(gg) or 1), '--', label='RX demod')
    ax.set_title('%s board loopback corr=%.4f (%s)' % (kind.upper(), corr, 'PASS' if ok else 'FAIL'))
    ax.set_xlabel('ms'); ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout()
    png = os.path.join(HERE, 'brd_%s.png' % kind)
    fig.savefig(png, dpi=110); plt.close(fig)
    log('图: %s' % png)

if __name__ == '__main__':
    sys.exit(main())
