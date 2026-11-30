# Review25-3-4 视频池账本与边界

原始实机日志首次4K会话，在OUTPUT申请前used=95916032B；减去4MiB常驻基础，内部缓冲为91721728B（约87.47MiB，91.72十进制MB）。不能混用MB与MiB。

使用实际固定IrisBuffers.c与iris_vpu_buffer.c编译运行计算器，HEVC源按生产代码对齐至3840×2176，四条VPP、10-bit、stage2。以下是模型，不把未知固件最小输出数当作已实测。

| 固件最小数假设 | 基础+输入内部+4 OUTPUT+6 CAPTURE | 再计入DPB的单会话静态总量 |
|---|---:|---:|
| 4 | 261.91016 MiB | 326.06641 MiB |
| 8 | 293.78516 MiB | 422.09766 MiB |
| 12 | 325.66016 MiB | 518.12891 MiB |

最低档模型：4MiB基础 + 91721728B输入内部 + 4×7077888B OUTPUT + 6×25067520B CAPTURE = 274632704B（261.91016MiB）；输出端stream-on还会创建4×16818176B DPB，总计341905408B（326.06641MiB）。短时新旧内部缓冲重建、多个会话、碎片和UEFI表页还会增加需求。scratch1/partial虽能计算出尺寸，但此解码生命周期并不创建，已排除。

CAPTURE原始注释记录4条不能解码aerials，5条仅特定temporal layers，6条为当前基线；没有据此降低队列或假称4K可用。即便仅1 OUTPUT+1 CAPTURE，最低档内部+DPB仍超过128MiB。

256MiB仍小于不含DPB的261.91MiB，因此本轮不将池盲扩至256MiB，也不改UEFI。384MiB只足以覆盖fw_min=4的该静态模型，fw_min=8已需422.10MiB。新增requirement探针在CAPTURE分配前打印真实fw_min/output_min/bitdepth/stage及各内部缓冲size/count，先锁定真实单会话需求。

b5q原始DRAM及固定no-map/Kernel/Display边界中，BAB00000..D4D00000是418MiB静态候选跨度；它不是当前EFI可分配空闲描述符。384MiB还需2MiB对齐余量和128KiB表页，不能凭静态跨度声称分配可成功。扩128→256MiB减少普通RAM128MiB；扩128→384MiB减少普通RAM256MiB，且增加启动清零/缓存维护量。现有HAL动态AllocateMaxAddress、保留类型、2MiB对齐、no-map守卫及32页页表不可绕开；不得借用Kernel、主屏保留区或三星保护区。

未来扩容要同步修改并测试：MediaDma.c、UEFI/OS/DarwinBoot媒体handoff尺寸检查、B5qMediaPool.h上限、B5qVideoMemory.cpp范围检查和相关实际表页/生产者/retention单测；不得只改一个常量。为此需要独立固件构建与新的EFI空闲图证据。IOVA当前40000000起，384MiB会到58000000；使用原有VIDEO域与SID，不触碰EL1 SMMU。

HEVC Tile Session另有未知协议故障。新探针只记录前16条未知FourCC、flags、长度和参数键/type/size，不记录UUID或参数值；不猜测消息名、不假报能力。它与4K容量问题分别记账。
