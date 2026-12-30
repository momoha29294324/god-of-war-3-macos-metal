# Mac GNM → Metal 4 的 nxnative 优化覆盖清单

双端共享核心的 [提交与双 SDK / Mini 证据](metal4-shared-core-ledger.md)独立验收；iPhone 真机、异步槽归属及物理 60 Hz 不由构建或 Mac 回归代替。

## 对首战最有影响的已知问题

第 109、112 轮单采样为 57.42 和 57.88 FPS。按 1,320 张画面的总时间合并为 57.65 FPS，最慢的连续 60 张为 51.05 FPS。第 111 轮 2× 抗锯齿平均 51.81 FPS，最慢区间为 47.06 FPS。第 110 轮额外启用繁忙切段合批，实测 8.72 次提交/输出。保留独立线程提交，额外拆段默认关闭。上一版单采样 57.94 FPS，当前没有稳定提速证据。

独立编码线程已经接入，按首次同程序开关对照，PM4 工作线程每次提交的 CPU 用时由 11.105 降至 10.298 ms。开启后每张输出另有 0.878 ms 编码线程 CPU 时间和 0.513 ms 等待编码时间。两轮帧率为 57.766 和 57.701 FPS，尚未看到稳定提速。完整数据见[逐轮记录](ios-metal4-migration.md)。

第 97 轮的 6 个重负载样本中，主回放队列从头到尾的时间戳跨度均值为 18.51 ms。其中相邻提交之间未被时间戳覆盖的间隔为 1.94 ms。以 720p、单色附件、带深度、超过 120 次绘制为一组，这组的编码器时间均值为 3.52 ms，其他 55 个样本为 2.90 ms。可用 [mac_gpu_budget.py](../tools/mac_gpu_budget.py) 对同一日志重算。时序和绘制成本都需要跟踪，未覆盖的间隔不能直接当成 GPU 空闲。

## 待验证的优化与限制

1. **先保留保守屏障，测量实际依赖。** [上游 `barrier_game`、`ad_pass`、`ad_note`](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m#L3535-L3605) 按 NVN 屏障和可识别的资源别名决定是否放宽 draw pass，未知写入、计算和拷贝保守处理。当前 [QueueOrder.h](../packaging/ios/QueueOrder.h) 的 Mac 路径采用 PS4 Native 的全前序阶段入口屏障及 `Device|ResourceAlias`。先测阻塞，再用 GNM 物理页、纹理视图、DMA、存储写和未知绑定建立依赖。NVN 位不能直接套用，不能直接删除屏障。
2. **核查 scanout 的 CPU 等待。** 上游 [`present_copy`](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m#L39313-L39368) 在 GPU 队列安排拷贝及事件，再由另一队列呈现。本项目已移植三槽呈现，但 [Screen.m](../packaging/ios/Screen.m) 的 `scanout` 在发布前经 `submit:retaining:error:` 等反馈，[Bootstrap.c](../packaging/ios/Bootstrap.c) 的 `scanout_frame` 在 `flip` 返回后才发客体事件。可测这一等待是否阻塞实际关键路径，再研究以完成事件和独立生命周期交接。须保持错误反馈、槽复用、Gamma 与客体 flip 顺序。
3. **扩大附件的已证明不写回范围。** 上游 [`sd_finish`](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m#L28497-L28522) 对已加载且本 pass 未改动的附件，以及特定仅 image 写、无光栅写的颜色附件，设置 `DontCare`。深度模板还有压缩平面例外。本项目已将前一种证明用于深度模板，几何颜色附件仍保守 `Load/Store`。先统计哪些颜色附件确实未写，再检查颜色掩码、image 写和别名。上游此处没有通用的后续死存储证明，全覆盖免加载也需要独立证明。

## 基准与边界

- 上游基准是 [seedds/nxnative `0c679a982d70d043a5d824ca625557f18e237d4c` 的 `nvn_mtl.m`](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m)，blob `f19bfd6843d5bbd4a2c655b294b784edf5336772`，提取内容 SHA-256 为 `46d7990465f2db9ec907a18a4ea7af98d22952c049312b7f12de35ea57c4879d`。另一份 nxnative 源码 `ae275e9e054fa90258295a70fed732c6f54fddca` 提供 arena 和镜像缓冲切片。具体原文行段与许可证见 [nxnative 引用说明](../packaging/ios/third_party/nxnative/README.md)。
- 本项目历史基线为 `b3921b7`。下列提交号标识对应代码的引入历史，较新的适配以仓库相对路径所指源码为准。“原样继承”只指所列源码切片，不指整条 GNM 执行路径。
- 实际路径为 `Submit.c::g3_submit` → `CommandStream.cpp::g3_walk` / `Submit.c::execute` → `Screen.m::drawGuest` → `Geometry.inc::geometry` 或 fullscreen/compute 分支 → `MetalReplay.m::cutAfterEncoder/submit` → `Bootstrap.c::scanout_frame` → `Screen.m::scanout` / `PresentRing.h`。因此仅找到被引用的上游文件，不等于每个 draw 都触发其优化。
- “未触发”只限指定日志窗口及该计数。“尚未接入”表示未在当前调用链中找到对应机制。未知情形继续走保守路径。当前目标仅 Mac 原生 GNM→Metal 4，不把其他图形后端列为实现方案。

## 命令调度的主要架构差异

[Submit.c](../packaging/ios/Submit.c) 的 `g3_submit` 复制主命令后投递到串行队列。`process` 调用 [CommandStream.cpp](../packaging/ios/CommandStream.cpp) 的 `g3_walk`，在串行工作流中解码 PM4 和准备绘制。第 97 轮及之前还由这一工作流直接编码 Metal。第 98 轮起，[MetalRecord.h](../packaging/ios/MetalRecord.h) 接入上游独立编码线程。PM4 生产者负责读取寄存器、客体内存、准备资源和记录操作。第 109 轮起，编码线程按顺序执行 Metal 调用和提交。GPU 执行、视频输出与完成回调可并行。

[上游记录和编码实现](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_rec.h#L87-L426) 的 `rec_on`、`rec_publish` 和 `rec_thread` 将有序操作记录与 Metal 编码分到不同线程。记录包含状态、绘制、屏障和提交等操作，需要复制可变描述符并保持相关对象有效。资源和 pipeline 的创建并未全部移出原线程。[上游提交路径](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m#L6045-L6066) 发布记录后可以继续，直接呈现前用 `sub_commit_wait` 等待前序命令实际进入 Metal 队列，这不等于等待 GPU 完成。

[MetalBatches.h](../packaging/ios/MetalBatches.h) 和 [MetalReplay.m](../packaging/ios/MetalReplay.m) 已接入上游 `REC_CMT_SEG` 和 `rx_commit`。GPU 忙时可以暂存最多 48 个已经结束的中间缓冲区。上游编码线程在有工作时继续编码，在空闲时做有界等待后刷出。第 109 轮起默认只使用异步提交，PM4 生产者计算已入记录队列和尚未完成的工作，达到繁忙阈值便暂不切段。显式设置 `DM_NVN_SUB_MERGE=1` 才启用繁忙切段和暂存。

等待不能一概删除。间接 PM4 需要在执行到它时取得有效快照，当前 `g3_walk` 会先等待读回。`WAIT_REG_MEM`、DMA、谓词查询、EOP/EOS 和视频输出各有可见性或顺序要求。`waitPredicate` 已按物理重叠及映射代际寻找对应生产者，无法确认时保守回退。`g3_submit_done` 后的串行队列同步并不表示 GPU 已完成。拆分调度时须区分解码完成、进入 Metal 队列和 GPU 完成，保留各自边界与错误处理。

### 本次迁移的边界

- [原始切片表](../packaging/ios/third_party/nxnative/README.md#metal-4-recording-on-macos) 列出了固定版本的文件、行号和差异。保留了原始 `rec_t`、每块 2,048 条记录、`rec_publish`、`rec_thread`、`rec_drain` 与代理方法。Mac 在取空闲块的慢路径限制为 16 块，保证编码落后时内存有上界。
- 可变的 render pass 描述符按调用时复制。复用的顶点、片元参数表随回放对象存活，写表和绘制在同一记录流中。单次创建的表由记录持有。缓冲区、驻留集、纹理和查询槽仍由相应提交持有到 GPU 完成。栈上的 `G3Draw` 和客体寄存器指针不会跨线程传递。
- 只允许一个主回放对象使用上游单生产者。独立编码线程结束真实缓冲区后才用同一分配器开始下一段。复制切段和代际末尾使用 `REC_CMT_NOW`。生产者等到 `RO_NOTE` 确认整个批次已经提交，才发送时间线信号。回收仍等 GPU 完成。停机用 `rec_drain` 收尾。每个驻留集有自己的待处理操作数组，引用保留到应用变更。驻留集变更与队列提交共享锁。
- `tests/mac_battle.py run --encode-thread 0` 和 `--encode-thread 1` 允许同一程序对照。在日志中分开统计 PM4 线程 CPU、编码线程 CPU、等待编码、GPU 反馈和 GPU 结果等待。每个线程的 CPU 时间有重叠。编码线程工作量还要同时看实际记录数量和绘制数。
- 仅合并同一代内没有独立客体信号的段。一个实际提交计一次 GPU 反馈。每个批次仅有最后一个缓冲区可以带客体完成动作。跨代合并仍会改变标签、遮挡查询及显示可见顺序，暂未开启。

## 同步、批次与资源

| 机制和上游依据 | 状态、当前调用链与限制 |
| --- | --- |
| 屏障与别名，`barrier_game` / `ad_pass` / `ad_note`，上游约 3522–3605 行 | **部分**。`QueueOrder.h::orderedRender/orderedCompute` 已用 PS4 Native 阶段与可见性规则（`8104dde`、`e2ed34b`）。NVN 的游戏屏障/别名范围缩减未接入。按物理重叠、未知 shader 写和队列边界补证明前必须保守。 |
| 提交、分段，上游 `cut_policy` / `cut_impl` | **原样继承切片 + 已适配**。`MetalReplay.m::cutAfterEncoder` 与 `Geometry.inc::geometry` 适配 GNM 命令、flight 和可见性（`0a1c287`、`7c1583c`）。`g3InspectPass` 遇到尚未取得的间接块会停，不推测后续。battle74 完整窗口中 longpass 分割有记录，不等于已证明它带来帧率收益。 |
| 异步提交与合批，上游 `rec_publish` / `rec_thread` / `rx_commit` | **已适配**。记录线程与编码提交线程流水执行。上游的繁忙切段可通过 `--encode-thread 1 --sub-merge 1` 对照。仅在同代内合并。见[源码切片](../packaging/ios/third_party/nxnative/README.md#queue-submission-on-macos)。 |
| GPU 信号后的 guest 写回，上游 [`post_early`](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_mtl.m#L6100-L6113) | **语义适配**。[Timeline.m](../packaging/ios/Timeline.m) 的 Mac `notifyOnSignal` 对有 post action 的 fence 按需注册 shared-event listener，复用有序完成及 `post_claim`，避免反馈与监听器重复执行。[MetalReplay.m](../packaging/ios/MetalReplay.m) 在提交和向已提交 fence 追加动作时接入。上游的 `post_early` 在等待路径使用，不能称本项目的异步 listener 为上游原样代码。双门控证据和错误限制见下。 |
| allocator 和 arena，上游 `allocator_begin/seal`、另一版 nxnative 的 `arena` | **原样继承切片 + 已适配**。`MetalReplay.m` 按队列和完成序号管理 allocator，`UploadArena.h` 等使用方须服从 flight 生命周期。导入和适配见 `82bbda5`、`9a86323`、`0a1c287`。**第 74 轮至第 3840 个 job 未触发扩容或槽等待**，该轮 累计日志为 0 grown、0 waits。其他负载未知。 |
| 纹理上传，上游 `up_begin/up_flush` 约 7161–7250 行，三槽 staging 批量提交 | **尚未接入同款上传批次**。[Material.inc](../packaging/ios/Material.inc) 当前使用 `replaceRegion:` 并检查资源变化。battle74 660 帧窗口平均 0.145 次上传、0.238 MiB/输出，约 2221.5 次缓存命中/输出。加载阶段另测。异步化需要客体数据快照、写世代、别名、错误重试和 staging 生命周期。 |
| 物理地址与资源查找，上游 `vrange.inc`、`nvn_hmap.h` | **原样继承切片 + 已适配**。`PhysicalIndex.h::g3IndexVisit`、`MetalReplay.m` 的映射/失效和 `Material.inc` 的资源缓存适配 PS4 物理区间（`1c0b0e2`、`46c9d57`）。CPU/GPU 写入、部分重叠及纹理视图仍决定失效。 |
| 索引扫描，上游 `ix_minmax` / `ix_range` | **原样继承切片 + 不适配直接移植相邻缓存**。`ix_minmax.inc` 原样引入、GNM 校验索引及 signed base（`204eae8`、`93c2cbd`）。`ix_range` 缓存依赖 NVN 的脏版本，而客体未插桩 CPU 写及其他写源尚不能完整提供，当前扫描活数据。 |
| 查询与谓词，上游 visibility ring、`vis_need_scan` | **原样继承切片 + 部分**。`MetalReplay.m` / `Visibility.h` 使用池和分段的 ZPASS 次序（`986b5f7`、`d96b9db`、`7c1583c`）。上游按 NVN reset/report 预扫取消不可观察计数，不能等同 GNM paired ZPASS、predicate 和别名。需先证明 PM4 可见范围。battle74 的 predicate 等待平均 2.275 ms/输出，是等待指标，不是可直接消除的 GPU 时间。 |

## 绘制、附件与采样

| 机制和上游依据 | 状态、当前调用链与限制 |
| --- | --- |
| pipeline 缓存与预热，上游 `pso_get_ref`、状态键 | **已有对应实现，非原样移植**。`Geometry.inc` / `Screen.m` 通过 `MetalPipelines.m::pipelineForKey` 按程序及描述符缓存，合并同键并发编译并支持异步预热（`557adeb`）。失败不会作为成功缓存。不同客体状态、shader 变体和附件格式仍须完整入键，当前窗口没有可归因的编译收益数据。 |
| 离线着色器与 PSO 预热，上游 `warm_start` / `warm_claim`（23734、34115 行） | **部分**。[MetalPipelines.m](../packaging/ios/MetalPipelines.m) 的 `loadAndPrewarm` 在后台读取匹配的管线清单，`pipelineForKey` 对相同键只构建一次，保留至多 1,024 个活动条目。几何和全屏调用在首次未命中或另一线程仍在构建时可能同步等待。已有离线 metallib 和清单预热，全游戏所有 PSO 预编译尚无证据。 |
| 状态影子与 argument，`encoder.inc`、`argument.inc`、`apply.inc` | **原样继承切片 + 已适配**。[DrawState.h](../packaging/ios/DrawState.h) 的 `g3PrepareDraw/g3TableImage` 和 [Geometry.inc](../packaging/ios/Geometry.inc) 做 GNM 状态与表项比较及每 pass 参数复用（`7d22456`、`07c1c4e`）。资源描述符仍需读取当前字节、检查映射并保活，不能跨 draw 无条件复用。 |
| fullscreen 参数，上游 argument table 与提交期 arena | **语义适配**。[PostArguments.h](../packaging/ios/PostArguments.h) 的 `g3PostUpload/g3PostBind` 将现有 GNM 参数 ABI 写入本次提交持有的 arena，并复用 replay 的 vertex/fragment 表。[Screen.m](../packaging/ios/Screen.m) 分别准备阶段数据。Apple M2 上 [post 参数专项测试](../tests/test_ios_timeline.py) 用真实 Metal 4 GPU、两批受控提交检查五个偏移、阶段隔离和数据寿命。不代表游戏画面或帧率验收。 |
| uniform 快照，上游 `ub_snap`、`ubp_get` | **部分**。[UniformSnapshot.h](../packaging/ios/UniformSnapshot.h) 保留 4096 个槽并将可复用大小上限扩至 64 KiB，`Geometry.inc` 在映射锁下比较实际客体字节，按绑定反射排除非只读槽，同一提交内跨 encoder 复用，上传内存进入下一轮分配时失效。槽位计算加入地址低 8 位，区分同一 256 字节内的常量。上游 CPU 拷贝 worker 尚未因此移植。[绑定测试源码](../tests/mac_binding.m) 包含 64 KiB 最后一字节变化、补零和换 pass 的检查，不以此推断游戏结果。battle74 第 3840 job 的统计为每 job 约 1207.1 次复用、1246.9 次复制、0.45 MiB 避免复制，不是节省的时间或上限变更的专项证明。 |
| 同附件合并与反馈，上游 `rt_same`、`draw_samples_rt`、feedback snapshot | **部分**。`Geometry.inc::geometry` 对相同目标保持一个 encoder，遇到目标变化、物理反馈或待 resolve 则结束。未发现上游 framebuffer snapshot 缓存的等价完整实现。battle74 统计每输出约 31–34 次 target break、约 1 次 hazard break。不能据此断言都可合并或 hazard 都来自反馈。 |
| load/store 和 clear，上游 `sd_finish`、`pass_load/store` | **原样继承切片 + 语义适配**。[PassPlanner.h](../packaging/ios/PassPlanner.h) 的 `g3LoadPlanes/g3EndDepth` 按深度和模板平面分别处理。`g3CanFoldDepth` 可将符合条件的深度或阴影清除并入后续 pass 的完整附件 load clear。必须是同一深度附件、无采样图像且尺寸有效，Mac 纯深度 pass 可接受不超过附件的绘制尺寸，混合颜色附件仍要求尺寸相等。条件不满足时 [Geometry.inc](../packaging/ios/Geometry.inc) 先单独落地清除。`g3StencilOnly` 只在满足 GNM 状态约束时省略深度平面。新版 [Metal 4 平面测试源码](../tests/metal4_planes.m) 包含半幅绘制、整个深度附件清除和拒绝条件的检查，结果另行验证。颜色附件仍需独立写入证明。battle74 记录的 `folded clears` 为旧窗口观察值，打印有四舍五入，不代表新版路径的触发情况（历史引入 `c4dbeb8`、`33ae285`）。 |
| 层/切片合并，上游 `sm_scan` / `sm_amp_get` | **尚未接入**。NVN 的连续 layer 与 vertex amplification 需证明 GNM 目标、视图、着色器和跨层依赖等价。现有首战记录不足以证明存在可合并的层，也不足以断言没有。 |
| 上传/查询前瞻或 NVN multi-draw/indirect-count | **不适配直接移植**。Switch 的记录格式、句柄和 GPU 计数语义不同于 GNM PM4。仅在识别到等价 guest 指令及所有顺序、越界条件后，才能设计适配。 |
| sampler、sRGB、呈现，上游纹理视图、`present_raw_src` / `present_copy` | **部分**。`Material.inc::materialSampler` 已缓存采样器并映射 GNM 格式。`PresentRing.h` 移植三槽队列（`a7a1178`、`6b31e72`），`Screen.m::scanout` 使用项目自己的 BGRA 视图和 Gamma compute。不能直接把 sRGB 解码从过滤前移到过滤后。Gamma=1 的拷贝快捷路径也须验证各输入格式、通道、alpha 与逐像素结果。 |
| GPU 编码器计时，上游 `gpuprof.inc` | **原样继承切片 + 已适配**。`GPUProfile.h` 接入 GNM 队列（`dc60280`、`93c2cbd`）。日志 pass 标签只是首个 PS，计时覆盖整个 encoder，并不等于该 shader 的独立耗时。上游带宽计数在此适配中没有对应测量，日志中的零不能当作零带宽。 |

## 双门控验证与边界

[双门控专项测试](../tests/ios_timeline.m) 在 Apple M2 上以真实 Metal 4 队列执行第一批 GPU copy，确认数据和事件已到达，然后让第二批停在另一道 gate。该机驱动的第一批 feedback handler 在 gate 关闭的 200 ms 内尚未进入。当前 listener 在不提交新工作、CPU 不主动等待 replay 的情况下，使 GPU 写入的模拟 ZPASS 数据和 guest 通知按序且仅一次发布。从无动作的已提交 fence 追加动作也有覆盖。去掉两个 listener 接线点的对照在 gate 关闭时等待通知超时。双门控和 fullscreen 参数两项专项测试均已在该 Mac 通过。这不是游戏验证，也不能推广为所有设备的驱动行为。

SharedEvent 只能证明其前面的 GPU 工作已结束，不能证明随后收到的 `feedback.error` 为空。合成测试覆盖错误在 signal 前后的两种情况。signal 前已报告错误时不执行 post。错误晚于已经发布的 post 时，只能标记失败并停止后续动作，无法撤销已写入的 guest 数据。尚未制造真实 GPU 命令错误，不能据此声称真实驱动错误下的发布安全。

## 证据使用约定

battle74 的 `summary.json` 是完整本体、单采样和诊断参数的一次窗口运行。660/660 次像素比较有变化，像素变化 55.981 FPS、显示回调 55.921 FPS、GPU feedback 15.984 ms/输出。两种 FPS 含义不同，且像素比较开销包含在运行里。allocator 和 uniform 数字来自该轮 `play.log` 第 18751–18752 行。该轮没有截图留证（`capture_missing=true`），输入随加载存在偏差，不可与不同采样数、诊断或输入的批次直接归因对比。上述归档是本地测量记录，不在仓库中。[timeline](../tests/test_ios_timeline.py)、[visibility](../tests/test_mac_visibility.py)、[present ring](../tests/test_mac_present_ring.py)、[binding](../tests/test_mac_binding.py) 为仓库专项测试，不能仅凭测试文件存在推断其在游戏中通过。

## 预编译着色器的覆盖范围

本机完整镜像使用离线 `guest.metallib` 和嵌入程序的补充库。按本机三个缓存目录的顺序去重后，在 574 个已知布局和变体条目中，按现行函数选择规则推算有 239 个取自基础库，335 个取自补充库。后者包含优先选择裁剪变体的 301 个顶点条目。这里统计的是条目，无法推断全游戏覆盖率或每种变体的调用频率。

第 83 轮日志中，作业 4020 的第 32 号编码器有 353 次绘制，涉及 44 个片元程序。用当前布局映射复核，38 个走基础库、6 个走补充库，未发现这些程序使用 `optnone` 包装。没有保留该轮对应的原始可执行文件，因此这里只能按现有映射推算。确定实际像素覆盖和纹理带宽仍需单独测量。

## 纹理用途及所有者更新实验

`TextureUsage.h` 经字节复核复用公开 nxnative 0c679a98 的格式对和
`tex_need_pfv`，由 Mac GNM 准入层处理 Apple5、私有 BGRA8、1×/2×
与实际用途，不能把上游格式判断当成视图兼容性证明。Mac 原生 Play 默认在 Apple5+ 选择 `exact-color`；不支持时回退 `legacy`。iPhone 默认仍为 `legacy`。
`exact-color` 是可隔离的窄 B；`adaptive` 在同一规则上接入版本/拥有者校验，
并按上游 `tex_upgrade / own_upgrade` 顺序适配有效单采样私有存储升级。
见 [来源表](../packaging/ios/third_party/nxnative/README.md) 与
[实验矩阵](mac-metal4-texture-usage.md)。iOS 无此策略。
