# L6b: per-channel FFT of WiFi scan dumps (parse l6a_uart.log L6SCAN blocks)
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

lines = open(r'test_ws\l6a_uart.log').read().splitlines()
segs, cur = [], None
for l in lines:
    if l.startswith('L6SCAN_BEGIN'):
        cur = {'name': l.split()[1], 'rssi': l.split('rssi=')[1], 'data': []}
    elif l.startswith('L6SCAN_END'):
        segs.append(cur)
        cur = None
    elif cur is not None and len(l) == 9 and ',' in l:
        cur['data'].append(l)

fig, axs = plt.subplots(3, 1, figsize=(10, 11), sharex=True)
for ax, s in zip(axs, segs):
    d = [tuple(int(x, 16) for x in l.split(',')) for l in s['data']]
    iq = np.array(d, dtype=np.uint16).astype(np.int16).astype(np.float64)
    z = (iq[:, 0] + 1j * iq[:, 1]) / 32768
    w = np.fft.fftshift(np.fft.fft(z * np.hanning(len(z))))
    p = 20 * np.log10(np.abs(w) / np.max(np.abs(w)) + 1e-12)
    f = np.fft.fftshift(np.fft.fftfreq(len(z), 1 / 30.72e6)) / 1e3
    occ = np.mean(p > -40) * 100
    ax.plot(f, p, lw=0.5)
    ax.set_ylim([-100, 5])
    ax.grid(alpha=0.3)
    ax.set_ylabel('dB')
    rms = np.abs(z).std()
    ax.set_title(f"{s['name']}  RSSI={s['rssi']} dB  rms={rms:.4f} FS  occupancy(>-40dB)={occ:.1f}%")
    np.savetxt(rf"test_ws\l6b_iq_{s['name']}.txt", np.array(d, dtype=np.uint16), fmt='%04x,%04x')
axs[-1].set_xlabel('Baseband offset (kHz)')
plt.tight_layout()
plt.savefig(r'test_ws\l6b_wifi_scan.png', dpi=110)
print('saved plot + per-channel iq dumps')
