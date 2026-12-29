#!/usr/bin/env python3
"""Inspect stored 2.4G OTA captures: coherence of the received TX tone = TX/RX relative phase stability."""
import os, sys, numpy as np
sys.stdout.reconfigure(encoding='utf-8')
D = os.environ.get('SDR_CAPTURE_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'local_artifacts', 'captures')) + os.sep
def analyze(name, fs=2.5e6, band=(30e3, 70e3)):
    try:
        x = np.fromfile(D + name, np.complex64)
    except Exception as e:
        print(name, 'ERR', e); return
    n = len(x); t = n / fs
    rms = np.sqrt(np.mean(np.abs(x)**2))
    print('==== %s: %d samples (%.2fs) rms=%.4g peak=%.4g' % (name, n, t, rms, np.abs(x).max()))
    # coarse spectrum in band (zoom)
    seg = 65536
    nseg = n // seg
    win = np.hanning(seg)
    acc = np.zeros(seg)
    for i in range(nseg):
        acc += np.abs(np.fft.fftshift(np.fft.fft(x[i*seg:(i+1)*seg] * win)))**2
    acc /= nseg
    f = np.fft.fftshift(np.fft.fftfreq(seg, 1/fs))
    m = (f > band[0]) & (f < band[1])
    pk = f[m][np.argmax(acc[m])]
    print('  strongest line in band: %.2f Hz (prominence vs band median %.1f dB)' % (pk, 10*np.log10(acc[m].max()/np.median(acc[m]))))
    # zoom on the line: mix down, LPF +-3 Hz, decimate to 1 kS/s
    tt = np.arange(n) / fs
    z = x * np.exp(-2j*np.pi*pk*tt)
    # decimate by 2500: 2.5MS/s -> 1 kS/s with FIR
    from numpy import convolve
    taps = np.hanning(4001); taps /= taps.sum()
    zf = convolve(z, taps, mode='same')[::2500]
    fsz = fs / 2500
    # amplitude/phase
    a = np.abs(zf); ph = np.unwrap(np.angle(zf))
    # instantaneous frequency (smoothed over 50 ms)
    inst = np.diff(ph) * fsz / (2*np.pi)
    k = 50
    insts = np.convolve(inst, np.ones(k)/k, mode='same')
    print('  line amplitude: mean %.4g  std/mean %.3f%%  min/max %.4g/%.4g' % (a.mean(), 100*a.std()/a.mean(), a.min(), a.max()))
    print('  mean inst. freq (after mix at peak) %.3f Hz; inst-freq std (50ms) %.3f Hz; p5/p95 %.3f/%.3f Hz' % (insts[200:-200].mean(), insts[200:-200].std(), *np.percentile(insts[200:-200],[5,95])))
    # phase noise PSD of the tone (single-sided, relative to carrier power)
    zz = zf - zf.mean()
    N = len(zz); W = np.hanning(N)
    P = np.abs(np.fft.fftshift(np.fft.fft(zz*W)))**2
    P /= (fsz * np.sum(W)**2) * 2   # PSD per Hz, both sides -> divide 2
    fc = np.fft.fftshift(np.fft.fftfreq(N, 1/fsz))
    C = np.abs(zf.mean())**2
    L = 10*np.log10(P / C + 1e-30)
    for off in [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 40, 80]:
        i = np.argmin(np.abs(fc - off)); j = np.argmin(np.abs(fc + off))
        print('    L(%5.1f Hz) = %6.1f dBc/Hz (neg side %6.1f)' % (off, L[i], L[j]))
    # phase residual after removing linear trend, in radians
    pr = ph - np.polyval(np.polyfit(np.arange(len(ph))/fsz, ph, 1), np.arange(len(ph))/fsz)
    print('  phase residual (detrended) rms = %.4f rad, p-p = %.3f rad' % (pr[100:-100].std(), np.ptp(pr[100:-100])))
    # amplitude ripple PSD (fading)
    aa = a - a.mean(); Pa = np.abs(np.fft.fftshift(np.fft.fft(aa*np.hanning(N))))**2/(fsz*np.sum(np.hanning(N))**2)
    for off in [0.5, 2, 10, 50]:
        i = np.argmin(np.abs(fc - off))
        print('    amp-noise PSD@%5.1f Hz = %.3g (rel^2/Hz)' % (off, Pa[i]/a.mean()**2))
for nm in sys.argv[1:] or ['_drift_seg.cf32', 'rt_am.cf32', 'rt_fm.cf32', 'camp_dig_last.cf32', 'b5_rt.cf32']:
    analyze(nm)
