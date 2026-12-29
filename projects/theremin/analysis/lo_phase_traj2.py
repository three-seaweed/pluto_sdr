#!/usr/bin/env python3
"""rt_am carrier (2.4G OTA, 50 kHz carrier of an AM signal): separate DMA glitch events from smooth LO wander."""
import os, sys, numpy as np
sys.stdout.reconfigure(encoding='utf-8')
D = os.environ.get('SDR_CAPTURE_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'local_artifacts', 'captures')) + os.sep
FS = 2.5e6
def fir_lp(ntaps, fc, fs):
    n = np.arange(ntaps) - (ntaps - 1) / 2
    h = 2 * fc / fs * np.sinc(2 * fc / fs * n) * np.hamming(ntaps)
    return h / h.sum()
name = sys.argv[1]; fpk = float(sys.argv[2]); f_chn = float(sys.argv[3]) if len(sys.argv) > 3 else 0
x = np.fromfile(D + name, np.complex64); n = len(x)
if f_chn:   # select one RX channel of interleaved I/Q?? (not needed: file is complex)
    pass
tt = np.arange(n) / FS
z = x * np.exp(-2j*np.pi*fpk*tt)
h1 = fir_lp(4001, 300, FS);  z1 = np.convolve(z, h1, mode='same')[::250]     # 10 kS/s +-300 Hz
fs1 = FS / 250
a = np.abs(z1); ph = np.unwrap(np.angle(z1))
# fine-grained: use wide signal for glitch detection: amplitude of the raw (|x|) dips
env = np.abs(z)  # around the carrier
med = np.median(env)
lo = env < 0.9 * med
# group contiguous low samples
idx = np.where(lo)[0]
groups = []
if len(idx):
    start = idx[0]; prev = idx[0]
    for i in idx[1:]:
        if i != prev + 1:
            groups.append((start, prev)); start = i
        prev = i
    groups.append((start, prev))
print('carrier amp median %.4g; amplitude-dip events (<90%%): %d' % (med, len(groups)))
for g in groups[:30]:
    s, e = g
    # phase across the event (use 200-sample averages before/after)
    p0 = np.angle(np.mean(z[max(0,s-400):s-100])); p1 = np.angle(np.mean(z[e+100:e+400]))
    d = np.angle(np.exp(1j*(p1 - p0)))
    print('  event @ %.3f ms (len %d samp, buf-boundary mod 3.2768ms=%.2f): phase step %+.3f rad = %+.2f samples' % (s/FS*1e3, e-s+1, (s/FS*1e3) % 3.2768, d, d/(2*np.pi*fpk/FS)))
# clean-segment phase noise: split by events, take longest clean stretch in z1
bounds = [0] + [int(s*250/FS*1) for s, e in groups] + [len(ph)]
# map to decimated index
b2 = [int(g[0]/250) for g in groups]
segs = []; last = 0
for b in b2:
    segs.append((last, b)); last = b
segs.append((last, len(ph)))
segs = [s for s in segs if s[1] - s[0] > 300]
segs.sort(key=lambda s: s[1]-s[0], reverse=True)
s0, s1 = segs[0]
p = ph[s0+100:s1-100]; t = np.arange(len(p))/fs1
c = np.polyfit(t, p, 1); r = p - np.polyval(c, t)
print('longest clean stretch %.1f ms: slope %.3f rad/s (%.3f Hz offset from mix), residual std %.4f rad' % (len(p)/fs1*1e3, c[0], c[0]/2/np.pi, r.std()))
# frequency wander inside the clean stretch (100 ms averages)
k = 1000
f_inst = np.diff(p)/ (2*np.pi) * fs1
if len(f_inst) > 2*k:
    fv = np.array([f_inst[i:i+k].mean() for i in range(0, len(f_inst)-k, k)])
    print('  100 ms-mean frequency: ', np.round(fv, 3))
