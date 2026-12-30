# 战神 III · Mac 原生 Metal 4 性能交接

2026-12-23 · CUSA01740 · 当前代码基线 `a82d27e` · 本次实测截至 `battle112`

**接手任务**　在这台 M2 Mac mini 上，把完整本体首战的真实渲染稳定到 60 FPS。先解决整段 GPU 工作和同步问题，再考虑小优化。暂缓 iOS、IPA 与分发。已跑进开场首战，未验证全游戏，尚未稳 60。

**先看慢段**　单采样两次实测合计 57.65 FPS，结束于输出 4020 的同一段只有 51.05 和 53.50 FPS。该段 GPU 反馈约 17.4–17.8 ms，已超每帧 16.67 ms 的预算。先用下文命令核查重绘制和遮挡查询，别把余下时间都花在编码线程上。

## 1. 在这台 Mac 上接手

仓库 `https://github.com/devinhurry/gow3-macos-arm64`，分支 `ios/metal4-opening`。从当前分支继续，先查本地改动和远端进度。基线号供对照，保留后续提交。以下命令在同一个 zsh 会话中分段运行。

```zsh
cd "$(git rev-parse --show-toplevel)"
export PATH="/opt/homebrew/bin:$PATH"
export BASE="${GOW3_BATTLE_ROOT:?Set GOW3_BATTLE_ROOT to your local benchmark directory}"
export FULL="$BASE/mac-full"
export RES="$FULL/GOW3-Metal4.app/Contents/Resources"
export PLAY="$FULL/GOW3-Metal4-Submit.app/Contents/MacOS/play-test"
git status -sb
git log -3 --oneline
shasum -a 256 "$PLAY"
stat -f '%z %N' "$RES/rom.img"
```

- `Submit` 签名版的程序 SHA-256 为 `20114dddf0e73f10be96b74636ed2442b745296616c25b71e31cb0fcd45ad2a3`。手动玩用 `$FULL/GOW3-Metal4-Submit-SingleSample.command`，或双击 `GOW3-Metal4-Submit.app` 测默认 2×。按键见 `$FULL/README.md`。
- 保留同目录的 `GOW3-Metal4.app`，其中有 49,497,814,400 字节的完整 ROM、着色器、配对清单和游戏资源。薄包依赖它。旧版 `Parallel`、`Optimized` 可直接对照。手动存档在 `~/Library/Application Support/GOW3-Metal4/User`，脚本有独立存档。
- 原始本体在 `$GOW3_DUMP`。NAS 的 `Handoff/交接说明.md` 和 `rom-part.img` 用于早期开场测试。当前性能对照统一用上面的完整镜像。换机只克隆仓库无法复现本机的游戏资源和构建缓存。

## 2. 先读证据，再改代码

M2、macOS 27.2、1280×720，完整镜像带片头，使用窗口模式，无插帧。以下 FPS 来自连续相邻画面的像素比较。最慢值为连续 60 张输出的窗口均值。

| 对照 | 单采样合计 | 单采样最慢 | 2× 抗锯齿 |
|---|---:|---:|---:|
| 94、95、96　Optimized，深度清除合并 | 58.40 | 53.37 | 51.56 |
| 104、105、106　Parallel，独立编码 | 57.94 | 51.89 | 51.26 |
| 109、111、112　Submit，编码线程提交 | 57.65 | 51.05 | 51.81 |

每组以两轮单采样的总变化画面数除以总用时，2× 各一轮。单采样均指定 `--cut-busy 2`。2× 的第 95 轮也指定了这个值，105、111 轮使用程序默认配置。第 109–112 轮都跳过一条前奏输入，`reference_inputs_exact=false`。绘制量有波动，不能把小幅差异当作优化收益。没有做跨版本逐像素一致性证明。

| 结束于 4020 的窗口 | 每帧总时间 | GPU 反馈 | 等遮挡结果 | 等编码 |
|---|---:|---:|---:|---:|
| 109 | 19.59 ms | 17.84 ms | 5.99 ms | 0.387 ms |
| 112 | 18.69 ms | 17.36 ms | 5.92 ms | 0.365 ms |

GPU 执行与 CPU 等待重叠，表内时间不能相加。第 110 轮同程序单采样开 `--sub-merge 1`，57.81 FPS。每帧约 12.19 段合成 8.72 次实际提交，默认两轮只需 7.00 和 6.66 次。保留异步提交，繁忙时额外切段合批默认关。不要把少于 12.19 次解释成比默认更快。

原始证据按轮存放，例如 `$BASE/battle112/summary.json` 和 `$BASE/battle112/play.log`。全量台账 `$BASE/mac-battle-ledger.md`，离线报告 `$FULL/mac-fps.html`。仓库内 `docs/ios-metal4-migration.md` 记录历轮实验和已知限制，`docs/mac-nxnative-coverage.md` 记录迁移覆盖和缺口。

## 3. 下一轮先做什么

1. **对齐慢段。** 先读 109、112 的运行日志，再看 97、98 的历史编码器抽样。历史样本里，720p、单颜色附件且带深度、超过 120 次绘制的那组在重负载时较贵。用当前 Submit 程序另跑抽样，按附件、绘制量、管线、pass 中断原因和实际提交编号定位。没有时间戳覆盖的间隔可能有其他队列在工作。
2. **找出谁在等谁。** 沿 ZPASS 产生、写回、SET_PREDICATION 读取追踪同一个物理地址和提交序号。分别统计确实等待生产者、因当前段未提交而提前结束、别名或映射不明触发保守等待的次数。约 6 ms 是观测到的等待，能收回多少尚未知。禁止强行判可见、跳过查询或读上一帧的结果。
3. **按证据选大改。** GPU 绘制占主导就先查同附件 pass 合并、重复 load/store 与深度写回。若读取被无关工作挡住，先让真实生产者尽早提交并按序完成。保留物理别名、DMA、查询和读回约束。每次只改一个主要因素，同程序开关对照。并行分工可让子代理分别做上游对照和专项测试，主代理统一集成，性能跑分串行。

```zsh
for n in 109 112; do
  grep -E '(Mac pixel check|Metal 4 (replay|record|result waits|scanout)) at 4020' "$BASE/battle$n/play.log"
done
python3.12 -B tools/mac_gpu_budget.py "$BASE/battle98/play.log" --jobs 3840 4440 --focus 3970 4020
```

## 4. 源码路线与硬约束

只走 **GNM/PM4 → 原生 Metal 4**。Mac 核心位于 `packaging/ios/`，注意 `TARGET_OS_OSX` 分支。应用壳在 `packaging/macos/native/metal4_app.py`。不要误走其他桌面渲染路径，禁止 Vulkan、MoltenVK 和 Metal 3 回退。遇到不支持的命令或绑定要报告，保留真实绘制、纹理、读回与严格浮点语义。

| 职责 | 从这些文件读起 |
|---|---|
| PM4 和条件绘制 | `Gnm.cpp`、`CommandStream.cpp`、`Submit.c`。`process`、`execute`、`draw` 解析和生成绘制，`zpass` 和 `predicate` 处理计数及剔除 |
| 几何、附件和屏障 | `Geometry.inc` 的 `geometry`、`finishGeometry`、`PassLookahead.h`、`PassPlanner.h`、`DrawState.h`、`QueueOrder.h`。保留 `Device` 与 `ResourceAlias` 可见性 |
| 查询与写回 | `Visibility.h`、`VisibilityPool.h`、`Screen.m` 的 `queryGuest` 与 `MetalReplay.m` 的 `visibility:`、`sealVisibility:`、`predicateFence:`、`waitPredicate:needsSeal:error:`、`waitResult:reason:error:`。8 对计数器共 128 字节，需全部有效 |
| 异步提交与回收 | `MetalRecord.h`、`MetalBatches.h`、`SegmentPolicy.h`、`MetalReplay.m`、`Timeline.m`。RO_NOTE 表示已入队，GPU 完成后才能回收。反馈和提前完成路径必须按序且只执行一次 |
| 材质、管线和呈现 | `Material.inc`、`MaterialCache.h`、`MetalPipelines.m`、`Screen.m`。分开统计渲染、像素变化、显示回调和生成帧 |

优先原样迁移成熟实现，用薄适配层处理 NVN 与 GNM 的语义差异。每处记录参考提交、文件、函数、改动理由、验证与许可证。以 `packaging/ios/third_party/nxnative/README.md` 的行段表为准。

- 公开 nxnative 在 `$BASE/native-ref/nxnative-public`，从 Git 对象读。用 `git -C "$BASE/native-ref/nxnative-public" show 0c679a9:dm/gfx/nvn/nvn_rec.h` 看提交线程，同目录 `nvn_mtl.m` 看 pass、缓冲、屏障和同步。相邻的 `../nxnative` 是另一版本，部分内存池代码来自它。
- PS4 语义先看 `../ps4-native-mac/docs/gnm-ordering.md` 以及对应 PM4、DMA、别名测试。另有 `../bloodborne-runtime`、`../bloodborne_mac_port`、`../OlympusPort`、`../god-of-war-3-ios`。各版本及分工见迁移台账开头。
- 着色器已离线提取和预编译。408 个直属 WAD 扫描得到 97,544 个程序 ID。基础库在 `shaders.img`，Mac 补充库嵌入 `play-test` 的 `__TEXT,__g3metal`。复核时布局并集 1,390，覆盖 904 个程序 ID。索引不保证所有布局和 PSO 齐全。遇到缺失保留寄存器现场，离线补齐。见 `$FULL/shader_index_summary.txt`、`$FULL/layout_coverage.json`。

## 5. 复测首战

先完成第 1 节。以下定义一个函数，使用尚未占用的连续编号。先复测基线，修改后把 `PLAY` 指向新程序。一次只跑一个，期间别编译或运行其他 GPU 测试。

```zsh
gow3_mac_battle() {
  local run="$BASE/battle$1" note="$2"
  shift 2
  if [[ -e "$run" ]]; then echo "已存在，换一个未用编号 $run"; return 1; fi
  python3.12 -B tests/mac_battle.py run \
    --binary "$PLAY" --rom "$RES/rom.img" --shaders "$RES/shaders.img" \
    --pair "$RES/Game/Pair.plist" --bundle "$RES/Game" --run-dir "$run" \
    --frame-tolerance 4 --credits-movie --window --capture-end --capture-missing \
    --timeout 400 --note "$note" "$@"
}
# 每次选一行执行，后续按未用编号递增
# gow3_mac_battle 113 "Submit 单采样基线" --single-sample --cut-busy 2
# gow3_mac_battle 114 "Submit 单采样诊断" --single-sample --cut-busy 2 --gpu-every 20
# gow3_mac_battle 115 "Submit 默认 2×"
```

- 用 `summary.json` 核实 `run_ok`、`measurement_complete`、`binary_sha256`、`rom_bytes`、`anchor`、`inputs_skipped`、`reference_inputs_exact`。本轮锚点 3101，完整统计窗口结束点为 3840、3900、…、4440，共 11 组。应有 660/660 次相邻输出变化，生成帧为零。检查截图、异常和缺失记录。
- 主指标 `pixel_check.different_outputs_per_second`，显示另看 `display.presented_per_second`。保留慢窗口、绘制量和等待原因。诊断抽样单列，验收用关闭抽样的重复测量。稳定 60 仍需长时间、重场景和更多关卡验证。
- `tests/mac_battle.py` 自动刷新本机台账。执行 `python3.12 -B "$FULL/make_report.py"` 更新 HTML。新组的专题对照需在该脚本里补组号。每次记录修改、版本、配置和实测，包括无收益或回退的结果。

## 6. 修改后的构建与测试

以下是本机现有缓存上的增量构建。先完成第 1 节。命令会更新工作缓存里的 `play-test`，已签名的 Submit 基线保持原样。只用 `macosx`。

```zsh
export WORK="$BASE/ready/_ios-arm64-build" IN="${GOW3_HANDOFF:?Set GOW3_HANDOFF to your input directory}"
export TN="$BASE/touchnx" DEP="$BASE/repro"
export CAPTURE_CACHE="$BASE/host/User/cache/CUSA01740:$BASE/final-session/User/cache/CUSA01740"
export CACHE="$CAPTURE_CACHE:$BASE/gcn-outputs"
export GOW3_IOS_SHADER_CACHE="$CACHE"
PYTHONPATH=packaging/ios python3.12 -B "$BASE/link.py" macosx && export PLAY="$WORK/macosx/play-test"
```

本地 `link.py` 调用 `packaging/ios/play.py` 的 `play.link`。若缺少辅助脚本，见迁移台账「Mac 本地测试包与复测」中的 Python 代码，选择完整本体资源。构建失败先检查依赖、着色器和 `metal_guard.py` 的报告，保留原有审计。

```zsh
(
  cd tests || exit 1
  MTL_DEBUG_LAYER=1 python3.12 -B -m unittest -v test_mac_record test_mac_visibility \
    test_ios_timeline.IosTimeline.test_real_metal4_queue \
    test_ios_timeline.IosTimeline.test_real_metal4_double_gate \
    test_mac_gpu_budget test_mac_battle test_mac_battle_ledger
)
```

上面是专项子集。基线完整回归通过项目 104 项和上游 6 项。双队列测试四种开关组合的合成输出逐字节一致。与游戏画面对照分别验收。

如需签名复测，给新薄包取唯一名称，放在完整包旁。只在构建成功后运行。

```zsh
CANDIDATE="$FULL/GOW3-Metal4-$(date +%Y%m%d-%H%M%S).app"
python3.12 -B packaging/macos/native/metal4_app.py --thin-sibling \
  --play-test "$WORK/macosx/play-test" --output "$CANDIDATE" &&
  codesign --verify --strict --deep "$CANDIDATE" &&
  export PLAY="$CANDIDATE/Contents/MacOS/play-test"
```

交付时遵守仓库 `AGENTS.md`。仅提交本次源码、测试和说明，完成后 commit、push 并核实远端。游戏数据、生成的 C 和库、着色器、缓存、存档、日志、截图和应用留在本机。保留他人未提交的工作。
