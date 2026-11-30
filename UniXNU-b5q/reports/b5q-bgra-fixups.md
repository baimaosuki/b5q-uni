# b5q 必须保留成对 BGRA text_fixups

**适用于 macOS 27.3 `26C5035r`：对齐 UniXNU/sheng 或更新 m2v 时，禁止删除第二条 `5de63cc`，不能只保留 `5de1134`。这是 b5q 的显示格式适配。更换系统版本必须重新核验原始指令，不能沿用偏移。**

```toml
text_fixups = [
  "dyld_shared_cache_arm64e.03,5de1134,08060037,1f2003d5",
  "dyld_shared_cache_arm64e.03,5de63cc,1811981a,f803082a",
]
```

`5de1134` 绕开虚拟化格式选择分支，但在 b5q 上仍可能选出 `b3a8`；`5de63cc` 才把最终页面缓冲格式固定为 BGRA。缺少后者时，IOSurface 可以成功导入内核，但不受支持的 XR10/Metal fmt550 纹理返回 nil，WindowServer 在 `CompositeDestinationMetal.mm:181` 断言退出。不要把“导入成功但首帧前退出”直接归因于 GPU 内核或 m2v 更新。

实际证据：

- `logs/b5q-xnu2log-review24-dp-reboot/XNU2LOG.txt`：L1103 应用 `5de1134`，L1373 应用 `5de63cc`，L1374 随即出现 `b5q-fb: swap accepted #1 fmt=42475241`；该日志没有 `B5Q-WS-SIGNAL: capture=`。
- `logs/b5q-xnu2log-review25-2/XNU2LOG.txt`：L1467 仅应用 `5de1134`，缺少 `5de63cc`；`m2v-mac-family=0` 已传入，仍出现六次 WindowServer 致命信号，未恢复首帧。
- 恢复两条 fixup、移除试测参数后，仅重打包并刷入 ESP，全盘回读 SHA256 为 `f6496ccd5ca673fd5188fc0122fd4f4ed1bdb08e415eb35e13b2dc0b6ca96c0a`。用户随后确认“已显示桌面或登录界面”。此次修复后的启动日志尚未取得，不能宣称已核验其中两条应用记录或无后续崩溃。

再次出现同类黑屏时，先核验实际 ESP 内 ADT 的 `/chosen/text-fixups` 是否同时含两条规则，再看日志中的两条应用记录和 BGRA 首帧。修复此配置仅需 payload/ESP 重打包；复用内核、m2v 和原生 System/Data，不需重刷系统盘。

现有 `scripts/b5q-install/test-mainline-closeout.py` 已断言完整两条规则，不能为了适配新主线而把断言降回单条。打包与刷写证据见 `reports/bgra-pair-hotfix.json`、`artifacts/b5q-bgra-pair-hotfix/`。问题旁注见 `logs/b5q-xnu2log-review25-2/BGRA-FIXUP-REQUIRED.log`；原始 XNU 日志保持原样。
