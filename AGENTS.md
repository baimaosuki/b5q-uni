# b5q macOS 27.3 工程规范（现行唯一基线）

目标设备：Samsung Galaxy Z Flip5 (`b5q` / SM8550-AC)
目标系统：`macos-27.3-26C5035r`（原生 APFS System/Data 容器，保留全部正常系统服务）

## 1. 硬件与存储安全红线（不可违背）

1. **受保护分区绝对禁用**：严禁读取、写入、格式化、擦除、挂载或重分区三星 `efs`、`sec_efs`、`param`、`xbl`、`abl` 及其槽位/别名变体。
2. **保护现有系统盘与分区表**：未经用户明确授权，严禁重刷或改动 Entry 36 原生 APFS 容器与 GPT；日常内核/启动更新仅打包 4Kn ESP（`800 MiB, -S4096 -s1`）并写入 `/dev/block/sda29` 后做回读校验。
3. **禁止盲猜硬件寄存器**：没有 b5q FDT、三星驱动源码、芯片手册或实机回读佐证时，严禁猜写硬件控制位（如充电限流、SMMU、PHY/Split 位、SDAM 等）；信息不足时只加有界只读探针，严禁刷屏耗 CPU。
4. **不删正常系统服务**：不得通过大批量禁用 macOS 正常后台服务来压温度或掩盖故障；只允许对确无硬件后端的 daemon 使用白名单 `b5q-absentd`。
5. **诚实汇报与凭据安全**：编译/单测通过不等于实机硬件验收；凭据与设备敏感身份字段（完整 `bootargs`、序列号等）严禁写入文件、日志或 Git。

## 2. 上游对齐边界（防盲目对齐引发回退）

1. **b5q 生存红线不可破坏**：
   - `UniXNU-b5q/board.toml` 必须同时保留双 BGRA `text_fixups`（`5de1134` 与 `5de63cc`）；
   - `B5qBootPolicy.c` 必须保留 `gpu-owned-coherent=1`、`timebase-user=0`（直至重校验补丁对称支持）、`deny-exec` 仅包含 `b5q-absentd` 实际接管的服务（禁止加入 `wifip2pd`）；
   - 严禁照搬 `UniXNU-sheng` 的 DRAM 保留区、GPIO、触控、小米固件或 `ShengPreflight`；不修改 `ArmCpu.cpp` 或用软件缓存替代硬件一致性。
2. **仅对齐有实证收益的改动**：上游标明 `Not yet run on hardware` 或针对异构硬件的开关，未在 b5q 验证前不得默认打开。

## 3. 测试与门禁规范（禁止内耗式自证）

1. **按模块测行为，禁止按轮次堆叠脚本与审计 JSON**：
   - 禁止新建 `test-review*.py`、`audit-review*.py`、`*-source-audit.json`、`*-delivery.json`、`pre-ci-*.py`。
   - 新增单测直接追加到对应模块的现有测试文件（如 `tests/b5q-ufs/test-dp-dpu-resources.py`、`test-media-dma.cpp`、`test-video-pool.py`）。
2. **禁止在测试或回执中锁死源码 SHA256 或易变计数**：
   - Git commit 哈希本身就是完整源码指纹；禁止在脚本里硬编码源码文件 SHA256、`len(checks)`、`len(patches)`、上一提交字节对比或大段源码字面量匹配。
   - 哈希校验仅用于**外部不可变输入与最终交付二进制**（固件、IPSW 输入、最终 `esp.img` / `boot.img` / 插件的签名与回读校验）。
3. **固件复用校验只核对固件真实输入**：
   - `[reuse-firmware]` 仅核对 `patches/uefi-b5q/**`、`board.toml` 的 `[firmware]` 段、`check-b5q-uefi.py` 及现成 FD 哈希；无关的 OS 驱动 pin（如 `QcomDwc3`）或 workflow 触发条件变更不得阻断固件复用。
4. **精简本地必跑门禁**：
   - 每次推送前只跑 4 项：① 本轮改动模块的 `arm64e` 编译检查；② 本轮改动相关的模块单测；③ b5q 红线检查（双 BGRA `text_fixups`、命令行长度 < 1023B、XNU 补丁应用通过）；④ `git diff --check`。非必要不运行 QEMU。

## 4. 单分支、单一发布入口与极简记录

1. **`main` 单分支开发**：全部授权源码直接在 `main` 提交并 `push origin main`，禁止创建或推送其他开发/CI 分支。
2. **单一发布入口与增量构建**：
   - 统一复用 `scripts/b5q-release.py`（`start` / `resume`）与现有打包脚本；禁止再按轮次新建 `native-release.py`、`package-native-incremental.py` 等平行包装脚本。
   - 使用普通 GitHub Actions artifact 回传（禁止加密 Checks）；未改 UEFI 时带 `[reuse-firmware]`，未改 Mesa/Rust 时复用缓存；只交付本次所需 `.img`（不生成 Odin TAR/ZIP/tar.zst），临时文件用完即清。
3. **极简记录与禁止擅改规范**：
   - `UniXNU-b5q/porting.toml` 每次仅在改动到的 area 下追加 1–3 行精炼事实（现象、根因、改动文件、实机结论），禁止粘贴大段 JSON 或整表哈希。
   - 每次交付直接在回复中给出：commit 哈希、变动文件、最终 `.img`/插件路径与 SHA256，以及本轮实机验收项。
   - **未经用户明确要求，禁止修改 `AGENTS.md` 或向其中追加按日期、单次故障、特定应用/临时路径堆叠的条款。**

## 5. 问题排查、日志采集与交付纪律

1. **能修的直接修，缺信息的补精准探针**：每轮同步修复全部已有实锤的问题，证据不足项补齐有界诊断日志，一次合并构建交付，不人为拆轮空跑。
2. **插件与 ESP 原子配对**：若更新 Data 卷可执行插件（如 `NativeAdrenoMetal.bundle`），必须先备份原文件，并在含对应 TrustCache CDHash 的新 ESP 刷入且回读校验通过后再重启。
3. **实机 SSH 采集**：直接复用已验证的 SSH 目标与认证方式（不反复试过期别名/无效公钥，不输出凭据）；崩溃报告（`.ips`）与报错应用日志独立留档，结合 PID/`uptime` 区分本次与历史，避免被高频日志挤掉或 `tail` 截断；用户要求关机时在 ~20 秒内落盘关键现场并立即停采回复。
