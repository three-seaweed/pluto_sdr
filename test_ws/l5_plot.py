#!/usr/bin/env python3
"""L5 PNG spectrum plot using Pillow (matplotlib unavailable)."""
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FS = 30.72e6
d = np.loadtxt(r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_rx1_samples.csv",
               delimiter=",", skiprows=1)
z = d[:, 0] + 1j * d[:, 1]
N = len(z)
win = np.blackman(N)
Z = np.fft.fftshift(np.fft.fft(z * win))
mag = 20 * np.log10(np.abs(Z) + 1e-12)
freq = np.fft.fftshift(np.fft.fftfreq(N, 1 / FS))
half = freq >= 0
f, m = freq[half] / 1e6, mag[half]

pk = int(np.argmax(m))
print(f"peak {f[pk]*1e6:,.0f} Hz, {m[pk]:.1f} dB")

W, H = 1000, 620
L, R, T, B = 70, 20, 60, 50
img = Image.new("RGB", (W, H), "white")
dr = ImageDraw.Draw(img)
try:
    fnt = ImageFont.truetype("arial.ttf", 13)
    fntb = ImageFont.truetype("arialbd.ttf", 15)
except Exception:
    fnt = fntb = ImageFont.load_default()

mmin, mmax = m.min(), m[pk] + 5
def X(x): return L + (x - f.min()) / (f.max() - f.min()) * (W - L - R)
def Y(v): return H - B - (v - mmin) / (mmax - mmin) * (H - T - B)

dr.text((L, 15), "L5 SMA loopback (J112 TX->J110 RX), TX-injected BIST tone", font=fntb, fill="black")
dr.text((L, 34), f"peak {f[pk]*1e3:.2f} MHz   spur {m.max() if pk!=int(np.argmax(m)) else 0:.0f}", font=fnt, fill="gray")

for gx in np.arange(0, f.max() + 1, 2):
    dr.line([(X(gx), T), (X(gx), H - B)], fill=(230, 230, 230))
    dr.text((X(gx) - 6, H - B + 8), f"{gx:.0f}", font=fnt, fill="black")
for frac in np.linspace(mmin, mmax, 6):
    y = Y(frac)
    dr.line([(L, y), (W - R, y)], fill=(230, 230, 230))
    dr.text((8, y - 6), f"{frac:.0f} dB", font=fnt, fill="black")

pts = [(X(a), Y(b)) for a, b in zip(f, m)]
dr.line(pts, fill="blue", width=1)
dr.line([(L, T), (L, H - B), (W - R, H - B)], fill="black")
dr.text((W // 2 - 40, H - 22), "Frequency (MHz)", font=fnt, fill="black")

out = r"C:\Users\me\seme5\SDR\zynq\test_ws\L5_fft_spectrum.png"
img.save(out)
print("saved", out)
