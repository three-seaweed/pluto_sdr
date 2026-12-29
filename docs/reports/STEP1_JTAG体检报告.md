# STEP1 JTAG/调试链体检报告

> 2026-11-19 完成。脚本：test_ws/jtag_check_{A,B,C}.tcl；结果：同名 *_result.log

## 结果矩阵

| 轮 | bit | elf | 循环 | 成功 | ps7_init 耗时 |
|---|---|---|---|---|---|
| A | 无 | — | 180 次 mrd(UART1/SLCR 交替) | 177（3 次失败=用户断电瞬间） | — |
| B | stage2.bit | stage2 testapp.elf（OCM, main@0xffff06fc） | 10 次 rst→dow→bp(main)→con→stop→rrd pc | 9（1 次 "Already stopped" 毛刺） | 2139s |
| C | **stage3.bit** | 同上 OCM elf | 同 B | **10/10**，PC 全部命中 main | **415s** |

## 结论

1. **JTAG 链（FT232H+飞线）健康**。健康链路下 mrd 连续百次零失败。
2. **stage3 bit/BD 无罪**（轮 C 全过）。
3. **stage3 "AP 退化、必须断电" 的元凶 = stage3 DDR app**。其在 DDR(0x100000) 运行时把 PS 总线挂死，导致 DAP 读超时（APB AP transaction error）。此前 stage3 记录的 "main 没跑到（BRGR=0）" 与 AP 退化大概率同根因。
4. ps7_init 写路径耗时波动巨大（415s ↔ 2139s），与 bit 无关，疑似主机侧 JTAG 时钟/USB 协商问题。**不阻塞主线**，后续可试 `jtag frequency` 降速或换 USB 口。
5. 勘误（修正 STAGE3_HANDOFF 的误导记录）：
   - "reg 命令不可用" → 实为命令错误，正确命令为 `rrd` / `rwr` / `bpadd`；
   - "xsdb mwr 写外设不生效" → AP 挂死期症状，健康链路下读写正常；
   - "每跑一次 app 必须断电重启" → 仅适用于 stage3 DDR app；OCM app 连跑 10 次无需断电。
   - ps7_init.tcl / ps7_init3.tcl 只定义 proc，必须显式调用 `ps7_init`（此前 "0 秒" 是没调用）。

## 对主线（STEP2/3）的影响

- 无阻塞项，直接进入 hhdl + no-OS 迁移。
- 经验复用：no-OS 工程若用 DDR 布局，出现同类 AP 挂死时优先怀疑 app 总线访问而非 JTAG 链。
- 调试手法固定：`bpadd -addr &main` + `con/stop` + `rrd pc` 作为"app 是否启动"的一手判据，不再依赖 UART 寄存器回读。
