# b5q 主线对齐清账表

基线：UniXNU `47657585ad2b357de7d544e7bd94057d0cef6c13`；参考 UniXNU-sheng `9a69dc2de2a8aade744b2187693e9c69c03625a0`。源码已迁移；状态为 HOST_VERIFIED_PENDING_ARM_BUILD。已按用户复核归档上游 validator/golden 差异；runtime230仍为硬门禁。原生 macOS 安装与完整内核链接须在后续授权ARM构建完成，尚不能刷机。表中“已接入”不代表真机验证。输入 SHA256、实际门禁回执见 `mainline-alignment-source-audit.json` 和 `artifacts/b5q-mainline-alignment-local/`。

## 通用基础设施：由 UniXNU 主线提供

| 项目 | 主线实现及边界 | 当前清账结果 | 待完成验证 |
| --- | --- | --- | --- |
| 图形 | Adreno740 `18384cb4`、AdrenoMetal `a4f768f6`、GopFramebuffer `96c18349`；官方 Metal 0001–0014 及 Mesa 顺序清单 | active 源已对齐；取消旧 m2v 大补丁、内存/能力/退休策略叠层；删除14个旧工具补丁及2个亮度hook源文件；仅保留三星面板旋转/色彩胶水及两项有独立价值的 Mesa 导入错误路径/诊断补丁 | 11个图形对象 arm64e/联合符号闭包通过；Mesa38项真实身份/前缀/负例通过；runtime230通过。translator原始2716通过/27失败，6个紧凑池旧夹具已修并通过定向重跑；20个mesh验证及1个golden表已归为UPSTREAM_HOST_VALIDATOR_BASELINE，不拦ARM构建；保留原失败日志且未改生产translatorRust |
| macOS 27 | 原生 CoreBrightness、按进程 VMM、SoftwareAES `e060206f`、AKS `309cf585`、XnuPrelink `34c80648` | 构建取消 CoreBrightness 二进制 hook；去 aks-sls=3；BGRA 必须保留 b5q 的 5de1134 + 5de63cc 两条 text_fixups，原“仅恢复上游单条”的结论已被实机回归纠正，见 [必保留规则](b5q-bgra-fixups.md)；WindowServer移出vmm-hide；ACM/VMM 内核参数已接入；wifip2pd 使用现有进程替代机制 | 旧hook源码已删除；native XNU136/136补丁应用、AKS/SoftwareAES等目标构建接口已对齐；本表原始主机验收阶段之后的构建/刷写见 mainline-native-delivery.json，恢复成对 fixup 后用户已确认亮屏，修复后启动日志待取得 |
| USB 框架 | QcomDwc3 `d4e96f32` 的单 source0；板级仅负责三星角色/PHY/UEFI DMA | maxSources=1；移除 hostIrqBridge 和虚拟 IR1/2 分发；保留双角色生命周期及只读诊断 | 真实restore函数逐寄存器/版本守卫、角色/IRQ并发/生命周期回归通过；USB+存储arm64e闭包通过。Hub cc6是否消失仍须真机实测 |
| 存储/APFS | ShengUfs `02a67a79` 传输；显式移植 UniXNU#242 / sheng#94 / ShengUfs#10 / RamBlock#5 | 原生 APFS 工具及 RamBlock PR 已移植；严格 b5q GPT/日志边界适配已接入；原生模式不发布旧三根视图；完整 XNU 补丁 136/136 应用通过 | 复用ShengUfs通用生产头，32槽WC队列/IRQ297/1MiB直接PRDT已接入并编译通过；共享diagnostic residual决策改读当前槽并有交错回归及独立小补丁记录。RamBlock仍128KiB stage/copy，不能称端到端1MiB零拷贝；原生安装/完整kernel仍待ARM构建 |
| 物理内存 | DarwinBoot `98f528dd` 的 outside payload 回收；内存范围来自三星 FDT/EFI | 新源 pin 已对齐；未擅自释放 Kernel 保留区；未修改三星 no-map | 新DarwinBoot完整本地AARCH64 EDK2编译/链接通过；CI源码链选择新loader，不再复制v30。Samsung USB handoff存在时outside-payload回收仍关闭，Kernel尾部也未释放；缺真实EFI空闲页证据，不承诺7GiB |
| 启动策略 | PE_builtin_boot_args；显式 loader 参数优先；动态 disable-jobs/lite 接口 | 固定内核参数迁入板级 builtin，loader 行从1023B降至324B；保留用户态 GPU 参数与 b5q 时钟模式 | 默认watchdog/Spotlight策略与空GUI binary plist在离线Data卷构造时写入，root:wheel0644；内核跳过native挂载前写盘/路径诊断。动态disable-jobs/lite仍仅作用于已有可写Data的legacy路径，native不能冒称运行时生效 |
| 蓝牙/平台时钟 | QcaBluetooth `a4740937`、ArmDTPlatform `e8bd8d5d` | 新版 LE mask 0x0086fa7f 直接使用上游；删除旧掩码二次覆盖调用；保留板级 RootKeys/Bond 持久化；不采用 sheng SDAM 单元 | 9个蓝牙arm64e对象通过；RootKeys/Bonds重启/原子写/CRC/权限/损坏回退ASan/UBSan通过；BoardClock标准注册编译通过，仍不写SDAM |
| 电池属性 | IOPMPowerSource 的 AppleRawExternalConnected | 已在现有三星电量采样结果发布该属性；未修改充电器寄存器或限充 | B5qDaily目标编译及属性契约通过；物理充电百分比/电流行为仍待真机 |

## 三星 b5q 硬件：仅依三星原厂源码和真机 FDT

| 项目 | 证据与必须保留的差异 | 当前处理 / 不可冒称完成的缺口 |
| --- | --- | --- |
| DWC3 全局寄存器 | review24 stock-source/core.c、core.h、dwc3-qcom.c；FDT dwc3@a600000 | 删除 GUCTL.bit17、GUCTL1.bit21/8、误写 GUCTL3.bit16；GUCTL2 正确偏移 c19c。原厂仅 DWC_usb3>=3.10a 设置 bit14，真机 GSNPSID=33313130 是 DWC_usb31，故不无条件设置；保留 FDT 禁钟门控/USB2 SUSPHY/ENBLSLPM 策略 |
| TI eUSB2 | FDT TI I2C0x3e，原厂 repeater-i2c-eusb2.c；独立 eUSB2 PHY@88e3000 | 70=7d/71=3e/73=76/79=70 与原厂一致；REV_ID03 为 B1。原厂phy-msm-snps-eusb2.c@36ffdaa5对照发现CPBIAS应为0x02、POR后需10us，均已修正；TI reset后5ms满足原厂3ms。REV03的B1自动恢复仅属suspend路径，未盲加；不引入PM8550B SPMI/PS5169；眼图和Split仍待硬件 |
| MAX77705/S2ASL01 | 三星 max77705_*、s2asl01 与 FDT | 保留 I2C PMIC、PDIC/OTG及 mode-F WCIN 路径；80%限充/双电芯策略未实现，不照抄 GLINK |
| EL2 SMMU/保留内存 | 真机 b5q-runtime.fdt no-map、UEFI handoff | 保留 UFS/USB/PCIe/Media/DP 的固件映射；不读写 EL1 apps_smmu，不采用 sheng DRAM 或 ContextBank 值；Kernel尾部回收未获空闲页证据 |
| DP AltMode/TLMM | 三星 dp_power/catalog/ctrl、pinctrl-msm | 保留 GPIO180/183 EGPIO_ENABLE 与 AUX极性、三星 PHY表；四lane DP/USB2 共存切换仍需原厂时序核对，不修改运行中 xHCI 时钟猜测 |
| WCN6856 | FDT bt_qca6490、pcie及五路电源 | 保留 ath11k、GPIO80/81/82/204、电源及64MiB PCIe映射；不选择主线 ath12k/WCN7850；ldob15 PPID仍标待实测 |
| S6E3FAC/Hall | 三星面板、DSI驱动与 GPIO107/71 | 保留DCS0x51和横屏变换；不引入 KTZ8866。test-key/update序列、折叠外屏/VRR/ALPM待真机证据 |
| Touch/Audio/RTC | Synaptics SPI、TFA9878 0x34/35、PMK8550 FDT | Touch硬件行为不改；音频HAL改为原生Data路径安装，硬件通音仍未验证；RTC继续现有RAM偏移，不写 sheng SDAM0xbc |

原生布局：Entry36 `3406336..59654134`，尾部 `59654135..62275574` 精确保留10GiB。按用户指定四PR，磁盘使用其SHNGROOTv3/SHNGDATA格式和4MiB guard；逻辑APFS `230379749376` 字节。该上游路线为显式CSR允许的未封印开发System，不得标记成VerifiedRoot内容认证。手机GPT未在本轮修改，当前代码不得配旧布局部署。

本地原生构建链已补：新standalone loader、已签名absentd只读提取、新System/Data构造、按分配extent回传及校验重建。Linux已验证工具补丁全序列、9项container工具回归和sparse全字节回读/负例；尚未在macOS上执行新完整System镜像，不能据此生成或刷写ESP。旧版本历史review断言保留，当前pre-ci按选定主线进入独立49项硬件/源码组；准确匹配的上游validator差异不拦ARM构建，runtime230及本轮8项真实缺陷测试为硬门禁；实体镜像未返回验收前release_eligible=false。

本轮逐项收口：workflow改为kernel+runtime；loader prepare包含package/edk2；GPU缓存gpu-v2；native Data离线策略；独立PMroot关机回调+write-through同步；UFS IE只开UTRCE及16/8/1槽降级；恢复BGRA且不隐藏WindowServer；旋转CPU/GPU用真实完成时间。Apple2/3在现有SDR运行时继续不承诺XR10（Photos fmt554证据仍适用），保留Mac family开关。全部仅本地主机验证。macOS26 BaseTools实际编译仍须ARM runner确认，Linux不冒充该验证。
