#!/usr/bin/env python
# -*- coding: utf-8 -*-
# 2026-11-26 恢复版 boot:u-boot 提示符可能在串口打开前已出现(脚本等不到)。
# 先发 \r 激活新提示符,再复用 step4_console 的 bootm 流程 + PROBE_CMDS。
import sys, time
sys.path.insert(0, r'C:\Users\me\seme5\SDR\zynq\test_ws')
import step4_console as s

c = s.Console()
time.sleep(0.3)
c.send('\r')
b = s.Board(c)
if not b.find_prompt(30):
    c.send('\r'); time.sleep(0.5)
    if not b.find_prompt(30):
        raise SystemExit('FATAL: u-boot prompt not seen even after CR')
print('u-boot prompt ok -> bootm 0x10000000', flush=True)
c.send('setenv bootargs console=ttyPS0,115200 earlycon root=/dev/ram0 rw\r')
time.sleep(0.3)
c.send('bootm 0x10000000\r')
c.expect(r'root@[^\s:]*:[^\s]*#\s', 300, 'linux shell')
time.sleep(0.5)
for raw in s.PROBE_CMDS:
    b.cmd(raw, timeout=120)
print('BOOT_RECOVER_DONE', flush=True)
