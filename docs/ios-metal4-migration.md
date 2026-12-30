# Mac M2 原生 Metal 4 迁移台账

双端共享核心的 [提交与双 SDK / Mini 证据](metal4-shared-core-ledger.md)独立验收；iPhone 真机、异步槽归属及物理 60 Hz 不由构建或 Mac 回归代替。

当前目标是 Mac M2 上将 GNM/PM4 直接翻译为原生 Metal 4，游戏绘制和显示使用 Metal 4 队列、编码器、参数表及驻留管理。着色器离线转换，运行时创建原生管线对象。不引入 Vulkan、MoltenVK 或 Metal 3 回退。遇到未支持的命令或绑定应停止并报告。部分路径记录 opcode 和当前解码段内的偏移，尚不能保证都保留完整客体命令地址。

`packaging/ios` 等名称沿用原工程目录，Mac 回放与 iOS 有共用代码，也有仅在 Mac 编译的等待、纹理缓存和写回分支，不能把它们当作同一实现。iOS 任务暂停，以下 Mac 证据不代表 iOS 验收。桌面原版亦有独立构建目标。

## 参考版本

以下为六份相邻参考检出及另一份公开 nxnative 克隆的精确版本。用途说明区分直接复用与语义参考，不代表参考项目或本项目已经过整游戏验收。

| 参考 | 精确提交 | 用途 |
| --- | --- | --- |
| `../nxnative` | `ae275e9e054fa90258295a70fed732c6f54fddca` | 直接复用原版回读缓冲池和上传 arena。参考 Metal 命令和镜像生命周期，不移植 Switch 内存布局或格式转换。 |
| `nxnative-public` | `0c679a982d70d043a5d824ca625557f18e237d4c` | 直接复用节奏、区间索引、编码状态、pass、完成领取、分段策略、GPU 诊断与纹理到缓冲区复制片段。以 GNM 值和生命周期适配，未移植完整 NVN 路径。 |
| `../ps4-native-mac` | `40062a1a9fb4dfa06d14e2a4447f8800ec963181` | 直接复用部分 PM4、等待、DMA、纹理布局及缓存预算源码和测试。适配客体物理映射及 Metal 4，未覆盖完整 PS4 队列和命令。 |
| `../bloodborne-runtime` | `d415d51840712db578094e8bf5fc85af60c3775b` | 仅参考异步 CPU 拷贝顺序与诊断事件。不移植 Vulkan 后端。 |
| `../bloodborne_mac_port` | `eba4632834823a5b344fba633f08a428386ac2b2` | 仅参考客体区间统计和上传环生命周期。 |
| `../OlympusPort` | `e172f799ac63163af442ec03f430dc88ade1d879062053bb6f10552e824b9dbc` | 仅参考本游戏的目标与纹理语义，不移植其图形后端。 |
| `../god-of-war-3-ios` | `74c2a4b1abd0449b9b316290623d8413d361f419` | 仅参考本游戏的稀疏内存拷贝与写回语义，不移植其图形后端。 |

公开克隆位于 `$GOW3_BATTLE_ROOT/native-ref/nxnative-public`，无工作树文件。从 `0c679a9` 的 Git 对象读取 `dm/gfx/nvn/nvn_mtl.m`，blob 为 `f19bfd6843d5bbd4a2c655b294b784edf5336772`。相邻检出的同名文件 blob 为 `d4362a9fb78cae16dff89f7b99f9c7df9dfa6d87`。其中 `texture_buffer.inc`、`cut_policy.inc`、`cut_impl.inc`、`gpuprof.inc` 来自公开版，`mirror_buffers.inc`、`arena_types.inc`、`arena.inc` 来自相邻检出，不能混淆来源。公开版包含分区索引 `vrange_tab`、命令关联驻留集 `res_name` 和可选显示队列 `g_pq4`。这不表示本项目照搬了后者。

Apple 的 [Metal 4 核心 API](https://developer.apple.com/documentation/metal/understanding-the-metal-4-core-api)、[资源同步](https://developer.apple.com/documentation/metal/resource-synchronization) 和 [驻留集](https://developer.apple.com/documentation/Metal/simplifying-gpu-resource-management-with-residency-sets) 说明了资源可见性和生命周期。GPU 有访问冲突时需要同步。使用中的 allocator 不能提前 reset。资源须对相应命令可见。[ResourceAlias 可见性选项](https://developer.apple.com/documentation/metal/mtl4visibilityoptions/resourcealias)专门处理别名虚拟地址的一致性。是否能缩小屏障范围需靠目标设备的正确性与性能证据决定。

## 本项目的接入状态

以 `399f86b` 保留原生首战的历史基线。以下按提交核对至 `52a38bd`。提交号用于定位源码和测试，实测证据另列。

| 模块 | 上游原文 | 接入与测试源码 |
| --- | --- | --- |
| 帧节奏、哈希表和区间索引 | `0945a08` | `1c0b0e2`、`c92ac07` |
| 间接指令和链跳转 | `a9d3482` | `1c0b0e2`、`c92ac07` |
| 绘制状态和参数表 | `9c3a4b3` | `bb446d2` |
| 深度清除与存储 | `c4dbeb8` | `33ae285` |
| PS4 纹理布局 | `4bd4824` | `09028c0`、`e2ef9fc` |
| 提交校验、DMA、完成任务领取 | `4fc8cf3`、`dd0de7b` | `e5d9f4f`、`9387cff` |
| PS4 纹理预算与 Mac 缓存 | `c62fe95` | `c6b258c` |
| PS4 待完成标签与同队列等待 | `1647c28` | `885bfab`、`75e18a9` |
| Mac 映射缓存及管线反射缓存 | — | `885bfab`、`2098aeb`、`a3b75e0` |
| nxnative 回读池与 Mac exposure | `e425576` | `5e87ad9` |
| PS4 遮挡查询与 GNM 异步适配 | `ba4e6b3` | `8e9f704` |
| nxnative 分段策略与上传 arena | `7e25a19`、`9a86323` | `0a1c287` |
| Mac 材质键与采样器缓存 | nxnative `nvn_hmap.h` | `ce9482d`、`dc60280` |
| nxnative GPU 编码器诊断 | `b63c382` | `dc60280` |
| 已提交 fence 追加完成动作 | 参考 PS4 Native `FenceNeeds` | `54a156b` |
| 长 pass 分段与绑定复用 | nxnative `cut_impl.inc::pass_split_enough_left`、`nvn_mtl.m::dss_get`、`nvn_hmap.h` | `0b41879`、`8bda8ff` |
| 可选的单采样 | 本仓库 `gpu/shadps4/video_core/amdgpu/gow3_msaa.h` | `9ca4395` |
| Mac 命令分配器池 | nxnative `nvn_mtl.m` 第 174–177、3470–3479、3487–3490、6053 行 | `3a0a5ee`、`82bbda5` |
| 顶点起点、索引与输入分量 | PS4 Native `ps4_gnm_draw.mm::GetDrawOffsets`、`ps4_gnm_backend_metal4.mm` 第 933–941 行，shadPS4 的 `specialization.h` 和 `amdgpu/pixel_format.h` | `af972c2`、`65182d9` |
| 查询等待范围 | PS4 Native `OcclEventDone`、nxnative `rc_commit` 与 `rc_find` 对挂起写回的处理 | `44ebf2b`、`dc3582e` |
| Mac 显示和输入 | nxnative `nvn_mtl.m` 第 1466–1467、1469–1478 行，第 39313–39368 行作拷贝对照。AppKit 窗口与输入为本地适配 | `91d0732`、`3b1e294`、`a7a1178`、`6b31e72` |
| 查询缓冲与物理写回 | nxnative `vis_take`，`rp_begin_ex`，`nvn_mtl.m` 第 3128–3140、3498、5519–5531、6006、12661–12663 行 | `986b5f7`、`d96b9db` |
| 起始屏障 | PS4 Native `ps4_gnm_backend_metal4.mm` 第 24–31、47–48、731–732、758–759、778–779 行 | `8104dde`、`e2ed34b` |
| 长 pass 调度与诊断 | nxnative `pass_split_try`、`pass_split_draws`、`gpuprof.py::parse` | `80265f9`、`59b24c5`、`00c887d`、`52a38bd` |
| 零顶点和重复绑定 | nxnative `zero_buf` 第 8636–8644 行，`res_add` 的驻留去重语义 | `074ac8a`、`7d22456` |

原样导入的文件、上游行号和许可证见下方两个 third_party 目录。以下列出各模块如何使用它们。

| 模块 | 参考与取舍 | 本项目落点及边界 |
| --- | --- | --- |
| 间接 PM4 | **直接复用**  `../ps4-native-mac/pkg/runtime/modules/libSceGnmDriver/ps4_gnm_ib.h` 及其 chain 测试。**语义适配**  `packaging/ios/CommandStream.cpp::g3_walk` 调用原版 `Walk`，接入 `Submit.c::process`。 | 当前支持图形 DCB 的 `INDIRECT_BUFFER`（`0x3f`）调用和链式替换。子块在进入前先 `gow3_ios_flush(1)`，再检查映射并复制。无效范围、深度或包返回错误。链式循环靠每次 `g3_walk` 最多进入 65,536 个子块的上限阻断，并非识别重复地址，超过上限的合法长链也会报错。原版测试覆盖链、嵌套及深度。`tests/ios_reference_commandstream.cpp` 是本项目适配器用例。其他间接包尚未全部覆盖。 |
| 等待和事件 | **直接复用** `pending_label.inc` 中 PS4 Native 的 `PendingLabel`、`WaitSatisfied`、`WaitMetBy`、`WaitRegMemReady` 等片段。**语义适配** `CommandStream.cpp::g3_queue_wait_ready` 和 `Submit.c::execute`。 | 同一图形队列上的受支持 `WAIT_REG_MEM` 可用待完成标签证明后续 PM4 有序，无须为此先排空 GPU。`8e9f704` 后是否有查询不再一概阻挡该判断，CPU predicate 另行检查重叠的未完成查询。客体 CPU 的标签写入和中断仍经 `Screen.m::releaseGuest` 有序发布。Mac 默认可将非中断标签留在当前提交代，时间戳单独处理。`G3_STRICT_WAITS=1` 可复测严格等待策略。未解决的等待、间接块读取、DMA 和有依赖的查询仍按需要等待或提交，`wait_memory` 有限轮询并报告超时。**未移植** PS4 可暂停/恢复队列、完整计算队列与 watchdog 跳过策略。不能视为完整 PM4。 |
| 异步 ZPASS 与 predicate | **参考并语义适配** PS4 Native `ps4_gnm_draw.mm::OcclEventDone` 等遮挡查询流程。`ba4e6b3` 原样保存的 `occlusion.inc` 是上游对照，`8e9f704` 的 `Visibility.h`、`MetalReplay.m::visibility` 和 `Screen.m::queryGuest` 是本项目适配。 | `Submit.c::zpass` 处理受支持的成对开始/结束地址。Metal 按绘制使用独立计数槽，队列完成动作按顺序累加并写入客体快照和有效位，槽及目标物理窗口由提交生命周期持有，不把任务栈指针留给异步回调。Mac 结束带可见性查询的 pass 后可先提交查询。在 `waitPredicate` 中用 128 字节物理范围检查待写回的查询和标签，别名会命中相同物理页。等待最近一次重叠写入，未提交或无法证明安全时保守提交并等待。严格等待模式保留更保守的提交方式。写回失败停止后续动作，已经写出的部分不能撤销。并非完整 PS4 查询实现。 |
| ZPASS 测试边界 | **本项目测试源码** `tests/mac_visibility.m`、`tests/test_mac_visibility.py`，以及 `tests/ios_timeline.m` 的查询用例。 | 前者以真实 Metal 4 分别绘制可见与不可见三角形，结合门控事件检查计数和有序快照。另覆盖重复/乱序反馈、边界、失败及持有期。后者在真实队列上用测试计数检查跨 Metal 提交、别名和后续事件顺序。这些是有范围的原生测试设计，不等于 `Submit.c` 全 PM4 路径或整游戏已经验收。 |
| DMA、写入及别名 | **直接复用** `ps4_gnm_metal.mm::HandleDmaData` 的解码、填充和复制分支，见 `Dma.h`。**语义适配** 参考 `ps4_gnm_draw.mm::NotifyGuestWriteImpl` 及 `ps4_gnm_resources.mm::NoteBufferWrite`。 | `Submit.c` 处理受支持的 `DMA_DATA`，在复制前等待已有 GPU 工作，`runtime_memory_dma` 锁定映射并快照源数据，避免通过别名覆盖尚未读取的字节。写入通知共享区间索引。内存复制和 32 位填充要求相关范围能解析为连续物理区间，且 backing 未被未同步的私有目标覆盖。不满足时停止。`tests/ios_timeline.m` 手动制作快照并调用适配函数，尚不能代替 `Submit.c` 到 `runtime_memory_dma` 的完整路径测试。GDS、寄存器、私有附件转换、GPU 异步 DMA 和完整的写入版本队列仍待迁移。 |
| 物理区间和缓存 | **直接复用** 公开 nxnative 的 `nvn_hmap.h` 和 `vrange.inc` 所含类型、分桶、插入和删除。**语义适配** `PhysicalIndex.h::G3PhysicalIndex`、`g3IndexVisit` 将索引改用于 PS4 物理偏移并枚举所有重叠项。`885bfab` 另参考 nxnative `pc_get`/`pc_put` 适配地址翻译缓存。 | `runtime_memory.c::runtime_memory_metal_window` 解析连续客体范围。映射代数及 `metal_cache_get` 使 Mac 可复用有效地址翻译并在映射变化后重新解析，缓存不持有可变映射表指针。`MetalReplay.m::track`、`valid`、`wrote`、`guestRange` 用于注册、重映射检查、失效和共享窗口。`tests/ios_timeline.m::replayAliases`、`tests/ios_reference_index.c` 和 `tests/test_mac_window.c`、`tests/test_mac_window.py` 提供别名、边界、映射变化等测试源码。它们不能证明真实游戏中所有 CPU/GPU 写入、部分别名、格式视图及逐出均被处理。 |
| Mac exposure 延迟写回 | **直接复用** `e425576` 从公开 nxnative 导入 `enc_b_copy_texture_buffer`，从相邻 nxnative 导入 `mrbuf_get`/`mrbuf_put`。**语义适配** `5e87ad9` 的 `MetalReplay.m::mirrorExposure` 和 `Screen.m::drawGuest`。 | 限 Mac、默认等待策略下，三顶点绘制产生的单采样 `1×1 RG16Float` 目标可在当前 Metal 4 命令中带 Device/ResourceAlias 屏障复制到池化临时缓冲。四字节目标须满足映射和对齐条件。提交槽保留原物理页窗口，并标记重叠索引的写入版本。GPU 完成后按 timeline 动作顺序原子写回原物理页，再归还缓冲，后续有序的 CPU 事件发布排在写回之后。地址后来重映射不会将此次完成写入导向新页。严格等待模式或条件、设备、驻留集、缓冲及编码器不满足时使用原有排空后同步回读路径。池只绑定首次使用的设备。这条路径只覆盖上述写回，无法防止任意 CPU 提前覆写，客体仍须遵守同步边界。 |
| Mac exposure 测试边界 | **本项目测试** `tests/ios_timeline.m::exposurePost` 使用真实 Metal 4 命令和 shared event 控制完成时序。 | 用例设计覆盖别名、未对齐拒绝、提交前后重映射、原物理页写入和缓存失效，并多次调用池化路径。下一完成动作模拟事件读取。它测试回调模型，不能代替 `Submit.c` 中真实 EOP 到整游戏的端到端验证。测试源码存在不等于运行通过。 |
| 命令与资源生命周期 | **直接复用并适配** nxnative `post_claim` 领取规则。参考 `post_rec`、`post_complete`、`post_early` 及 PS4 `ps4_gnm_backend_metal4.mm::Submit`、`OnFeedback`、`Recycle`。 | Mac 在一条回放队列中复用命令分配器，初始 3 个，最多 8 个。每个分配器在一个 PM4 job 内最多服务 64 次提交。在途记录按需创建，上限 512。每份 `G3Flight` 持有命令、驻留集、上传页、引用和完成动作。分配器复用前检查覆盖的最后一个 fence。`begin`、`submit`、`retire` 已接入 `Screen.m`。`Timeline.m::G3Timeline` 在锁内领取顺序动作，锁外执行可能阻塞的写入，再在锁内发布完成或失败。GPU shared event 与 CPU 完成发布、反馈是不同推进路径。`tests/ios_timeline.m` 包含完成顺序、竞态、别名和 slot 生命周期用例。Mac 的 replay 和 scanout 使用游戏队列，`Screen.m::commit` 仍在独立的 VideoOut CPU 队列等待拷贝反馈，之后才发布客体翻页。窗口显示使用另一条 Metal 4 队列。 |
| 已提交 fence 的追加动作 | **语义适配** PS4 Native `AfterGpuImpl`/`FenceNeeds`。`54a156b` 的 `MetalReplay.m::afterGPU` 调用 `Timeline.m::appendAction`。 | Mac 无活动 command buffer 时，最新已登记 fence 尚未被领取则锁内追加动作。若所有先前动作已经发布，串行 CP 可直接执行。若列表已被领取且尚未完成，则新建一代排在后面，避免并行写客体。写入失败会使 timeline 失败。`tests/ios_timeline.m::timelineReordering` 有追加、顺序及重复反馈用例。它不单独证明所有并发竞态或整游戏正确性。 |
| 分段提交与上传 arena | **直接复用** 公开版 `cut_policy.inc`，并保留 `cut_impl.inc` 作参考。相邻版 `arena_types.inc`、`arena.inc` 原样导入。**语义适配** `SegmentPolicy.h`、`UploadArena.h` 和 `MetalReplay.m::cutAfterEncoder`、`allocate`。 | `0a1c287` 在 Mac 已结束的 pass 边界按 draw 阈值和 GPU 进度/忙碌上限提交中间 segment。各段共享本代 allocator、驻留集和资源，独立 progress event 跟踪中间段，最后一段才推进客体 fence、执行完成动作并允许回收。中间段失败也令 timeline 失败。arena 按队列绑定设备与驻留集，只复用已完成 fence 的缓冲。`0b41879` 将 `splitThreshold` 接入长 pass。`PassLookahead.h` 代替 NVN 的 op_cursor，仅在 GPU 进度允许且有足够后续绘制时切分，按 2048 次逻辑操作和 8192 个原始包双重限制前瞻。可跨合法的条件状态切换估计潜在绘制次数，前瞻不读取查询地址。实际执行仍在原位置等待和判断。遇到未知命令、间接跳转、DMA 或附件变更即停止前瞻。 |
| pass、状态与参数表 | **直接复用**  公开 nxnative 的 `encoder.inc`、`dynamic.inc`、`argument.inc`、`apply.inc` 源码片段，以及 `c4dbeb8` 导入的 `nvn_depth_clear.h`、`pass_clear.inc`、`store_state.inc`、`pass_load.inc`、`pass_store.inc`、`pass_record.inc`。**语义适配**  `bb446d2` 的 `DrawState.h` 将 PS4 寄存器翻译成这些比较需要的值，`Submit.c` 标记 dirty 位，`Geometry.inc` 在新 encoder 等边界清理影子状态。 | `G3Pass` 按附件、格式、查询等条件复用或结束 pass。`Screen.m::ordered` 使用设备及资源别名可见性屏障。`33ae285` 的 `PassPlanner.h` 接入深度清除、载入及结束存储决策，完整清除可合入后续兼容绘制，否则单独落地。**未移植**  nxnative 完整 pass 合并/推迟回放、NVN mesh 批次和 Switch 特定深度处理。状态变化、反馈及清除后的画面一致性仍需验证。 |
| 管线缓存与预热 | **语义适配**  参考 nxnative 的 `pso_key_fill`、后台管线准备和 `hybrid_get`。本项目 `557adeb` 的 `MetalPipelines.m::G3MetalPipelines` 保存受支持的描述，按设备和离线库身份预热，`Screen.m::pipeline` 和 `Geometry.inc` 已调用。 | 相同管线需求可等待正在进行的编译。`2098aeb` 的 `Geometry.inc` 按管线缓存顶点和片元反射绑定方案。不能序列化的描述由 Metal 4 compiler 按需处理。`tests/ios_pipelines.m`、`tests/test_ios_pipelines.py` 包含缓存、并发、失效和错误用例。`a3b75e0` 的 `tests/mac_binding.m`、`tests/test_mac_binding.py` 用 Mac Metal 4 着色器反射检查绑定方案。**未移植** nxnative 的 pulling hybrid 管线、pipeline archive 和其余预测策略。这里的预热是从已有离线库创建 Metal pipeline。游戏着色器仍离线转换。 |
| Mac 纹理预算和缓存 | **直接复用** PS4 Native 的 `ps4_gnm_membudget.h/.c` 和原版 `tex_evict_policy_test.inc`。**语义适配** `MetalReplay.m::sampled`、`cacheSampled`、`evictSampled` 及 `Material.inc`。 | Mac 按物理版本、映射代数及完成情况管理可重建的采样纹理缓存。`tests/test_mac_membudget.py` 提供原版策略测试驱动。策略只选可重建的采样纹理，不能把可能持有唯一内容的渲染目标、深度或存储图像当作普通候选逐出。缓存与所有纹理格式、客体写入或实际压力场景的完整一致性仍须验证。 |
| Mac 材质描述符与采样器 | **直接复用** nxnative 固定字节键 `nvn_hmap.h`。**语义适配** `ce9482d` 的 `MaterialCache.h`、`Material.inc` 和 `Screen.m`。 | 以完整 32 字节纹理描述符复用键，以完整 16 字节采样器描述符复用 Metal sampler。键缓存有数量上限，清除时释放持有引用。纹理命中仍须检查物理版本和映射代数，视频等动态数据仍需新快照。`tests/mac_material.m`、`tests/test_mac_material.py` 使用合成客体数据和真实 Metal 资源检查命中、失效、描述符变化及所有权。`dc60280` 的逐出持有期用例通过测试数组模拟在途引用，不等于实际 GPU 在途逐出场景已验收。 |
| CPU 拷贝与区间观测 | **参考语义，未直接移植**  `../bloodborne-runtime/gpu/shim/bbport_copy.cpp::Pool::AfterCopies`、`Complete` 按 epoch 依序运行等待的动作。`bbport_timeline.h` 用于诊断事件记录。`../bloodborne_mac_port/gpu/shim/bbport_upload_reservation.h::Reserve` 在 GPU tick 退休前不覆盖上传环，`bbport_arena_runs.h::BbArenaRuns` 为映射区间统计。 | 本项目使用 `G3Flight`、上传页和共享窗口管理生命周期。不能把这些参考项目的测试或其 Vulkan 后端当成本项目证据。 |
| PS4 纹理平铺 | **直接复用** `ps4_gnm_resources.mm` 的 `ComputeSurfaceLayout`、`TiledElementOffset`、`DetileSurface`、`TileSurface`。 | `TileLayout.mm` 支持单层单采样模式 10 和 14。`Screen.m::transfer` 在源为 mode 10 的有效 VideoOut 槽位且格式、范围符合条件时从 Metal 目标复制原始字节。其他受支持的源从 backing 读取。传输程序只写回指定矩形。`Material.inc` 对符合格式和布局条件的单层图像读取整块填充区域再解平铺。这不代表所有纹理都走此路径。多层和多采样的任意平铺转换仍有限制。 |
| 游戏纹理与显示 | **参考语义，未移植后端**  `../OlympusPort/switch/gpulib/shim/gow3_render.cpp::GetTarget`、`CachedRangeFor` 和 `gow3_texture.cpp::GetGuestTexture`。`../god-of-war-3-ios/native/runtime/gpu/shim/gow3gpu.cpp::MemoryManager::CopySparseMemory`、`TryWriteBacking`。 | 目标是保留纹理内容、格式、部分别名和 CPU 回读。具体覆盖范围以上述实现及测试为限。其 OpenGL、Vulkan 及运行时着色器转换不进入本 Mac Metal 4 路径。`packaging/ios/shaders.py`、`supplement.py` 是离线构建路径，`metal_guard.py` 用于审计目标路径。 |
| 节奏与统计 | **直接复用** 公开 nxnative 的 `third_party/nxnative/dm/gfx/nvn/nvn_pace.h` 和 `t_pace.c`。**语义适配** `Bootstrap.c::scanout_frame` 在串行 VideoOut 队列中计算等待，再 flip。 | `tests/ios_play.m::g3_host_frame` 分开记录带绘制标记的输出和 Metal 输出。多次绘制可合并计数，`generated 0` 是固定文字而非独立测量。`MetalReplay.m::profileFrame` 可分项记录 GPU 时间、worker 等待、纹理缓存及原因等待。`G3_BENCH_NO_AUTO_CAPTURE` 关闭窗口内自动截图，但逐输出执行 CPU 回读及像素比较并报告其开销。变化画面数不等于游戏逻辑帧或物理显示帧。`tests/mac_battle.py` 使用现有可执行文件及 `pad.txt`，记录输入偏差与完整窗口。缺少整条等待日志或 GPU 样本不当作零，像素检查或窗口不全时 `run_ok` 不通过。它仍不代表输入与参考完全一致，另须查看 `reference_inputs_exact`。`tests/test_mac_battle.py` 为离线解析用例。这些是测量工具，不构成性能验收。 |
| GPU 编码器诊断 | **直接复用** 公开版 `gpuprof.inc`、`dm/tools/gpuprof.py` 和原测试。**语义适配** `dc60280` 的 `GPUProfile.h`、编码器入口和 `tests/mac_battle.py --gpu-every`。 | 仅 Mac 显式开启 `DM_NVN_GPUPROF` 时使用 Metal counter heap 记录编码器起止并在 shared event 后异步报告。此适配中的日志“frame”按 PM4 job 计数。屏幕帧另行测量。忙碌槽、溢出或无时间戳可能丢样。诊断有自身开销，不能当作正式基准。原 NVN 附件带宽台账在此无对应实现，带宽字段无法反映实际流量。覆盖的是已插桩编码器，不应推断全部 GPU 工作。 |

上游导入的版本、片段位置及授权见 [nxnative README](../packaging/ios/third_party/nxnative/README.md)、[nxnative LICENSE](../packaging/ios/third_party/nxnative/LICENSE) 和 [PS4 Native README](../packaging/ios/third_party/ps4-native-mac/README.md)、[PS4 Native LICENSE](../packaging/ios/third_party/ps4-native-mac/LICENSE)。

## Mac 专用改动与验证位置

- `MaterialCache.h` 和 `Screen.m` 使用 nxnative 定长字节键表。对照公开版 `nvn_mtl.m` 第 23918–23938 行，以实际深度模板状态为键复用 Metal 状态，按 pass 复用纹理视图。物理窗口仍需验证来源映射。在 `tests/test_mac_binding.py` 与 `tests/test_mac_material.py` 检查绑定及所有权。
- `Material.inc` 读取 Thin1DThin 材质时，`Texture.h` 按每个元素 1、2、4、8 或 16 字节分别展开复制。8×8 微块内每行有四对相邻元素，右侧不足八个的部分逐个复制。BC 纹理以压缩块为单位。串行 PM4 线程在 `replaceRegion` 返回后复用临时空间，最多常驻 8 MiB，较大的单层只临时分配。每层仍通过原内存快照接口读取，保留映射代次和失效检查。`tests/mac_material.m` 对比逐元素 Morton 地址，并从 Metal 数组纹理读回各级 mip 核对。
- `VertexInput.h` 从 GNM 状态和用户数据取有符号顶点基址，校验真实访问区间。Metal 槽 25、28 留给缓冲大小和裁剪，属性 9 改用槽 26。旧画面中的地表缺失和拉伸在批次 36 之后的首战截图中改善。该修复会改变实际渲染工作量。
- `vertex_fetch.py`、`supplement.py` 从已有离线记录生成 `G3V1`。按 divisor、数值类型和四个分量选择器筛选顶点程序。检查过的缓存里有 9 个 VS 哈希共 11 对变体仅靠原属性布局和数值类型无法区分。保留旧布局表，新增 299 条读取记录。找不到匹配时停止，`6df50d9` 增加的 `--capture-missing` 允许离线采集寄存器。该参数不影响默认运行。
- `PresentRing.h` 直接包含上游 `present_queue.inc`，在 Mac 上创建单独的 Metal 4 显示队列、反馈队列和三份命令缓冲。复用 GNM 的字节顺序和 gamma 变换。每次读分配独立序号，重复显示同一张图也须等最后一次读结束才能覆盖。重建输出期间保留上一张已发布画面。真实双队列测试见 `tests/mac_present_ring.m`。
- Mac 的游戏队列使用专用串行反馈队列。VideoOut 先等本次复制成功，再等到目标刷新时刻，随后由 CPU 直接更新共享事件并发布纹理。这样，等候刷新期间提交的下一批游戏命令不会延迟显示队列读取这张图。仍在写入的纹理不能使用 `publishCompleted`。
- `tests/ios_play.m` 的 Mac 窗口标题分别显示有绘制标志的输出频率和收到有效时间戳的显示频率。交互运行不连续回读像素。跑分时窗口与离屏共用三缓冲复制和发布时序，逐张比较相邻输出，计数不要求整段互不相同。可用 `--texture-readback` 固定普通纹理读回。只有窗口能收到实际显示时间戳，两种结果分列。
- `--single-sample` 对应 `GOW3_NO_MSAA=1`，保留客体内存尺寸，调整 Metal 的采样和深度模板处理。会降低边缘抗锯齿质量，复测波动较大。默认仍使用客体指定的双采样。

- `VisibilityPool.h` 将可见性查询缓冲放在每条回放队列中，按需领取 8192 个 64 位槽。每个 draw 单独计数，允许一个 pass 内出现多次 ZPASS 事件，结束时累加尾部。超过容量时另用当前提交持有的缓冲。正常缓冲只有在对应的 CPU 写回已完成时才能清零复用。旧版 192 槽会强制拆分连续绘制。
- `QueueOrder.h` 保留 Device 与 ResourceAlias，前序覆盖顶点、片元、计算与拷贝，后序覆盖该编码器能执行的阶段。仍在每个编码器开头设置屏障。没有用逐绘制资源判断来删减屏障。
- `MetalReplay.m::zeroVertexRange` 复用只读零缓冲，旧缓冲随使用它的提交回收。空顶点输入与普通可变的常量快照分开。已有绑定在同一编码器中命中时省略重复登记，切换管线、映射、参数表或编码器会重置绑定记录。

## 数据生命周期与验证边界

| 数据 | 读取和所有权 |
| --- | --- |
| 主 DCB 与即时参数 | 进入 `g3_submit` 时复制到队列任务，工作线程结束后释放。单个 DCB 上限沿用参考驱动。 |
| 间接命令 | 进入子块前刷新先前工作，按深度独立保存数据。链式跳转替换当前块，普通嵌套返回父块。 |
| 寄存器与描述符 | 队列任务持有寄存器影子。着色器描述符按 PM4 回放顺序读取，回调结束前转成 Metal 绑定。 |
| 动态常量和小型数据 | Mac 使用队列自己的 nxnative arena，按最终 fence 记录使用并在完成后复用。其他路径仍有提交槽上传页。提交未完成时不能重置 allocator 或覆盖在途数据。 |
| 大顶点流和索引 | 连续物理内存可通过独立的 mmap 窗口共享。解除原虚拟地址映射后窗口仍由提交槽持有。共享内容依赖客体遵守释放边界，尚无对任意提前 CPU 覆写的全局保护。 |
| 查询、标签和通知 | `8e9f704` 后，受支持的 ZPASS 样本和客体快照由队列完成动作持有并有序发布，可晚于 PM4 任务返回。标签和中断捕获值副本并按 fence 顺序执行。GPU shared event 可证明同队列前缀，单条反馈只证明对应提交。 |

`post_claim` 沿用上游锁定规则。`post_run` 对应写回和事件动作列表，`post_complete` 对应有序领取和发布，`post_early` 对应 GPU 信号触发的 `early`。`cb_seal` 由结束编码、保留引用、登记完成记录和提交共同实现。CPU 完成序号和条件变量承担 `fence_ev_raise` 与队列唤醒职责，CPU 不替 GPU 提高共享事件值。单次反馈仅证明自己的提交，GPU 事件可以证明同队列前缀。

`tests/ios_timeline.m` 包含延迟和重复回调、停止新提交后的完成、槽位复用、超时与已报告错误的用例。测试源码的存在不代表测试已通过。若先收到 GPU 事件，错误反馈随后到达，timeline 拒绝后续 fence 登记并上报停止，已发布的客体写入无法撤销。错误用例注入反馈，尚未制造硬件执行故障。

`G3_METAL_STATS=1` 记录每 60 次输出的提交、编码通道、等待、清除折叠、数据量和 GPU 时间。CPU 时间按 60 次提交单独汇总。每个编码器开始时保留 Device 与 ResourceAlias 可见性。参考项目的 `ps4_gnm_draw.mm::ComputeBarrierImpl` 在 compute encoder 开启时插入屏障。本项目每次 dispatch 都结束该 encoder，但默认不会为 `ACQUIRE_MEM` 和部分 `EVENT_WRITE` 强制结束已有 pass。设置 `G3_STRICT_BARRIERS=1` 可复测旧的强制切分方式。两种策略在依赖和画面上的等价性仍需验证。

`G3_GNM_TRACE=1` 记录提交编号、DCB 数、完成和 flip。旧 `g3_submit` 会拒绝超过 64 个 DCB 的调用。现有测试构造了 71、72 和 128 项校验输入。任务提供的旧记录中，`399f86b` 的 Mac 首战曾在 18 次命中后停止推进。采用 `ps4_gnmdriver.c` 的逐项长度检查后，一次 Mac 回放日志 `$GOW3_BATTLE_ROOT/logs/replay10.log` 记录了 `GNM submit 2599 dcb=75` 及对应 `GNM done 2599 ... ok`，之后继续到 `Host frame 3033`，期间有后续 `GNM done ... ok`。该次最终在 3097 次输出后报告 `Metal 4 indexed triangles` 停止。日志证明这次提交及后续回放有进展，单靠这些计数不能证明与旧 18 次命中位置完全相同或旧停帧的原因已解决。

## Mac 首战已有测量

下表摘自本机 `$GOW3_BATTLE_ROOT/battle*/summary.json`，保留原批次结果供追溯。窗口按每次大 DCB 锚点后的相对位置选取，统计完整的 60 输出区间。关闭了窗口内自动截图，但仍逐输出回读并比较像素。表中两种速率是带绘制标记的 Metal 输出和像素变化输出的每秒速率，各批次恰好相同，合并列示。它们不等于游戏逻辑帧或物理显示帧。GPU 为反馈时间之和按输出归一，worker 等待按输出归一，CPU 按 PM4 job 计。三者会重叠，不能相加。

| 批次 | 状态 | 输出／像素变化（次/秒） | GPU 反馈（毫秒/输出） | worker 等待（毫秒/输出） | CPU（毫秒/job） |
| --- | --- | ---: | ---: | ---: | ---: |
| 18d | 临时脚本 | 19.144 | 27.506 | 31.289 | 20.757 |
| 19 | 计时不全，仅排障 | 22.188 | 27.198 | 23.192 | 21.379 |
| 20 | 开发测量 | 20.195 | 25.581 | 26.146 | 22.656 |
| 21 | 开发测量 | 24.160 | 21.782 | 20.634 | 20.403 |
| 22 | 开发测量 | 19.843 | 25.985 | 24.628 | 21.926 |
| 23 | 开发测量 | 24.837 | 25.575 | 16.303 | 23.142 |
| 24 | 正式基准 | 29.758 | 24.084 | 15.732 | 16.955 |
| 25 | 正式基准 | 28.929 | 23.789 | 15.351 | 18.515 |

18d 使用关闭 prelude 的临时脚本，不能作为正式输入基线，其旧版 `run_ok` 判断也不等同当前完整性检查。19 的汇总缺少一个 GPU 反馈样本，旧像素统计也未覆盖全部预期窗口，`measurement_complete` 与 `run_ok` 均为 false，表中数字只供排障。20–25 的各自汇总记录 `measurement_complete` 和 `run_ok` 为 true。但 19–25 均因加载对齐差异跳过了两个锚点前输入，`reference_inputs_exact` 均为 false，不能断言各批次经历了完全相同的战斗。24 和 25 的可执行文件哈希也不同，数值差异不能单独归因于某项代码改动。

24、25 各汇总 11 个完整统计区间、660 次像素比较，回读及比较开销分别为 1.122、1.133 毫秒/输出，已包含在该次运行中，不能简单扣除。predicate 等待分别为 5.734、4.714 毫秒/输出。纹理缓存分别记录约 2379.545／2790.800 次命中和 0.064／0.082 次未命中每输出，汇总中的命中比例经过四舍五入。它们只是这些窗口的观测，不证明整场景覆盖或达到 60 FPS。后续复测可在此追加版本、输入偏差、完整性和同口径数据。

### Mac 窗口和查询池

后续轮次使用 Mac M2、1280×720、测试镜像和原生 Metal 4 窗口。这里的像素变化只计有绘制标记且与上一次输出逐字节不同的画面。显示根据有效的 drawable 时间戳计数。每一轮都是独立首战，按大 DCB 对齐后统计完整的 60 张区间。场景、加载和输入时机有差异，`reference_inputs_exact` 为 false。

| 批次 | 条件 | 相邻画面变化/秒 | 显示/秒 | GPU 毫秒/输出 | 等待毫秒/输出 |
| --- | --- | ---: | ---: | ---: | ---: |
| 39 | 双采样，采集缺失记录 | 41.289 | 41.336 | 19.076 | 8.021 |
| 40 | 单采样 | 29.761 | 29.797 | 26.166 | 11.625 |
| 41 | 独立显示队列，采集缺失记录 | 41.463 | 41.481 | 18.989 | 6.433 |
| 42 | 独立显示队列 | 21.585 | 21.574 | 41.106 | 28.871 |
| 43 | 同版打包后 | 39.809 | 39.617 | 19.284 | 7.829 |
| 44 | 8192 槽查询池 | 40.468 | 40.471 | 18.953 | 7.003 |

### 分段门槛实验

批次 45–49 每 20 个 PM4 job 抽样一次并开启缺失程序采集，每轮战斗窗口内有 660 次相邻画面比较。用上游解析器按 GNM 提交编号匹配窗口，避免把延迟到达的回调计入下一帧。计算 1280×720 深度缓冲绘制结束到下一段第一条编码器起点的时间差，仅限编码器编号相邻、首段无颜色附件且至少绘制 128 次的样本。每轮各 33 个样本。此间隔只描述主回放队列，其他 GPU 队列仍可工作。缺失时间戳不按 0 计算。

| 批次 | 改动 | 门槛 | 间隔中位数 ms | 像素变化/秒 | 显示/秒 | 绘制次数/输出 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 45 | 查询池 | 256 | 4.699 | 39.825 | 39.819 | 2380 |
| 46 | PS4 Native 编码器屏障 | 256 | 4.754 | 40.450 | 40.471 | 2189 |
| 47 | PM4 前瞻适配 | 256 | 3.234 | 39.310 | 39.343 | 2387 |
| 48 | 同一程序 | 128 | 1.713 | 46.138 | 46.192 | 2120 |
| 49 | 同一程序 | 64 | 1.032 | 47.430 | 47.410 | 2085 |

批次 47–49 的可执行文件哈希相同。后两轮每帧绘制次数也较少，不能把全部帧率变化归因于分段。只有设备名精确匹配 `Apple M2` 的游戏入口会在无显式配置时默认 64。其他型号沿用 nxnative 的默认 256。可以通过 `--pass-split 0` 禁用长 pass 拆分，或用 `--pass-split 256` 复测原门槛。

### 打包版本的战斗结果

两次均使用 `52a38bd` 打包的 `GOW3-Metal4.app`，原始双采样，720p，有窗口，关闭逐编码器采样和缺失程序采集。包内 `play-test` 的 SHA-256 为 `7c954148cb5bd3918e6edba24dd9389ee94d0e06fbe6d3d0889f4db12ac1acfe`。以下数字包括读取并比较完整输出的时间。该比较在日常交互模式下关闭。

| 批次 | 绘制和像素变化/秒 | 60 次输出小窗口的范围 | 确认显示/秒 | GPU ms/输出 | CPU ms/job | 查询等待 ms/输出 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 | 48.055 | 45.611–50.211 | 48.044 | 19.112 | 14.618 | 4.376 |
| 51 | 47.547 | 45.423–49.570 | 47.596 | 19.372 | 15.015 | 4.395 |

每轮 11 个完整窗口、660 次相邻画面对比，全部观察到变化，回读及比较分别花费 1.556 与 1.546 毫秒/输出。两轮均无丢失的 GPU 反馈时间样本。首次加载均提前，略过参考脚本中锚点前两次输入。按显示回调到达时间分桶，分别收到 660、661 次有效显示回调，零时间戳均为 0 次。分桶边界可让显示次数与同窗口绘制数略有差异。每轮用独立存档执行到 4141 次输出后正常结束。没有使用生成帧。

默认配置的战斗表现约 48 帧/秒，未达到 60 帧。GPU 命令反馈累计时间约 19 毫秒/输出。CPU 处理命令、GPU 工作、读取结果的等待会重叠。每次输出耗时目标约为 16.67 毫秒，单靠缩短前瞻间隔仍不足以达标。阶段性测量不代表其他关卡或持续游玩结果。

单采样作为独立选项测量。批次 52 使用上述同一应用，添加 `--single-sample`，720 次比较均有变化，像素变化速率 51.904 次/秒，实际确认显示 51.976 次/秒。12 个区间范围为 48.281–57.373 次/秒。每输出 GPU 累计反馈 17.293 毫秒、查询等待 2.770 毫秒。该设置降低抗锯齿质量，仍未达到持续 60 帧。

批次 53 同时指定 `--single-sample --cut-busy 2 --capture-missing`。此诊断配置的 11 个区间共比较 660 次，像素变化速率 53.834 次/秒，区间范围 48.205–56.562 次/秒，显示速率 53.869 次/秒，无未确认显示。GPU 累计反馈 17.241 毫秒/输出，CPU 13.936 毫秒/job，等待 3.690 毫秒/输出。未改分辨率、未生成帧，代价是边缘抗锯齿减弱。批次 52 和 53 均略过锚点前两次输入。没有足够证据把此配置推广为通用默认值。

可把 `packaging/macos/native/GOW3-Metal4-SingleSample.command` 放到本地应用旁并双击，使用批次 53 的单采样和两段排队配置。窗口启动器将缺失程序快照留在应用支持目录。脚本仅作用于本次启动，和默认模式使用同一存档目录。已通过脚本在独立测试目录完成 276 次翻页，并确认单采样开启及截图包含非平坦像素。

### 本地验证结果

在 Apple M2 上使用 macOS SDK 通过 66 项测试和 6 项上游统计工具测试。核对本地六个参考仓库的提交号。对照固定的上游文件，14 个涉及分配器、显示队列、可见性查询、零缓冲和编码器屏障的导入片段逐字节相同。macOS 的队列归属、生命周期和 GNM 适配在这些片段之外。真实 Metal 4 队列用例包含别名、延迟反馈、等候时提前执行、写回与唤醒、映射替换、单次完成、分配器和查询槽位复用、零缓冲扩容及三张显示画面轮换。合成输入覆盖错误和边界条件。打包应用经过签名校验，从启动器运行到第 278 次翻页正常退出，输出 214 截图有非平坦像素。此处验证的是启动及呈现。零缓冲的扩容与跨提交复用通过 GPU 合成测试，批次 50 和 51 未记录空顶点输入命中，不将这两轮的帧率归因于该优化。

### 仍有限制

旧批次 27 曾在测量窗口之后因缺少组合 `7b802920dadafb01` 与 `7b802920c6efae3c` 停止。现有离线索引有程序，但缺当次寄存器快照，不能据此确认此组合已支持。启动器会在遇到缺失布局时将该次记录写入本地 Work 目录供离线处理。普通基准仍需显式指定 `--capture-missing`。不使用替代着色器或跳过出错绘制。

完整 PS4 计算队列、任意 CPU 直接覆盖纹理的失效通知、全部着色器、实体手柄和后续关卡仍须验证。iOS 暂停。

### Mac 完整本体与离线着色器复核（2026-12-23）

这轮只测 Apple M2、macOS、1280×720 的 GNM → Metal 4 原生路径。完整目录做成 49,497,814,400 字节的本地镜像，3,892 个文件。新旧本体的启动文件、libc、Fios2、param.sfo 和 SHELL.WAD 相符。保留旧测试包、首次完整本体基线和原始着色器。镜像、预编译库、相关元数据、按键记录、日志和截图都在仓库外。

- 按 `shader_catalog.py` 的原口径扫描 PS4_LE 下直属的 408 个 WAD，共 23,079,571,472 字节。两份 ORIGINAL 子目录中的 WAD 不在此口径。共 135,996 次记录、97,544 个程序 ID，其中顶点与像素阶段各 48,772 个。与 Handoff 索引逐项比较，新增、缺失、阶段或摘要变化、冲突均为零。索引记录 27,944 种代码摘要。详见本机 `mac-full/full-scan.json`。
- `shaders.img` 中已有离线编译的 `graphics/guest.metallib`，19,061,394 字节，基础清单列出 1,363 项，标记的编译目标为 iphoneos。本机可加载。打包和运行时另有 macOS SDK 编译的原生 Metal 4 补充库，嵌在包内 `play-test` 的 `__TEXT,__g3metal`。二进制的该段与本轮 `native.plist` 逐字节相同，内含 6,256,408 字节的补充库、574 个布局、299 个顶点读取表和 135 个变体映射。
- 1,297 个基础布局与 574 个补充布局有 481 个键重叠，并集为 1,390。这些键对应 904 个程序 ID，其中 895 个直接匹配索引。按阶段和代码摘要可分成 542 组。旧批次 27 缺失的顶点程序有 52 个同阶段同摘要的候选，像素程序没有可匹配候选。缺少当时的寄存器现场，不能据此补出完整变体。索引 ID、函数、布局与运行时管线是不同统计单位。管线还取决于附件、混合、顶点输入和采样状态。本机 `pipeline-manifest-v1.json` 在批次 66 后有 396 条描述，供异步预热使用。更新着色器库会改变缓存身份。全程所需的程序变体及 PSO 仍未穷尽。
- 原生链接审计检查 GNM、队列、Metal 4 编码、屏障、参数表、驻留和双完成路径。离线补充输入用预先捕获的着色器，游戏进程不经过 Vulkan 或 MoltenVK。保持严格浮点和完整像素输出。原版 2× 与可选单采样分别记录。

### 此轮迁移对照

nxnative 对照 `0c679a982d70d043a5d824ca625557f18e237d4c` 的 `dm/gfx/nvn/nvn_mtl.m`，文件对象 `f19bfd6843d5bbd4a2c655b294b784edf5336772`。PS4 Native 对照 `40062a1a9fb4dfa06d14e2a4447f8800ec963181` 的 `pkg/runtime/modules/libSceGnmDriver`。原样导入的切片、作者及许可证在 `packaging/ios/third_party` 下。

| 参考实现 | 接入位置与适配原因 | 证据 |
| --- | --- | --- |
| nxnative `ix_minmax` 17394–17400、`nvn_hmap.h` | `VertexInput.h` 对齐索引原样调用，未对齐保留安全读取。Mac `SurfaceMap.h` 用地址键保存附件并管理强引用。GNM 连续且同源的 G3L2、G3P2、V# 描述符合并读取，保留每条 draw 的现场值 | 索引、替换、失效、跨表和截断测试，批次 57 |
| nxnative `pc_get/pc_put` 1632、1651，`vrange_tab` 分区；PS4 Native `ProcessSurface`、`MakeMacroGeom`、`MicroElementOffset` | `runtime_memory_metal_snapshot` 在映射锁内校验并读。tile 14 矩形沿用 8×8 微块查找表，先校验再输出。批量写回每次最多 256 段，按原次序提交成功前缀。`wroteRuns` 只用覆盖区间筛选候选，再排除空隙，重映射时保守失效 | 单段与分批、跨别名、受保护边界、原算法逐偏移对照，批次 62 |
| PS4 Native `ps4_gnm_draw.mm` 的 `FinalMslStr` 3281–3288 | `supplement.py` 只移除 Mac 离线生成 MSL 的精确 optnone 标记，保留分开舍入的乘加辅助函数、位置一致性和 `-fno-fast-math`。当前缓存中仅一个体积计算程序受到影响 | M2 实机 1,310,720 个合成结果和实际程序在三组合成输入下的 393,216 个半精度分量逐位一致，批次 58–60 |
| nxnative GPU profiler、显示环与 PS4 Native `gnm_raise_submit_thread_qos` 2549–2566 | 诊断按 GNM job 和编码器号标出第一个像素着色器或计算程序。单一标签无法代表整段所有 draw。测量时三张画面各用独立共享缓冲，保留整幅比较和旧回读对照。Mac 提交线程原样调用 QoS 切片，串行回放与 VideoOut 队列用等价属性，`PS4_GNM_CP_QOS=0` 可关闭 | 完整像素和环复用测试，批次 58–61、64 |
| nxnative `pass_split_try`、`pass_split_enough_left` 和有序完成操作 | GNM 的 0x139 可见性事件只由真正的解码器执行。长 pass 切段允许同一代内多次累计计数，保持最终回写次序，不在中段发布结果 | M2 门控测试用 GPU 写入已知计数，验证切段、别名回写、停止提交后的唤醒及回收。真实光栅化另由游戏覆盖，批次 65、66 |
| nxnative `encode_args` 27813 起和 `ub_snap` 27392–27424 | `G3Pass` 分阶段复用 1 KiB 辅助参数和裁剪变换。GNM 无 NVN 脏标记，生成块逐字节相等才复用。小型只读缓冲用原 4,096 槽哈希和 4 KiB 上限，校验地址、长度、填充、编码器代次和锁内实际内容。可写别名、跨区不确定映射回退独立快照。映射锁不能阻止客体直接改写数据，仍依赖原有客体同步契约 | 真实管线反射、缓存碰撞、同址改写、别名、重映射和跨 pass 测试，批次 67–71 |

### 完整本体首战逐轮观测

每轮都从新存档独立启动。完整本体采用 `--credits-movie` 的输入序列。每一轮按首战大 DCB 锚点选取 11 个完整的 60 张区间。以下像素 FPS 包含读取与比较用时，显示 FPS 单独取 drawable 时间戳，生成帧为零。按键随片头和加载时机有偏差，无法保证完全相同的战斗负载。GPU 反馈、CPU 工作与等待会重叠。表中数值只描述实际观测。

批次 54 使用旧测试镜像并开了 CPU 采样，37.409 FPS。55 的完整本体多了一段片头，原脚本未进入首战，没有有效成绩。56 开始才有完整本体基线。单采样基线使用 `--cut-busy 2 --single-sample --capture-missing`，未改动 2× 默认启动配置。

| 批次 | 变更或测试条件 | 像素 FPS | 显示 FPS | GPU ms/输出 | CPU ms/job | 等待 ms/输出 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 56 | 旧程序，完整本体单采样 | 52.074 | 52.026 | 17.593 | 13.917 | 4.107 |
| 57 | 索引与附件表、批读 | 50.965 | 50.954 | 17.924 | 12.465 | 5.742 |
| 58 | 每 20 个 job 采样 | 52.327 | 52.302 | 17.605 | 12.427 | 5.566 |
| 59 | 同采样，离线 MSL 优化和共享回读 | 55.548 | 55.534 | 16.228 | 12.791 | 3.235 |
| 60 | 关闭逐编码器采样 | 54.546 | 54.628 | 16.477 | 12.905 | 2.997 |
| 61 | 同一程序用旧纹理回读 | 54.166 | 54.164 | 16.433 | 12.961 | 3.331 |
| 62 | 映射缓存和分块写回 | 54.447 | 54.463 | 15.735 | 12.153 | 3.658 |
| 63 | 默认双采样 | 50.968 | 50.954 | 18.033 | 12.852 | 4.780 |
| 64 | 单采样，提交和显示调度 | 57.487 | 57.380 | 15.685 | 11.325 | 3.900 |
| 65 | 查询长 pass 分段 | 57.539 | 57.380 | 15.585 | 11.577 | 3.595 |
| 66 | 128 次门槛，采样，结束报错，排除 | 56.370 | 56.320 | 15.701 | 11.599 | 3.895 |
| 67 | 编码器内复用参数和变换 | 57.070 | 57.056 | 15.833 | 11.840 | 3.584 |
| 68 | 同程序，cut-busy 1 | 57.439 | 57.388 | 15.917 | 11.435 | 3.618 |
| 69 | 同程序，cut-busy 0 | 56.562 | 56.486 | 15.304 | 11.181 | 6.129 |
| 70 | 旧布局筛选的快照表，首战未命中 | 57.469 | 57.380 | 15.638 | 11.574 | 3.758 |
| 71 | 按只读绑定筛选快照 | 57.249 | 57.221 | 15.684 | 11.778 | 3.635 |
| 72 | 签名包，单采样 | 58.004 | 58.062 | 15.645 | 11.340 | 3.815 |
| 73 | 签名包，默认双采样 | 51.606 | 51.619 | 17.929 | 12.165 | 5.016 |
| 74 | 签名包，单采样复测 | 55.981 | 55.921 | 15.984 | 11.964 | 3.381 |

批次 58 和 59 各取 job 3840 到 4440 中的 31 个 GPU 样本，按编号匹配 `ambient-groups` 的计算程序。体积计算耗时中位数从 1.391 ms 变为 0.174 ms。60 与 61 使用相同程序，逐帧比较耗时从旧路径的 1.467 ms 降到 0.179 ms，日常交互没有这项整幅比较。60 和 62 在首战前结束于 3420、3480、3540 的三个区间分别约为 34、18、21 FPS 和 60、58、57 FPS。首战本身的平均值见表。

批次 66 在末尾截图之后记录了 `GNM worker stopped: GNM WAIT_REG_MEM`。日志没有超时地址。等待函数在客体要求退出、输入不合法或映射丢失时也会返回失败。该次保留原始失败状态，不能从退出码 0 推导出测试已通过。71 在 3840–4440 的 11 组日志中平均每个 job 复用 1,228 份小缓冲快照，避免约 0.46 MiB 的复制。这些命中尚未带来可确认的平均帧率改善。

使用 `tests/mac_battle.py run` 复测完整本体时须加 `--credits-movie`。脚本把各批次结果写到外部 `battle*/summary.json`，更新 `mac-battle-ledger.md`。独立刷新可执行 `python3.12 -B tools/mac_battle_ledger.py --root "$GOW3_BATTLE_ROOT"`。速览保留失败与诊断轮次，自动差值只选条件、统计窗口和实际输入一致的普通完整记录。旧数据缺失的条件不可追补。

### 完整本体本地签名包验证

Mac 运行时源版本为 `cda590f`，包内程序签名后的 SHA-256 为 `a015f727d10d95f00820052f4d641bf7107a2cf55ddaac021dc4f17bae76d780`。打包器在同一 APFS 卷上优先克隆镜像，跨卷回落常规复制。首次启动检查超过原 30 秒观察窗口，复测时约 7 分钟后正常加载和显示，第 221 张输出有实际明暗变化，第 277 次翻页后按测试信号正常退出。单采样启动脚本也单独从隔离主目录启动，确认启用兼容模式，第 215 张输出可见，第 271 次翻页后正常退出。性能复测使用包内程序、镜像、资源和独立存档。签名、原生图形路径、嵌入着色器逐字节核对均通过。自动测试 88 项及上游 profiler 测试 6 项通过。

72 的 60 张区间均值为 51.965–60.009 FPS，显示回调确认 660 张，未确认 0 张。73 的 60 张区间均值为 48.173–55.096 FPS，显示回调确认 660 张，未确认 0 张。74 的 60 张区间均值为 46.632–59.915 FPS，显示回调确认 659 张，未确认 0 张。三轮各进行了 660 次相邻整幅像素比较，全部发生变化，未生成帧，GPU 时间样本无缺失。输入未与参考运行逐帧对齐。72 和 74 的单采样测量各有 660 张。按总时间合并约为 56.975 FPS。与相同启动设置的完整本体基线 56 相比，像素 FPS 观测差值为 +4.901（+9.4%）。这组结果仍未达到持续 60 FPS。

在第 71 轮，结束于 4020 的区间平均 50.852 FPS，同期 GPU 命令反馈为 17.80 ms/输出、线程 CPU 为 12.59 ms/job、谓词等待为 4.53 ms/输出。第 74 轮同一个区间为 46.632 FPS，GPU 反馈 18.38 ms/输出，CPU 11.96 ms/job，谓词等待 3.49 ms/输出。GPU 反馈已超过 60 FPS 所需的 16.67 ms 帧预算。三项时间有重叠。后续可按同一区间对齐 GPU 采样与命令队列空隙，避免将首战前的加载收益计入实战。


<a id="mac-local-test"></a>
## Mac 本地测试包与复测

需要逐通道追踪时，见[首战渲染依赖图](metal-frame-graph.md)。用 `--frame-graph` 关联绘制、附件、GPU 计时和 VideoOut 完成记录。

下列命令在仓库根目录运行，适用于已有 ARM64 构建缓存、离线着色器与测试镜像的工作目录。工具链清单中的 preparation_recipe 决定了当前的 AOT 配置目录。使用 `macosx` SDK。只有构建脚本的历史目录名含有 ios。

先设置 `WORK` 为包含 toolchain、profiles 和 play-checks 的目录，`TN` 为 touchnx 检出，`DEP` 为包含 ff-macosx 的依赖目录，`IN` 为本地镜像目录。将已有的着色器缓存路径用冒号连接到 `GOW3_IOS_SHADER_CACHE` 并导出这些变量。输出应用和测试报告都放在仓库外。

```sh
PYTHONPATH=packaging/ios python3.12 -B - <<'PY'
import json, os
from pathlib import Path
import aot, play
work = Path(os.environ["WORK"])
aot.configure(work)
resources = work / "toolchain"
recipe = json.loads((resources / "build-manifest.json").read_text())["preparation_recipe"]
profile = work / "profiles" / recipe / "1280x720-60"
print(play.link("macosx", resources, profile, work, Path(os.environ["TN"]),
                3, Path(os.environ["DEP"]), Path(os.environ["IN"]) / "shaders.img"))
PY
APP="$WORK/../GOW3-Metal4.app"
python3.12 -B packaging/macos/native/metal4_app.py \
  --play-test "$WORK/macosx/play-test" --bundle "$WORK/play-checks/Game" \
  --rom "$IN/rom-part.img" --shaders "$IN/shaders.img" --output "$APP"
codesign --verify --strict --deep "$APP"
install -m 755 packaging/macos/native/GOW3-Metal4-SingleSample.command "$(dirname "$APP")/"
```

脚本对本地测试包做 ad hoc 签名，目标路径已有同名应用时退出并保留原文件。应用包含私人游戏数据，只在本机使用。通过启动器进入交互窗口，运行目录和存档分别在 `~/Library/Application Support/GOW3-Metal4/Work`、`User`。方向键是十字键，WASD 是左摇杆，数字小键盘 8、2、4、6 是右摇杆。I、J、K、L 分别对应三角、方块、叉和圆，空格也可按叉。Q/E、U/O、Z/X 分别是左右 1、2、3 键。回车或 Esc 打开选项，Tab 对应触摸板，Command-W 关闭窗口。

以下基准使用应用内的同一个游戏程序，自动发送一组输入，工作目录及测试存档独立于交互存档。使用尚不存在的 `RUN` 目录。运行期间避免同时编译或执行其他 GPU 测试。

```sh
RES="$APP/Contents/Resources"
RUN="$WORK/../battle-$(date +%Y%m%d-%H%M%S)"
python3.12 -B tests/mac_battle.py run \
  --binary "$APP/Contents/MacOS/play-test" --rom "$RES/rom.img" \
  --shaders "$RES/shaders.img" --pair "$RES/Game/Pair.plist" --bundle "$RES/Game" \
  --run-dir "$RUN" --frame-tolerance 4 --capture-end --window --timeout 400
```

在 `summary.json` 中分别查看 `run_ok`、`reference_inputs_exact`、`pixel_check.different_outputs_per_second` 和 `display.presented_per_second`。还要核实比较次数、未确认显示的次数、CPU、GPU 和等待时间。若要分解 GPU 时间，可另跑 `--gpu-every 20`。如需补录缺失程序的寄存器状态，另加 `--capture-missing`。日志、截图、离线程序、寄存器文件、测试存档和应用均不得加入版本库。

### 完整本体 battle75–82 补充记录

以下仍为 Mac Apple M2、1280×720、完整本体片头和单采样的独立诊断运行，`cut-busy=2`。每次首战锚点都是 3101，统计窗口为 3761–4481，其中 11 个完整的 60 输出区间以 3840、3900、…、4440 结束。数据来自本机 `$GOW3_BATTLE_ROOT/battle75/` 至 `battle82/` 的 `summary.json` 和 `play.log`，不将日志或游戏数据加入版本库。各次都有 660/660 次相邻全画面像素比较发生变化。这只表示相邻输出不同，不能证明每张都不同于所有更早的画面，也不等于游戏绘制帧率。显示数按实际非零 `presentedTime` 统计，可重复显示同一画面。每轮确认 659–661 次，未确认均为 0。回读与比较开销包含在运行中。

| 批次 | 程序 SHA-256 前 12 位与条件 | 平均相邻变化画面/秒 | 实际显示/秒 | 最慢 60 输出/秒 | GPU ms/输出 | 等待 ms/输出 | 观测 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 75 | `a015f727d10d`，签名包基线，GPU 编码器每 10 次采样 | 56.772 | 56.729 | 50.18 | 15.942 | 3.663 | 签名包诊断基线 |
| 76 | `9111e0b8ba20`，后处理上传 arena 与参数表复用，不采样编码器 | 57.087 | 57.052 | 51.28 | 15.778 | 3.432 | 单次观测 |
| 77 | `a001d46973b2`，查询未完成且无活动 pass 时提前提交已封存前缀 | 55.280 | 55.307 | 49.34 | 16.035 | 3.341 | 强制查询前提交试验，已撤回 |
| 78 | `fa23db8c4244`，查询前强制结束当前 pass 并提交 | 53.927 | 53.934 | 48.17 | 16.055 | 5.435 | 强制查询前提交试验，已撤回 |
| 79 | `c48e6c36f2b6`，撤回强制提交，记录深度、模板及前瞻 | 57.486 | 57.384 | 51.02 | 15.629 | 3.804 | 诊断寄存器及投影附件 |
| 80 | `6c5ba2b50b27`，前瞻识别精确 `0x138` 缓存标记，不采样编码器 | 57.133 | 57.052 | 48.87 | 15.829 | 3.763 | 末尾可能有链接重叠，见下 |
| 81 | `78930d94eb59`，安全条件下只绑定模板面 | 57.607 | 57.635 | 51.49 | 15.655 | 3.785 | 诊断中有合成单测重叠，见下 |
| 82 | `b085ad5daf3f`，队列已有一段时预发下一段 | 57.000 | 56.970 | 50.00 | 15.944 | 4.048 | 放宽 idle-only 长 pass 试验，已撤回 |

最慢列取 11 行 `Host frame … Metal output` 中的最低值，八轮均为以 4020 结束的区间。它是输出速率，不是显示速率。除 76、80 外均每 10 个提交采集一次 GPU 编码器时间。表内 GPU 反馈与 worker 等待是另行汇总的每输出均值，二者和 CPU 工作可能重叠，不能相加估算帧时。各次汇总的窗口完整、`run_ok=true`、退出码为 0。这些只是单次诊断。80 最后约 1 秒可能与下一次链接重叠，81 诊断期间有一次合成单测重叠。输入和负载也非逐次严格一致。**上述数据均非最终验收，也不证明任何改动的性能收益。**

79 的 `G3 plane` 日志共有 72 条记录，均为 `render=00000000`、`override=00000000`、`pending=0`、`count=4`、`mask=1`、`color=1280x720`。其中 `control=00200299` 10 条、`002002b9` 27 条，三项 `stencil` 均为 `00000000 01005f00 01005f00`。`control=00400499` 7 条、`004004b9` 28 条，三项 `stencil` 均为 `00000000 01005f5f 01005f5f`。这些是有限日志记录，不代表全部 draw 的状态。

按各自日志中相同的首个片元程序标签及编码器编号匹配，取 3840–4440 每 10 次提交的 61 组，每组均有 6 个 1280×720、单 draw 投影 pass，即每轮 366 个。第 79 轮 的 `depth=1, loads=2` 为 366/366，81 的 `depth=0, loads=1` 为 366/366。单 pass 耗时中位数分别为 144.95 和 147.40 微秒。每组 6 个 pass 的耗时和的中位数分别为 804.6 和 812.8 微秒。两轮工作负载和测量条件并非严格相同，编码器耗时也可能包含等待。这些数只证明日志里的附件标记发生变化，**不声称减轻了实际带宽或带来收益**。

迁移与测试来源按功能区分。后续提交号用于标识代码收录，不反推每轮二进制与某个提交完全一致。

- 75 所用签名包的运行时代码来自 `cda590f`。`b3921b7` 是记录到 74 的文档提交。76–82 使用各自本地可执行文件，表中哈希用于区分。后处理参数、前瞻、深度模板平面及相关测试后来收录于 `d08e5fb`，不代表每个试验二进制都与该提交相同。
- `PostArguments.h` 和 `Screen.m` 的后处理参数参考公开 nxnative `0c679a9` 的 `dm/gfx/nvn/nvn_mtl.m` 第 1548–1552、3771、16156–16173、16328 行，使用每队列上传 arena 与参数表，目的是减少后处理的短命分配。原 arena 接入提交为 `0a1c287`。`tests/ios_timeline.m` 和 `tests/test_ios_timeline.py` 有真实 Metal 4 分阶段参数、在途提交和失败边界用例。
- `PassLookahead.h` 的 PM4 前瞻沿用 nxnative 的 `pass_split_enough_left` 思路，之前的查询顺序适配在 `7c1583c`。本次只让前瞻越过 `Submit.c` 已识别的精确 `0x138/0x7fc00/0` 标记，实际解码和屏障仍照常执行。`tests/ios_timeline.m` 覆盖精确值、变体及包长度回退。
- `PassPlanner.h` 和 `Geometry.inc` 的深度与模板面处理参考项目内 `gpu/shadps4/video_core/renderer_vulkan/vk_depth_stencil_state.h` 所注明的 cuesta4/shadPS4 `eccbeae3`，以及 nxnative `pass_load.inc`、`pass_store.inc`。这里是固定功能状态判断的 Metal 4 适配，不引入 Vulkan 路径。仅在确认深度不参与测试、写入、受支持的 bounds 或维护且没有待清除时省去深度附件，以保留模板操作。`tests/metal4_planes.m`、`tests/test_metal4_planes.py` 的合成用例对照颜色、深度和模板，并检查保守回退。其来源先例为 `tests/test_stencil_plane.mm`、`tests/test_depth_stencil_state.cpp`。合成用例不能代替游戏画面验收。
- 统计工具为 `tests/mac_battle.py`、`tools/mac_battle_ledger.py` 和相应离线测试。第 75–82 轮的初次归档另有 25 项离线测试通过。当前签名程序及 GPU 验证见下方各批次。

### 完整本体 battle83–88 补充记录

沿用上一节的 Mac M2、1280×720、单采样与 11 个完整区间口径。83、85–88 的首战锚点为 3101，84 为 3111。11 个区间均以 3840、3900、…、4440 结束。原始记录在本机 `$GOW3_BATTLE_ROOT/battle83/` 至 `battle88/` 的 `summary.json`、`play.log`。每次均为 660/660 次相邻画面变化，实际显示确认 659–660 次、未确认 0 次。这是单次诊断，不保证相同负载或最终验收。

| 批次 | 程序 SHA-256 前 12 位及变更 | 相邻变化画面/秒 | 实际显示/秒 | 最慢 60 输出/秒 | GPU ms/输出 | 等待 ms/输出 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 83 | `4243dfa7ffa2`，恢复 idle-only，采集裁剪状态 | 57.063 | 57.056 | 50.11 | 15.444 | 3.606 |
| 84 | `39f9f6972996`，启用提前深度变体和独立信号通知 | 54.608 | 54.530 | 44.39 | 15.879 | 3.065 |
| 85 | `39f9f6972996`，相同程序关闭提前深度变体 | 57.130 | 57.135 | 50.71 | 15.570 | 3.905 |
| 86 | `0b3bcea2cf43`，常规片元程序、独立信号及 scanout 计时 | 57.672 | 57.723 | 52.93 | 15.768 | 3.607 |
| 87 | `c1ee8aea5583`，提前复制，按原目标节拍发布 | 57.628 | 57.635 | 51.75 | 15.775 | 3.577 |
| 88 | `ae535bc49c8d`，显示环按槽复用绑定资源 | 57.149 | 57.139 | 50.72 | 16.097 | 3.203 |

最慢区间分别以 4380、4260、4020、4020、4020、4020 结束。GPU 反馈与 worker 等待可能重叠。83 的编码器每 60 个提交采样，84–85 每 10 个，86–88 不采样编码器。scanout 计时独立于该采样。六次 `run_ok=true`，不表示已完成画面或性能验收。

83 的 `[gnm-sc]` 每行按顺序记录 screen 的 tl/br、window 的 offset/tl/br、generic 的 tl/br、mode、vport 的 tl/br、depth control 和 shader control，另有作业、编码器、程序标识与绘制信息。F3900、4020、4140、4260、4380 共 9,944 条记录。screen tl 均为 0。screen br 为 `02d00500` 的 4,853 条、`01680280` 的 2,383 条，其他 2,708 条。window offset 与 window/generic/vport 的 tl/br 均为 0，mode 2 为 5,468 条、mode 3 为 4,476 条。depth control 有 10 种，最多的 `7007b7`、`36`、`22` 分别为 4,965、1,939、1,702 条。shader control `10` 为 8,604 条、`50` 为 1,340 条。额外框现场未初始化，因此保留 screen 裁剪。此采样不代表其他场景的全部寄存器状态。

84 与 85 的完整程序 SHA 相同。84 日志有 41 个不同 early PSO 程序标识、47 条创建记录，85 关闭该路径后无此记录。窗口内平均 draw 分别为 2,037.209 和 1,918.700 次/输出，负载不同且整体收益未证实，提前深度试验已移除。这些数字不能证明帧率差由它造成。

86–88 的 scanout 日志按结束于 3840–4440 的 11 组统计，每组均有 60 个样本。`queued / GPU / wakeup` 三项的每组均值再取平均，分别为 **0.954 / 0.137 / 0.164 ms**、**0.833 / 0.129 / 0.164 ms**、**0.864 / 0.152 / 0.163 ms**。这里依次是提交到 GPU 开始、GPU 开始到结束、GPU 结束到 CPU 等待返回的时间，可与其他工作重叠，不能直接相加为帧耗时或作为优化收益。

#### 调度与信号的验证边界

- 独立 signal 通知在 `Timeline.m::notifyOnSignal` 和 `MetalReplay.m` 中接入，借鉴本地 nxnative `ae275e9` 中 `nvn_mtl.m` 的 `post_complete`（1784 行）和 `post_early`（1852 行）的前缀领取规则。公开版本 `0c679a9` 的对应函数起始行为 5942 和 6102。异步 listener 是本项目新增。已有 `tests/ios_timeline.m` 双门控和 `tests/test_ios_timeline.py::test_real_metal4_double_gate` 的 M2 合成证据显示，GPU 第一代已完成时 feedback 可被后续 gate 延迟。控制组在 gate 未放开时超时。signal 只能证明先前 GPU 工作结束，不能证明稍后反馈没有错误。若错误迟到，已发布的 guest 写入无法撤销，真实 GPU 错误下的发布安全尚未验证。
- `Bootstrap.c` 的 `scanout_frame` 使用原样导入的 nxnative `nvn_pace.h`，导入提交为 `0945a08`。Mac 可先复制并在目标时刻后发布。`PresentRing.h` 适配公开 nxnative `0c679a9` 的 `present_queue.inc`（原文件 1466–1467、1469–1478）和 `present_copy.inc`（39313–39368），切片提交为 `a7a1178`，保留三槽及 GPU 事件顺序。88 在槽内复用视图、参数表、常量缓冲和驻留集合。信号、节拍及槽资源适配后来收录于 `d08e5fb`，历史观测不等同该提交的完整验收。

### 完整本体 battle89–97 补充记录

沿用 Mac M2、1280×720、完整片头和 `cut-busy=2` 的独立运行。89、92–97 的首战锚点为 3101，90 为 3117，91 为 3111。各轮取结束于 3840 至 4440 的 11 个完整区间，均有 660 次相邻完整画面比较且全部发生变化。另按回调时间分桶确认显示 657–660 次，未确认均为零。所有运行的 `run_ok` 和窗口完整标志均为 true，GPU 反馈没有缺失样本。输入并非逐帧一致，输出速率、像素变化和实际显示有不同含义，回读比较开销包含在运行中。GPU 列为命令反馈累计时间除以输出数，等待和 GPU 工作可能重叠，不能简单相加。

| 批次 | 程序 SHA 前 12 位和条件 | 相邻变化画面/秒 | 显示/秒 | 最慢 60 输出/秒 | GPU ms/输出 | 等待 ms/输出 | staged MiB/输出 | 折叠清除/输出 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 89 | `cc515c67b1e3`，64 KiB 快照，单采样 | 58.149 | 57.968 | 51.60 | 15.619 | 3.838 | 2.9 | 0.0 |
| 90 | `5dc504b930ba`，签名薄包，单采样 | 58.028 | 57.974 | 51.37 | 15.391 | 4.326 | 2.9 | 0.0 |
| 91 | `5dc504b930ba`，同程序，2× | 49.788 | 49.799 | 37.80 | 17.846 | 4.791 | 3.1 | 0.0 |
| 92 | `5dc504b930ba`，单采样复测 | 55.299 | 55.301 | 41.83 | 16.104 | 4.217 | 2.9 | 0.0 |
| 93 | `f25486800cd1`，深度清除合并诊断，单采样 | 58.547 | 58.487 | 52.64 | 15.234 | 3.759 | 2.9 | 6.0 |
| 94 | `b16d1f68e127`，清除合并版，单采样 | 58.684 | 58.574 | 54.59 | 14.987 | 4.897 | 2.9 | 6.0 |
| 95 | `b16d1f68e127`，同程序，2× | 51.555 | 51.619 | 47.99 | 17.762 | 4.599 | 2.9 | 6.0 |
| 96 | `b16d1f68e127`，单采样复测 | 58.117 | 58.059 | 53.37 | 15.348 | 4.363 | 2.8 | 6.0 |
| 97 | `b16d1f68e127`，单采样，GPU 编码器抽样 | 57.954 | 57.889 | 52.49 | 15.585 | 3.798 | 2.9 | 6.0 |

最慢值来自各轮 11 条 `Host frame` 的 Metal 输出速率，不能当成显示速率。staged 和折叠数是 `Metal 4 replay` 及紧随其后的 `Metal 4 geometry` 中 11 组已四舍五入数值的平均。88 的同口径 staged 约为 23.8 MiB/输出，89 为 2.9 MiB/输出。89–92 的折叠日志均打印 0.0，93–97 的 11 组平均约为 6.0。staged 不等于实际显存带宽，打印的零也不证明精确为零。90 与 92 可作为同程序单采样对照，91 是同程序 2× 对照。94 与 96 是新版单采样重复运行，95 是新版 2× 对照。93 和 97 每 10 个 GNM job 抽样 GPU 编码器，其余轮次没有这项抽样。全部轮次仍启用了缺失程序采集诊断，输入、负载与抽样不同，以上变化均不能单独归因于某个优化。

分段统计取首战窗口内采样到的相邻编码器。1280×720 的首个纯深度段至少包含 128 次绘制。81、93、97 的首深度段后间隔中位数分别为 0.803、0.786、0.740 ms，对应 60、56、60 个样本。后续相邻段的中位数分别为 0.039、0.042、0.040 ms，对应 321、364、335 个样本。这些只是主回放队列的时间戳间隔，其他 GPU 队列仍可能工作。81 有前述合成测试重叠，不能直接归因比较。

`mac-gpu-budget-81.json`、`mac-gpu-budget-93.json` 和 `mac-gpu-budget-97.json` 各分析 3840–4440 内的 61 个采样 job，其中 3970–4020 为 6 个聚焦样本。该组有有效时间戳的编码器分别为 378/420、379/385、378/384。平均首尾跨度为 18.900、17.878、18.507 ms，已采样编码器之间的未覆盖间隔为 3.256、3.831、3.540 ms，其中跨段间隔为 1.496、2.432、1.937 ms。未覆盖可能包含缺失时间戳、其他队列、VideoOut 或调度，不能当成 GPU 空闲，更不能把三轮差值直接归因于清除合并。

64 KiB 只读快照、信号和显示资源适配已收录于 `d08e5fb`。前文 67–71 批次的 4 KiB 是当时的旧上限。相邻完整包资源的薄包打包支持收录于 `f51da18`。纯深度附件的清除合并和 GPU 区间工具收录于 `e095ae8`。版本关系只说明源码收录，表中哈希才标识各次运行的程序。当前归档的 `GOW3-Metal4-b90.app` 和 `GOW3-Metal4-Optimized.app` 均为 ARM64 ad hoc 签名薄包，分别与 90–92、94–97 的程序哈希一致。两包的 `codesign --verify --strict --deep` 均通过。薄包使用同目录完整应用中的资源，薄包验签本身不验证这些外部资源，也不代表游戏或帧率验收。

### 完整本体 battle98–106 的独立 Metal 编码线程

[nxnative 优化覆盖表](mac-nxnative-coverage.md) 逐项列出已用、部分接入和未接入的机制。提交 `67f5900` 引入 [MetalRecord.h](../packaging/ios/MetalRecord.h)。固定上游 `0c679a9` 的 `nvn_rec.h` 有八个片段经逐字节比对。状态设置、写参数表、渲染、计算、拷贝、屏障与时间戳按照原始记录顺序执行。原 PM4 工作流负责从客体读取输入，保留分段、最终提交、反馈和信号的顺序。每次提交前的 `rec_drain` 等待 Metal 操作编码完成。多 command buffer 合批仍未迁移。

Apple M2，macOS 27.2，ARM64，完整本体、1280×720 窗口、原生 Metal 4。每轮选择 11 个完整区间，每个区间比较 60 张相邻输出。下表的帧率为每秒像素变化数，最低为最慢区间平均，显示栏来自 drawable 时间戳。数值包含测试开销。PM4 栏是原工作线程每个提交的 CPU 毫秒，独立编码、等待编码及 GPU 反馈均按每张输出计毫秒。时间可以重叠。没有统计数据的项用空线标出。

| 批次 | 条件 | 变化 FPS | 最低 | 显示 FPS | PM4 | 独立编码 | 等待编码 | GPU 反馈 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 98 | 单采样，开启线程并每 10 次提交采样 | 57.595 | 50.138 | 57.551 | 10.467 | 0.891 | 0.535 | 15.540 |
| 99 | 单采样，关闭线程 | 57.766 | 51.902 | 57.723 | 11.105 | — | — | 15.512 |
| 100 | 单采样，开启线程 | 57.701 | 51.389 | 57.719 | 10.298 | 0.878 | 0.513 | 15.465 |
| 101 | 初版签名，单采样 | 57.814 | 52.676 | 57.804 | 10.270 | 0.877 | 0.528 | 15.530 |
| 102 | 初版签名，2× | 51.436 | 46.480 | 51.495 | 10.947 | 0.958 | 0.557 | 17.855 |
| 103 | 初版签名，单采样复测 | 57.937 | 54.029 | 57.889 | 10.072 | 0.864 | 0.505 | 15.622 |
| 104 | 分段修正版，单采样 | 58.053 | 51.892 | 58.059 | 10.170 | 0.871 | 0.511 | 15.597 |
| 105 | 分段修正版，2× | 51.260 | 44.384 | 51.284 | 11.391 | 0.970 | 0.495 | 17.794 |
| 106 | 分段修正版，单采样复测 | 57.832 | 53.440 | 57.807 | 10.393 | 0.858 | 0.502 | 15.530 |

- 98–100 对应初次接入的同一程序 `4d3debd9a5df`（前 12 位）。第 99、100 轮在同一程序上设置 `--encode-thread 0` 和 `--encode-thread 1`。工作线程 CPU 减少 0.807 ms/提交，开启后平均每张画面记录 18,078 次调用、排空 6.84 次。变化 FPS 相差 −0.065。两轮分别为 1,895 和 1,933 次绘制/输出，仅此对照不能判定性能收益或退步。
- 101–103 的签名程序为 `e85fd166d880`，保留在 `GOW3-Metal4-b101.app`。旧代理在实际切段时沿用原对象。104–106 的 `GOW3-Metal4-Parallel.app` 使用 `bec2689db4c8`，切换真实 buffer 时同时切换代理，繁忙跳过切段时保留原对象。105 沿用应用分段默认值，其余八轮与单采样脚本一样设置 `cut-busy=2`。102 与 105 的条件不同。
- 这九轮均未启用生成帧，每轮 660/660 张相邻输出变化。每轮均跳过 1 次输入，输入容差为 4 帧。最终三轮跳过的均为首战锚点前 6 帧的前奏输入。战斗场景和绘制负载随输入时机变化，不能将各轮差值认定为单一改动的效果。
- 最终两轮单采样合计 1,320 张，按总用时计算为 **57.942 FPS**，最慢连续 60 张平均 **51.892 FPS**。默认 2× 为 51.260 FPS，最慢连续 60 张平均 44.384 FPS。结论仅限开场首战，没有达到稳定 60 FPS。

#### 验证范围

[测试](../tests/test_mac_record.py) 开启 Metal API 验证，在两条独立队列交错改写参数表和渲染附件，每条队列执行 64 次绘制、2,053 次计算派发，另做整纹理复制。覆盖 2,048 条记录边界、真实分段与繁忙时跳过、GPU 门控、完成动作只发布一次。开关编码线程的两次输出分别与预期数据核对，1,057,280 字节逐字节一致。两种模式的游戏画面没有做跨场景逐像素等价断言。

[按编码器归类的工具](../tools/mac_gpu_budget.py) 复用上游 `gpuprof.py`。示例为 `python3.12 -B tools/mac_gpu_budget.py "$BASE/battle98/play.log" --jobs 3840 4440 --focus 3970 4020`。第 98 轮关注区间有 6 个 job，384 个编码器中 378 个有时间戳。时间戳跨度均值 19.266 ms，相邻提交之间未覆盖的间隔均值 1.326 ms。第 97 轮对应 18.507 ms、1.937 ms。大批量 720p 彩色和深度绘制的平均编码器时间由 3.522 变为 4.344 ms。调度间隔和绘制工作量是两项独立观测。这些采样不能证明空段全部可回收，不能把时间戳跨度当成显示帧时长。

最终工作树在 M2 上执行 101 项本项目测试和 6 项随上游导入的 GPU 分析器测试，全部通过。两种本地启动方式均在独立用户目录中确认有实际窗口显示和非单色输出。三个最终首战窗口的显示确认数分别为 659、660、660，统计区间内未确认回调均为零。相邻像素比较和窗口回调属于不同时间线。

第 104 轮结束于 4020 的慢区间为 51.892 FPS，GPU 反馈 17.58 ms/输出，遮挡谓词等待 5.22 ms/输出。第 105 轮同位置为 44.384 FPS，GPU 反馈 19.37 ms/输出。继续分析时优先对齐这段的 720p 几何绘制、产生遮挡结果的提交及其消费者，保留物理别名检查和跨编码器可见性规则。

### Mac 原生 Metal 4 分段异步提交与同代合批（第 107–112 轮）

在 [nxnative 源码对照](../packaging/ios/third_party/nxnative/README.md) 中记录上游提交和行段。按原文件字节核对了 23 个记录及提交切片。保留单生产者，移植原有空闲排空、持有与提交、进度事件和通知。GNM 的适配在 [MetalBatches.h](../packaging/ios/MetalBatches.h)、[MetalRecord.h](../packaging/ios/MetalRecord.h) 与 [MetalReplay.m](../packaging/ios/MetalReplay.m)。

- 中途切段后立即发布记录。独立线程结束当前缓冲区、提交并开始下一段。驻留集修改和真实提交共用互斥锁。复制和代际末尾必须提交。末尾通知只确认工作已入队，之后才发时间线信号。资源回收和客体完成动作仍依赖 GPU。
- 同一代内可合并无独立完成动作的段。每次实际提交只使用一份反馈。默认避免繁忙时继续拆段。首战对照用 `--encode-thread 1 --sub-merge 1` 启用繁忙拆段与持有。未放宽 GNM 可见性和遮挡查询顺序。
- M2 完整本体 1280×720，锚点 3101，连续 11 组各 60 张输出，均有相邻像素变化，无生成帧。每轮前奏均跳过 1 条输入，未实现逐输入复现。除 111 外均为单采样。显示回调另计。下表耗时单位为 ms/输出。

| 轮 | 版本 | 像素变化 FPS | 最慢 60 张 FPS | 显示 FPS | 实际提交/输出 | 等编码 | GPU 反馈 |
|---|---|---:|---:|---:|---:|---:|---:|
| 107 | 原型，繁忙拆段合批 | 56.434 | 48.329 | 56.400 | 9.047 | 0.403 | 15.472 |
| 108 | 原型，原线程提交 | 57.482 | 50.131 | 57.471 | 6.855 | 0.544 | 15.383 |
| 109 | 异步提交 | 57.422 | 51.047 | 57.471 | 7.000 | 0.422 | 15.620 |
| 110 | 异步提交，繁忙拆段合批 | 57.810 | 51.116 | 57.719 | 8.720 | 0.354 | 15.219 |
| 111 | 异步提交，2× | 51.811 | 47.059 | 51.822 | 5.073 | 0.436 | 17.758 |
| 112 | 异步提交 | 57.877 | 53.501 | 57.892 | 6.655 | 0.385 | 15.690 |

107、108 同一原型 `80cdc0bc0842` 同时改变了提交线程与分段策略。107 每张画面 12.285 段，实际提交取合批计数。109–112 同一签名版 `20114dddf0e7` 已统一使用编码线程提交。110 的 12.185 段合并成约 8.72 次实际提交。合批节省量是相对该轮逐段提交的差值。额外切段反而使实际提交多于 109、112。合批计数和回放计数按不同显示精度分别汇总。

第 109、112 轮单采样为 57.42 和 57.88 FPS。按 1,320 张画面的总时间合并为 57.65 FPS，最慢的连续 60 张为 51.05 FPS。第 111 轮 2× 抗锯齿平均 51.81 FPS，最慢区间为 47.06 FPS。上一版单采样 57.94 FPS，2× 为 51.26 FPS。两组数据无法证明整体加速。保留两版程序。

#### 结束于 4020 的同位置窗口

| 轮 | 像素变化 FPS | ms/输出 | GPU 反馈 ms | 等遮挡结果 ms | 等编码 ms |
|---|---:|---:|---:|---:|---:|
| 109 | 51.047 | 19.59 | 17.84 | 5.99 | 0.387 |
| 112 | 53.501 | 18.69 | 17.36 | 5.92 | 0.365 |

60 FPS 预算为每张 16.67 ms。遮挡结果等待与 GPU 执行存在重叠。优先核对重绘制和产生遮挡结果到消费之间的依赖链。仅消除等待编码的时间也不足以填补慢段差距。

#### 验证结果

M2 上 104 项项目测试以及 6 项上游性能分析器测试通过。另开 Metal API 验证运行 [双队列测试](../tests/mac_record.m)，编码与合批开关四种组合均按预期执行。每队列 64 次绘制、2,053 次计算派发及纹理复制，四份 1,057,280 字节的测试输出逐字节一致。门控期间检查最后一段在无后续提交时仍入队，客体通知不提前，开门后只完成一次。游戏各次实跑只比较本轮相邻帧。

签名版 `GOW3-Metal4-Submit.app` 和单采样脚本分别以独立用户目录启动，窗口有呈现回调并取得非单色采样。程序依赖相邻完整本体。验证限于 Mac 首战与专项测试。

## Mac-only texture usage, 2026-12-23

The optional Mac texture-usage experiment uses the pinned nxnative format-pair
helper and a GNM-specific guarded, ordered private-storage rename. The iPhone
build continues its original texture-use and fallback behavior. See
[the experiment and its results](mac-metal4-texture-usage.md) for supported
formats, tested alias/retirement semantics, and unmatched game-run limitations.
