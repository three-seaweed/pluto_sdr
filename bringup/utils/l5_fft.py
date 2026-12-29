#!/usr/bin/env python3
"""L5: parse UART dump -> FFT single-sided spectrum -> PNG + metrics."""
import re, sys
import numpy as np

LOG = r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_uart.log"
FS = 30.72e6          # RX sample rate (rx_path_clock_frequencies[-1])
TONE_HZ = FS / 1024.0 # sine_lut_iq = 1024-sample single-cycle sine
NEXP = 4096           # IQ pairs dumped

txt = open(LOG, encoding="utf-8", errors="replace").read()
# strip [timestamp] prefixes
body = re.sub(r"\[\d\d:\d\d:\d\d\.\d\d\d\]\ ?", "", txt)
ms = re.findall(r"L5DUMP_BEGIN(.*?)L5DUMP_END", body, re.S)
if not ms:
    print("ERROR: L5DUMP markers not found in", LOG)
    sys.exit(1)
seg = ms[-1]  # use the LAST dump (BIST run)
pairs = re.findall(r"\b([0-9a-fA-F]{4}),([0-9a-fA-F]{4})\b", seg)
print(f"parsed IQ pairs: {len(pairs)}")
def s16(v): return v - 65536 if v > 32767 else v
i16 = np.array([s16(int(a, 16)) for a, b in pairs], dtype=np.int16)
i16 = i16.astype(np.int64)
q16 = np.array([s16(int(b, 16)) for a, b in pairs], dtype=np.int16).astype(np.int64)

z = (i16 + 1j * q16).astype(np.complex128)
N = len(z)
win = np.blackman(N)
Z = np.fft.fftshift(np.fft.fft(z * win))
mag = 20 * np.log10(np.abs(Z) + 1e-12)
freq = np.fft.fftshift(np.fft.fftfreq(N, 1 / FS))
# single-sided: keep f >= 0
half = freq >= 0
f, mpsd = freq[half], mag[half]

pk = int(np.argmax(mpsd))
peak_f = f[pk]
# SNR: signal power in +-5 bins around peak vs total
pw = np.abs(Z) ** 2
sig_bins = np.arange(max(0, pk - 5), min(len(pw), pk + 6))
# account for fftshift mapping: index in Z = pk (already in shifted coords)
sig_pow = pw[sig_bins].sum()
tot_pow = pw[half].sum()
noise_pow = tot_pow - sig_pow
snr_db = 10 * np.log10(sig_pow / max(noise_pow, 1e-12))
# spur: strongest non-signal bin
tmp = mpsd.copy()
tmp[sig_bins - 0] = -999  # sig_bins are in half-coords? careful
# recompute in half coords
pwh = pw[half]
mask = np.ones(len(pwh), bool)
mask[max(0, pk - 5):pk + 6] = False
spur_db = 10 * np.log10(pwh[mask].max() + 1e-12)
spur_f = f[mask][int(np.argmax(pwh[mask]))]

# I/Q balance crude
amp_imb = 20 * np.log10(np.sqrt((i16.astype(float) ** 2).mean()) /
                        max(np.sqrt((q16.astype(float) ** 2).mean()), 1e-9))
xcorr = np.abs(np.sum(z * np.conj(z)))  # not meaningful; do quadrature method:
# phase estimate from mean of z * conj(z delayed 1)
ph = np.angle(np.mean(z[1:] * np.conj(z[:-1])))
est_f = ph / (2 * np.pi) * FS
print(f"peak bin freq = {peak_f:,.0f} Hz   expected {TONE_HZ:,.0f} Hz  "
      f"(err {peak_f - TONE_HZ:+,.0f} Hz, {abs(peak_f - TONE_HZ)/TONE_HZ*100:.2f}%)")
print(f"time-domain phase-est freq = {est_f:,.0f} Hz")
print(f"SNR (in-band/5bin vs rest) = {snr_db:.1f} dB")
print(f"largest spur = {spur_db:.1f} dB (rel peak {spur_db - mpsd[pk]:.1f} dB) @ {spur_f:,.0f} Hz")
print(f"I/Q rms amp imbalance = {amp_imb:+.2f} dB")
print(f"I rms={np.sqrt((i16**2).mean()):.1f} Q rms={np.sqrt((q16**2).mean()):.1f} "
      f"I max={i16.max()} min={i16.min()} Q max={q16.max()} min={q16.min()}")
print(f"DC: I mean={i16.mean():.1f} Q mean={q16.mean():.1f}")

try:
    import matplotlib
except ImportError:
    matplotlib = None

out_png = r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_fft_spectrum.png"
if matplotlib:
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 1, figsize=(10, 7))
    ax[0].plot(f / 1e6, mpsd, lw=0.7)
    ax[0].set_xlabel("MHz"); ax[0].set_ylabel("dBFS(arb)")
    ax[0].set_title(f"L5 SMA loopback single tone: peak {peak_f/1e3:.1f} kHz "
                    f"(theory {TONE_Hz/1e3:.1f} kHz), SNR~{snr_db:.0f} dB")
    ax[0].grid(True)
    zoom = (f > peak_f - 200e3) & (f < peak_f + 200e3)
    ax[1].plot(f[zoom] / 1e3, mpsd[zoom], lw=0.7)
    ax[1].axvline(TONE_HZ / 1e3, color="r", ls="--", label=f"theory {TONE_HZ/1e3:.0f} kHz")
    ax[1].set_xlabel("kHz"); ax[1].set_ylabel("dB"); ax[1].legend(); ax[1].grid(True)
    ax[1].set_title("zoom ±200 kHz")
    fig.tight_layout(); fig.savefig(out_png, dpi=120)
    print("PNG saved:", out_png)
else:
    print("matplotlib unavailable; numbers above are the deliverable")

np.savetxt(r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_rx1_samples.csv",
           np.column_stack([i16, q16]), fmt="%d,%d", delimiter=",",
           header="I,Q", comments="")
print("CSV saved: L5_rx1_samples.csv")
