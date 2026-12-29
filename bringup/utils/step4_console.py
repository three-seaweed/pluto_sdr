#!/usr/bin/env python
# STEP4 控制台自动化（COM9 115200，pyserial）
#   python step4_console.py boot            : 等 u-boot prompt -> bootm 0x10000000 -> 登录 -> probe
#   python step4_console.py run <cmds文件>  : 板上 Linux 已运行，逐行执行命令
#     指令：!sleep <s> ；!odgz <板上路径> <PC输出> （od -tx2 编码 + 可选 gzip 解压）
# 约束：全程 RX-only。TX 已做三重静默（DDS raw=0 / 增益 -89.75dB / TX_LO powerdown）。
import sys, re, time, gzip

PORT = 'COM9'; BAUD = 115200
LOG = r'C:\Users\me\seme5\SDR\zynq\test_ws\step4_console.log'

class Console:
    def __init__(self):
        import serial
        self.s = serial.Serial(PORT, BAUD, timeout=0.1)
        self.log = open(LOG, 'a', encoding='utf-8', errors='replace')
        self.left = ''          # 上次 expect 匹配后剩余的未消费文本
    def _add(self, d):
        t = d.decode('latin-1')
        self.log.write(t); self.log.flush()
        return t
    def expect(self, pattern, timeout, tag=''):
        rx = re.compile(pattern)
        end = time.time() + timeout
        acc = self.left; self.left = ''
        while True:
            m = rx.search(acc)
            if m:
                self.left = acc[m.end():]
                return m
            if time.time() > end:
                self.left = acc
                raise TimeoutError('EXPECT_TIMEOUT %s (%ss): tail=%r' % (tag or pattern, timeout, acc[-400:]))
            d = self.s.read(4096)
            if d:
                acc += self._add(d)
            else:
                time.sleep(0.02)
    def collect_until(self, end_pat, timeout, tag=''):
        rx = re.compile(end_pat)
        end = time.time() + timeout
        acc = self.left; self.left = ''
        while True:
            m = rx.search(acc)
            if m:
                self.left = acc[m.end():]
                return acc
            if time.time() > end:
                self.left = acc
                raise TimeoutError('COLLECT_TIMEOUT %s: tail=%r' % (tag, acc[-200:]))
            d = self.s.read(4096)
            if d:
                acc += self._add(d)
            else:
                time.sleep(0.02)
    def send(self, text):
        self.s.write(text.encode('latin-1')); self.s.flush()
    def interrupt(self):
        self.s.write(b'\x03\x03'); self.s.flush()

class Board:
    def __init__(self, c): self.c = c; self.n = 0
    def find_prompt(self, timeout):
        end = time.time() + timeout
        sent_nl = 0
        acc = self.c.left; self.c.left = ''
        while time.time() < end:
            if re.search(r'(?:Zynq>|u-boot>)\s', acc):
                self.c.left = acc
                return True
            if 'autoboot' in acc.lower() and sent_nl < 2:
                self.c.send('\r'); sent_nl += 1
            d = self.c.s.read(4096)
            if d: acc += self.c._add(d)
        return False
    def shell_prompt(self, timeout=20):
        end = time.time() + timeout
        while end > time.time():
            self.c.send('\r')
            try:
                self.c.expect(r'root@[^\s:]*:[^\s]*#\s', 2, 'linux shell prompt')
                return True
            except TimeoutError:
                continue
        return False
    def cmd(self, line, timeout=120):
        self.n += 1
        tag = 'RCSTEP4_%d' % self.n
        self.c.send(line + ' ; echo ' + tag + '=$?\r')
        m = self.c.expect(tag + r'=(\d+)', timeout, 'cmd: ' + line[:60])
        rc = m.group(1)
        print('  [cmd rc=%s] %s' % (rc, line), flush=True)
        return int(rc)
    def odgz(self, board_path, pc_out, timeout=600):
        # 板上：od -v -An -tx2 逐段 hex；PC 侧重组（.gz 结尾则解压）
        self.n += 1
        b = 'ODGB%d' % self.n; e = 'ODGE%d' % self.n
        self.c.send('echo ' + b + '; od -v -An -tx2 ' + board_path + ' ; echo ' + e + '\r')
        self.c.expect(b + r'\s*\r?\n', 20, 'od begin')
        txt = self.c.collect_until(e, timeout, 'od end ' + board_path)
        payload = txt.split(e, 1)[0]
        data = bytes.fromhex(''.join(payload.split()))
        # od -tx2 按主机 LE 16-bit 字输出：字内两字节交换还原原始字节序
        b = bytearray(data)
        b[0::2], b[1::2] = b[1::2], b[0::2]
        data = bytes(b)
        if len(data) < 1000:
            raise RuntimeError('odgz: payload too small (%d bytes) for %s' % (len(data), board_path))
        if board_path.endswith('.gz'):
            data = gzip.decompress(data)
        open(pc_out, 'wb').write(data)
        print('  [odgz] %s -> %s (%d bytes)' % (board_path, pc_out, len(data)), flush=True)
        return len(data)

PROBE_CMDS = [
    'uname -a',
    'dmesg | grep -iE "ad9361|cf-ad9361|dmac|sysid|spi0|xilinx-gpio"',
    'iio_info',
    'ls -l /sys/bus/iio/devices/ ; for f in /sys/bus/iio/devices/*/name; do echo "$f: $(cat $f)"; done',
    'ip link show 2>/dev/null | head -20',
    'free -m ; df -h /tmp',
]

def boot():
    c = Console()
    print('console open, waiting for u-boot prompt (up to 8 min)...', flush=True)
    if not Board(c).find_prompt(480):
        raise SystemExit('FATAL: u-boot prompt not seen; tail in log')
    print('u-boot prompt -> setenv bootargs(root=/dev/ram0) + bootm 0x10000000', flush=True)
    c.send('setenv bootargs console=ttyPS0,115200 earlycon root=/dev/ram0 rw\r')
    time.sleep(0.5)
    c.send('bootm 0x10000000\r')
    # INITRAMFS 自动登录（getty 直出 shell prompt）；有 login: 则按流程登录
    try:
        c.expect(r'root@[^\s:]*:[^\s]*#\s', 180, 'shell prompt (autologin)')
    except TimeoutError:
        c.expect(r'login:', 240, 'linux login prompt')
        c.send('root\r')
        c.expect(r'Password:', 15, 'password prompt')
        c.send('root\r')
        c.expect(r'root@[^\s:]*:[^\s]*#\s', 20, 'shell prompt')
    print('logged in. running probe commands...', flush=True)
    b = Board(c)
    time.sleep(1)
    for line in PROBE_CMDS:
        try:
            b.cmd(line, timeout=60)
        except TimeoutError as ex:
            print('  TIMEOUT ->', str(ex)[:200], flush=True); c.interrupt(); time.sleep(0.5)
    print('BOOT_STAGE_DONE', flush=True)

def run(cmds_file):
    c = Console()
    print('console open, assuming Linux running; poking shell...', flush=True)
    b = Board(c)
    if not b.shell_prompt(20):
        raise SystemExit('FATAL: no linux shell prompt (板子是否仍在运行? tail in log)')
    time.sleep(0.5)
    for raw in open(cmds_file, encoding='utf-8'):
        line = raw.strip()
        if not line or line.startswith('#'): continue
        if line.startswith('!sleep'):
            t = float(line.split()[1]); print('  [sleep %s]' % t, flush=True); time.sleep(t); continue
        if line.startswith('!odgz'):
            _, bp, po = line.split()
            b.odgz(bp, po, timeout=600); continue
        try:
            b.cmd(line, timeout=120)
        except TimeoutError as ex:
            print('  TIMEOUT ->', str(ex)[:200], flush=True); c.interrupt(); time.sleep(0.5)
    print('RUN_STAGE_DONE', flush=True)

if __name__ == '__main__':
    if sys.argv[1] == 'boot': boot()
    elif sys.argv[1] == 'run': run(sys.argv[2])
    else: raise SystemExit('usage: boot | run <cmds>')
