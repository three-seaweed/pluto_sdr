# 基础流程

## 启动方式
| Boot | sw1 | sw2 |
| --- | --- | --- |
| JTAG | ON | ON |
| QPSI | ON | OFF |
| SD_CARD | OFF | OFF |

## 使用 vitis 进行程序固化
需要生成 BOOT.BIN
1. 右击 soc_base 可以编译(Build Project) fsbl
2. 右击 SDK APP 编译(Build Project) 或者 选择 Create Boot Image
3. 默认在 boot image partitions 中有 fsbl.elf、system_wrapper.bit、helloworld(APP工程名字).elf，如果没有依次单击 Add 按钮添加 ，之后单击 Create Image


### ZYNQ 的 OSPI Flash 上板
1. 板卡是JTAG模式。Program Device: 不固化；Program Flash: (参数: Image File: BOOT.bin; flash type: qpsi-x4-single; Init File: elf)下载bit流文件或者BOOT.BIN(BOOT.bin)
2. 断电后改成QPSI模式，QPSI启动； 或者 SD 卡使用SD模式启动，不需要烧录，电脑上实现复制

### 压缩 bit 文件
ARM核启动，先运行 BootROM，再运行 FSBL。 FSBL（或后续应用程序）从 Flash 里读出比特流文件，然后通过 PCAP 接口写入 PL（FPGA）
```
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS true [current_design]
```

纯FPGA启动，配置 FLASH 为 4 线加载，配置 FLASH 的加载时钟。
```
set_property CFGBVS VCCO [current_design]
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property BITSTREAM.GENERAL.COMPRESS true [current_design]
set_property BITSTREAM.CONFIG.CONFIGRATE 50 [current_design]
set_property BITSTREAM.CONFIG.SPI_BUSWIDTH 4 [current_design]
set_property BITSTREAM.CONFIG.SPI_FALL_EDGE Yes [current_design]
```

