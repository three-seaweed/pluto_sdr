# step4_fft: cf-ad9361-lpc 原始捕获 Welch-PSD FFT（对照 L6b 裸机口径）
# 原始格式：int16 8通道交织 RX1_I,RX1_Q,TX1_I,TX1_Q,RX2_I,RX2_Q,TX2_I,TX2_Q
# 弱场优化：Welch 8 段平均 PSD；occupancy 在平滑 PSD 上按 >-40dB 统计
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

FS = 30.72e6
RSSI = {'ch1': '见日志', 'ch6': '见日志', 'ch11': '见日志'}
CHS = [('ch1 (2412MHz)', r'test_ws\final_rx_ch1.bin'),
       ('ch6 (2437MHz)', r'test_ws\final_rx_ch6.bin'),
       ('ch11 (2462MHz)', r'test_ws\final_rx_ch11.bin')]

fig, axs = plt.subplots(3, 1, figsize=(10, 11), sharex=True)
summary = []
for ax, (name, path) in zip(axs, CHS):
    raw = np.fromfile(path, dtype=np.int16)
    frames = raw.reshape(-1, 8)
    z = (frames[:, 0] + 1j * frames[:, 1]) / 32768.0
    tx1 = np.abs(frames[:, 2] + 1j * frames[:, 3]).std()
    rx2 = np.abs(frames[:, 4] + 1j * frames[:, 5]).std()
    # Welch PSD：8 段各 2048
    seg = 2048; nseg = len(z) // seg; win = np.hanning(seg)
    psd = np.zeros(seg)
    for i in range(nseg):
        s = z[i*seg:(i+1)*seg] * win
        psd += np.abs(np.fft.fftshift(np.fft.fft(s)))**2
    psd /= nseg
    p = 10 * np.log10(psd / psd.max() + 1e-12)
    f = np.fft.fftshift(np.fft.fftfreq(seg, 1 / FS)) / 1e6
    occ = np.mean(p > -40) * 100
    over = np.where(p > -40)[0]
    if len(over):
        brk = np.where(np.diff(over) > 5)[0]
        spans = np.split(over, brk + 1)
        wide = [(s[-1]-s[0]) * (FS/seg) / 1e6 for s in spans]
        humps = sum(1 for w_ in wide if w_ > 4)
        tot_bw = sum(w_ for w_ in wide if w_ > 4)
    else:
        humps, tot_bw = 0, 0.0
    rms = np.abs(z).std()
    summary.append((name, rms, occ, humps, tot_bw))
    ax.plot(f, p, lw=0.6)
    ax.set_ylim([-80, 3]); ax.grid(alpha=0.3); ax.set_ylabel('dB')
    ax.set_title(f'Linux {name} MGC60dB: rms={rms*100:.3f}%FS occ(>-40dB)={occ:.1f}% '
                 f'OFDM墩={humps} 占带宽={tot_bw:.1f}MHz [tx1_rms={tx1:.1f}c rx2_rms={rx2:.1f}c]')
axs[-1].set_xlabel('Baseband offset (MHz)')
plt.tight_layout()
plt.savefig(r'test_ws\step4_wifi_scan.png', dpi=110)

print()
print('=== STEP4 Linux RX1 @ MGC60dB（Welch 8x2048）===')
for name, rms, occ, h, tw in summary:
    print(f'{name:16s} rms={rms*100:.3f}%FS occ={occ:5.1f}% OFDM墩(>4MHz)={h} 总占带={tw:.1f}MHz')
print()
print('--- L6b 裸机基线（11-22 当日强场，MGC40dB，2048点单窗）---')
print('ch1  occ=0.3%（无墩）；ch6 occ=39.3% 3墩；ch11 occ=29.2% 2墩')
