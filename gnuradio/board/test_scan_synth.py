# 合成数据自检 gr_scan433 全链路(不经硬件): 底噪 + 433.92 强音 + 439.0 弱音
# 期望: 检出两段占用, 推荐空点避开它们
import sys, os
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gr_scan433 as g

FS = 2500000
rng = np.random.default_rng(7)
state = {'lo': 425e6}

class FakeChan(object):
    pass

class FakeIIO(object):
    def __init__(s, *a):
        pass
    def find_dev(s, name):
        return name
    def chan(s, dev, name, out):
        return FakeChan()
    def wr(s, c, a, v, k='ll'):
        if a == 'frequency':
            state['lo'] = int(v)
    def rd(s, c, a):
        if a == 'sampling_frequency':
            return '2500000'
        if a == 'hardwaregain':
            return '-89.750000 dB'
        if a == 'rssi':
            return '45.50 dB'
        if a == 'frequency':
            return str(state['lo'])
        return 'manual'

def fake_capture(iio, n):
    f = state['lo']
    x = (rng.normal(0, 0.003, n) + 1j * rng.normal(0, 0.003, n)).astype(np.complex64)
    t = np.arange(n) / FS
    for sig_f, amp in ((433.92e6, 0.05), (439.0e6, 0.02)):
        d = sig_f - f
        if abs(d) < FS / 2:
            x += amp * np.exp(2j * np.pi * d * t)
    return x

g.IIO = FakeIIO
g.capture = fake_capture
sys.argv = ['x', '--start', '425e6', '--stop', '445e6', '--step', '1e6']
rc = g.main()
print('synthetic rc =', rc)
