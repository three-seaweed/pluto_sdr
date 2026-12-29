# 串口执行命令并回收输出体(step4_console 的 cmd 只回 rc)
# 用法: python serial_sh.py "cmd1" "cmd2" ...
import sys, time
sys.path.insert(0, r'C:\Users\me\seme5\SDR\zynq\test_ws')
import step4_console as s

c = s.Console()
time.sleep(0.3)
b = s.Board(c)
if not b.shell_prompt(30):
    raise SystemExit('FATAL: no linux shell prompt')
for cmdline in sys.argv[1:]:
    print('>>> ' + cmdline, flush=True)
    beg, end = 'OUTB', 'OUTE'
    c.send('echo ' + beg + '; ' + cmdline + ' ; echo ' + end + '\r')
    c.expect(beg + r'\s*\r?\n', 30, 'beg: ' + cmdline[:40])
    txt = c.collect_until(end, 60, 'end: ' + cmdline[:40])
    print(txt.split(end, 1)[0], flush=True)
print('SERIAL_SH_DONE', flush=True)
