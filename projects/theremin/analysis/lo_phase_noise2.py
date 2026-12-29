#!/usr/bin/env python3
"""Stored 2.4G OTA captures: find real lines, then measure coherence (TX/RX relative phase noise) of the strongest one."""
import os, sys, numpy as np
sys.stdout.reconfigure(encoding='utf-8')
D = os.environ.get('SDR_CAPTURE_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'local_artifacts', 'captures')) + os.sep
FS = 2.5e6
def fir_lp(ntaps, fc, fs):
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = 2 * fc / fs * np.sinc(2 * fc / fs * n) * np.hamming(ntaps)
    return h / h.sum()
def analyze(name):
    try:
        x = np.fromfile(D + name, np.complex64)
    except Exception as e:
        print(name, 'ERR', e); return
    n = len(x)
    rms = np.sqrt(np.mean(np.abs(x)**2))
    print('==== %s: %d samples (%.2fs) rms=%.4g' % (name, n, n / FS, rms))
    seg = 65536; nseg = n // seg; win = np.hanning(seg)
    acc = np.zeros(seg)
    for i in range(nseg):
        acc += np.abs(np.fft.fftshift(np.fft.fft(x[i*seg:(i+1)*seg] * win)))**2
    f = np.fft.fftshift(np.fft.fftfreq(seg, 1 / FS))
    med = np.median(acc)
    # peak search
    order = np.argsort(acc)[::-1]
    peaks = []
    for idx in order:
        if abs(f[idx]) < 500: continue          # skip DC region
        if any(abs(f[idx] - p[0]) < 20e3 for p in peaks): continue
        peaks.append((f[idx], 10*np.log10(acc[idx] / med)))
        if len(peaks) >= 5: break
    for fr, pr in peaks:
        print('   line @ %.1f Hz  prominence %.1f dB' % (fr, pr))
    if not peaks: return
    # choose strongest
    fpk = peaks[0][0]
    tt = np.arange(n) / FS
    z = x * np.exp(-2j*np.pi*fpk*tt)
    # 3-stage decimation: 2.5M -> 25k (x100) -> 2.5k (x10) -> 250 (x10)
    h1 = fir_lp(2001, 2e3, FS);  z1 = np.convolve(z, h1, mode='same')[::100]
    fs1 = FS / 100
    h2 = fir_lp(2001, 100, fs1); z2 = np.convolve(z1, h2, mode='same')[::10]
    fs2 = fs1 / 10
    h3 = fir_lp(2001, 25, fs2);  z3 = np.convolve(z2, h3, mode='same')[::10]
    fs3 = fs2 / 10                              # 250 S/s, LPF +-25 Hz
    z3 = z3[20:-20]
    a = np.abs(z3); ph = np.unwrap(np.angle(z3))
    k = 25
    inst = np.convolve(np.diff(ph) * fs3 / (2*np.pi), np.ones(k)/k, mode='same')
    sl = slice(50, -50)
    print('  -> strongest line %.1f Hz: amp mean %.4g, std %.2f%%, inst-freq mean %.3f Hz, std(100ms) %.3f Hz, p5/p95 %.2f/%.2f' % (
        fpk, a.mean(), 100*a.std()/a.mean(), inst[sl].mean(), inst[sl].std(), *np.percentile(inst[sl], [5, 95])))
    N = len(z3); W = np.hanning(N)
    zz = z3 - z3.mean()
    P = np.abs(np.fft.fftshift(np.fft.fft(zz * W)))**2
    P = P / (fs3 * np.sum(W)**2)          # two-sided PSD
    fc = np.fft.fftshift(np.fft.fftfreq(N, 1/fs3))
    C = np.abs(z3.mean())**2
    L = 10*np.log10(2*P / C + 1e-30)
    s = '    L(f): '
    for off in [0.5, 1, 2, 5, 10, 20]:
        i = np.argmin(np.abs(fc - off)); j = np.argmin(np.abs(fc + off))
        s += '%gHz=%.0f/%.0f  ' % (off, L[i], L[j])
    print(s)
    pr = ph - np.polyval(np.polyfit(np.arange(N)/fs3, ph, 1), np.arange(N)/fs3)
    print('  phase residual (detrended over 1 s) rms %.4f rad, p-p %.3f rad' % (pr[sl].std(), np.ptp(pr[sl])))
    # phase increments over 100 ms lags
    L10 = 25
    d = ph[L10:] - ph[:-L10]
    print('  phase change per 100 ms: std %.4f rad (=> freq std %.3f Hz), max |d| %.3f rad' % (d.std(), d.std()/(2*np.pi*0.1), np.abs(d).max()))
for nm in sys.argv[1:] or ['_drift_seg.cf32', 'rt_am.cf32', 'rt_fm.cf32', 'tone433_rx.cf32']:
    analyze(nm)
