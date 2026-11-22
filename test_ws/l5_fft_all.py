#!/usr/bin/env python3
"""FFT each of the 3 L5 dumps in L5_uart.log separately."""
import re
import numpy as np

LOG = r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_uart.log"
FS = 30.72e6
txt = open(LOG, encoding="utf-8", errors="replace").read()
body = re.sub(r"\[\d\d:\d\d:\d\d\.\d\d\d\]\ ?", "", txt)
# split log into runs; each dump belongs to a run delimited by previous 500 lines? find run markers
runs = []
for m in re.finditer(r"L5DUMP_BEGIN(.*?)L5DUMP_END", body, re.S):
    start = body[:m.start()].rfind("successfully initialized")
    ctx = body[max(0,m.start()-3000):m.start()]
    tag = re.findall(r"\[(\d\d:\d\d:\d\d)\.[0-9]+ cf-ad9361-lpc: Successfully initialized \((\d+) Hz\)", ctx)
    runs.append((tag[-1] if tag else ("?","?"), m.group(1)))

def s16(v): return v - 65536 if v > 32767 else v
for i,(tag,seg) in enumerate(runs):
    pairs = re.findall(r"\b([0-9a-fA-F]{4}),([0-9a-fA-F]{4})\b", seg)
    ii = np.array([s16(int(a,16)) for a,b in pairs], dtype=np.int64)
    qq = np.array([s16(int(b,16)) for a,b in pairs], dtype=np.int64)
    z = (ii + 1j*qq).astype(np.complex128)
    N = len(z)
    Z = np.abs(np.fft.fftshift(np.fft.fft(z*np.blackman(N))))
    freq = np.fft.fftshift(np.fft.fftfreq(N, 1/FS))
    pk = int(np.argmax(Z))
    ph = np.angle(np.mean(z[1:]*np.conj(z[:-1])))
    est = abs(ph)/(2*np.pi)*FS
    r8 = abs(np.mean(z[8:]*np.conj(z[:-8])))
    r16 = abs(np.mean(z[16:]*np.conj(z[:-16])))
    mp = np.mean(abs(z)**2)
    # top 3 peak bins
    idx = np.argsort(Z)[::-1]
    seen = []
    for k in idx:
        if all(abs(freq[k]-f) > 200e3 for f,_ in seen):
            seen.append((freq[k], 20*np.log10(Z[k]/Z[pk])))
        if len(seen) == 3: break
    print(f"--- dump {i+1}: init@{tag[0]} clk={tag[1]} N={N}")
    print(f"    I/Q rms = {np.sqrt((ii**2).mean()):.0f}/{np.sqrt((qq**2).mean()):.0f}  DC I={ii.mean():.1f} Q={qq.mean():.1f}")
    print(f"    peak={freq[pk]/1e3:.1f} kHz  est(tdom)={est/1e3:.1f} kHz  expected 30.0 kHz")
    print(f"    period-8 corr={r8/mp:.3f} period-16 corr={r16/mp:.3f} (1.0=perfect tone)")
    print(f"    top peaks: " + ", ".join(f"{f/1e3:.0f}kHz({db:+.1f}dB)" for f,db in seen))
