#!/usr/bin/env python3
"""T0: FFT of the LAST L5 dump in L5_uart.log (09:20 run). Compare measured tone vs fs/1024 and 9x."""
import re
import numpy as np

LOG = r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_uart.log"
FS = 30.72e6
TONE_HZ = FS / 1024.0

txt = open(LOG, encoding="utf-8", errors="replace").read()
body = re.sub(r"\[\d\d:\d\d:\d\d\.\d\d\d\]\ ?", "", txt)
ms = re.findall(r"L5DUMP_BEGIN(.*?)L5DUMP_END", body, re.S)
print("num dumps found:", len(ms))
seg = ms[-1]
pairs = re.findall(r"\b([0-9a-fA-F]{4}),([0-9a-fA-F]{4})\b", seg)
print("IQ pairs:", len(pairs))

def s16(v): return v - 65536 if v > 32767 else v
i16 = np.array([s16(int(a,16)) for a,b in pairs], dtype=np.int64)
q16 = np.array([s16(int(b,16)) for a,b in pairs], dtype=np.int64)
z = (i16 + 1j*q16).astype(np.complex128)
N = len(z)
win = np.blackman(N)
Z = np.fft.fftshift(np.fft.fft(z*win))
mag = 20*np.log10(np.abs(Z)+1e-12)
freq = np.fft.fftshift(np.fft.fftfreq(N, 1/FS))

pw = np.abs(Z)**2
# phase-based freq estimate
ph = np.angle(np.mean(z[1:]*np.conj(z[:-1])))
est_f = ph/(2*np.pi)*FS
pk = int(np.argmax(mag))
print(f"peak bin = {freq[pk]:,.0f} Hz, expected fs/1024 = {TONE_HZ:,.0f} Hz, ratio = {freq[pk]/TONE_HZ:.3f}")
print(f"time-domain est freq = {est_f:,.0f} Hz, ratio = {abs(est_f)/TONE_HZ:.3f}")
print(f"I rms={np.sqrt((i16**2).mean()):.1f} Q rms={np.sqrt((q16**2).mean()):.1f}")
print(f"I max={i16.max()} min={i16.min()} Q max={q16.max()} min={q16.min()}")
print(f"DC: I mean={i16.mean():.2f} Q mean={q16.mean():.2f}")
# spur check
mask = np.ones(len(pw), bool)
lo = max(0,pk-10); hi = pk+11
mask[lo:hi] = False
spur = 10*np.log10(pw[mask].max())
peak = 10*np.log10(pw[pk])
print(f"largest spur = {spur:.1f} dB vs peak {peak:.1f} dB -> rel {spur-peak:.1f} dB")
print("first 16 I samples:", i16[:16].tolist())
print("first 16 Q samples:", q16[:16].tolist())
# distinct level count (periodicity signature)
iu = np.unique(i16); qu = np.unique(q16)
print(f"distinct I levels={len(iu)} Q levels={len(qu)}")
# check period-8
r = z[8:] * np.conj(z[:-8])
print(f"period-8 correlation |mean| = {abs(np.mean(r)):.1f} (vs mean power {np.mean(abs(z)**2):.1f})")
