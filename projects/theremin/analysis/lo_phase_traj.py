#!/usr/bin/env python3
"""Phase / amplitude trajectory of the received tone inside one 1 s capture: smooth wander (LO phase noise) or discrete jumps (DMA)?"""
import os, sys, numpy as np
sys.stdout.reconfigure(encoding='utf-8')
D = os.environ.get('SDR_CAPTURE_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'local_artifacts', 'captures')) + os.sep
FS = 2.5e6
def fir_lp(ntaps, fc, fs):
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = 2 * fc / fs * np.sinc(2 * fc / fs * n) * np.hamming(ntaps)
    return h / h.sum()
name = sys.argv[1]; fpk = float(sys.argv[2])
x = np.fromfile(D + name, np.complex64); n = len(x)
tt = np.arange(n) / FS
z = x * np.exp(-2j*np.pi*fpk*tt)
h1 = fir_lp(2001, 2e3, FS);  z1 = np.convolve(z, h1, mode='same')[::100]
h2 = fir_lp(2001, 100, FS/100); z2 = np.convolve(z1, h2, mode='same')[::10]   # 2500 S/s, +-100 Hz
fs2 = FS / 1000
a = np.abs(z2); ph = np.unwrap(np.angle(z2))
# high-time-resolution: per-sample phase increments (0.4 ms) at full resolution before decimation:
dph = np.diff(ph)
print('per-0.4ms phase increment: std %.4f rad, kurtosis-ish max/std %.1f' % (dph.std(), np.abs(dph).max()/dph.std()))
# jump detection: increments much larger than typical
thr = 8 * np.median(np.abs(dph - np.median(dph))) + 1e-12
jumps = np.where(np.abs(dph - np.median(dph)) > thr)[0]
print('large phase jumps (>%d x median abs dev): %d at sample idx' % (8, len(jumps)), jumps[:40])
# where do jumps fall relative to 8192-sample buffer boundaries (3.2768 ms)?
if len(jumps):
    tms = jumps / fs2 * 1e3
    print('  jump times(ms):', np.round(tms[:40], 2))
    print('  mod 3.2768 ms:', np.round(np.mod(tms, 3.2768), 2)[:40])
# trajectory print every 50 ms
N = len(ph)
tr = ph - np.polyval(np.polyfit(np.arange(N)/fs2, ph, 1), np.arange(N)/fs2)
print('t(ms)   amp(rel)   phase_resid(rad)')
for i in range(0, N, 125):
    print('%5.0f   %7.4f   %+.3f' % (i / fs2 * 1e3, a[i]/a.mean(), tr[i]))
