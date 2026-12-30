# 战神 III · Mac 和 iPhone 共用一套原生 Metal 4 渲染核心

2026-12-24 · 给实现者的执行计划 · CUSA01740 · Mac mini M2 与 iPhone Air

**交付目标**　以后修一次 GNM 提交、资源管理、绘制或显示逻辑，两个产品都得到同一份实现。平台只提供系统服务、设备能力与资源额度。先完成统一和正确性验证，再按时间线优化。保持 1280×720、客体 2× MSAA、原有浮点语义与完整画面。iPhone Air 首战目标为稳定 30 个新绘制帧/秒，Mac mini M2 继续争取 60。两项分别验收。

**从哪里开始**　在 `gow3-macos-arm64` 最新主线的独立工作树实施。第一批先锁定构建输入，修通跨端批量写回测试，接上同口径计时与实际提交处的前后台保护。随后按下表迁移全部通用路径。每批都构建两端，能接真机就跑短回归。不要等某项被证明是当前瓶颈再迁移。

## 1. 范围与决定

这里的 Mac 指 `packaging/ios/play.py` 构建的原生 `play-test` 和引用它的 Metal 4 应用。iPhone 指同入口的 `play-linked`。传统 Mac 社区版不参与这次合并。保留 GNM/PM4 直通原生 Metal 4、ARM64 AOT、离线着色器转换与现有 Metal 4 链接审计。禁止 Vulkan、MoltenVK、Metal 3 回退。遇到不支持的命令、格式或 shader，记录并停止对应执行，不跳过绘制。

| 统一后的归属 | 具体内容 |
|---|---|
| 两端编入且默认使用同一实现 | PM4、寄存器、物理映射与别名、快照、纹理、着色器选择、PSO、绘制状态、Pass、录制与回放、提交、同步、写回、VideoOut 交接、节奏、帧统计 |
| 同一实现接受不同参数 | 可用内存及压力、缓存和在途字节预算、设备能力、输出尺寸、刷新周期、系统支持的计数器。每项记录来源、实际值及原因 |
| 留在平台入口 | UIKit/AppKit、窗口与 drawable 获取、触摸/控制器接入、音频会话、沙盒目录、前后台通知、签名、设备日志输出。平台把状态交给核心，不能替核心决定先后顺序 |
| 独立开关，双端可测 | 同步对照模式、额外切段与合批、查询批处理、诊断性取像素、实验纹理用途等。未过正确性或收益验收的选项保持原有保守默认值 |

同设备能力、同配置、同负载时，两端必须走相同算法。每个功能只有一处生产实现。先保留现有文件和上游原样切片，逐项移除选择算法的系统宏。不要用 `isMac`、`isPhone`、不同源文件清单或两个配置预设把分叉藏起来。共享策略在初始化时解析，热路径使用已选好的状态，避免每次绘制检查系统或加锁。平台差异确有必要时，记录依赖的 API 或资源限制、最小适配处、对应测试和复查条件。

## 2. 先锁定两台机器真正运行的代码

### 已核到的基线

本机 `main@af7384b` 的 `packaging/ios/build.py:143` 仍标为 Build 7。以下位置和测试均指这个提交。Build 14、15 的实机数据来自现场记录，尚缺 Build 15 的源码与构建收据。不能用旧主线覆盖手机上较新的修复。

- 先从实际构建机、交接目录和实验分支取得 Build 15 及后续实际使用的提交或源码差异、依赖版本、构建参数、资源清单、二进制标识和 B1 结果。对照共同祖先做三方合并，优先保留手机的存档隔离、输入确认、丢失 shader 诊断、uniform A/B、日志和生命周期处理。缺失期间继续做公共接口、专项测试和构建审计，实机差异项保持待核。
- 保存 Mac、手机的可回退提交及原签名包，保留未提交工作。分别记录代码提交号、工作区差异、AOT 级别、SDK、Metal 工具链、基础库和补充库来源、ROM 类型、PSO 模式、实际配置。新测量使用独立输出目录和存档。支持完整、精简、rom-part 三类输入，不新增 ROM 文件名或固定内容白名单。
- 主线 `packaging/ios` 自有源码加 `src/runtime_memory.c` 有 **26 个文件、236 行**直接引用系统宏的条件指令，其中 `Screen.m` 72 行、`MetalReplay.m` 49 行、`Geometry.inc` 28 行。计数包括平台适配，不等于需要删除的功能数。另查 Python 构建分支、嵌套包含、环境变量、默认配置与未参与链接的源文件。

在仓库根目录复核基线，后续比较使用新提交号。

```zsh
git grep -nE '^[[:space:]]*#[[:space:]]*(if|elif|ifdef|ifndef).*TARGET_OS_(OSX|IOS|MAC|IPHONE|SIMULATOR|MACCATALYST)' af7384b -- packaging/ios ':!packaging/ios/third_party/**' src/runtime_memory.c |
  cut -d: -f2 | sort | uniq -c | sort -nr
git grep -nE 'macosx|iphoneos|G3_MAC_|GOW3_MAC' af7384b -- 'packaging/ios/*.py'
```

### 构建阶段已有实质差异

1. `aot.py:38–55` 对生成的 `recomp*.c` 默认使用 Mac `-O3`、iPhone `-O1`。这是客体 CPU 代码的编译级别。`native.py` 和 `play.py` 中的 GNM 原生代码另用 `-O2`。先给两端同一个 AOT 配置入口，严格保留 `-ffp-contract=off` 与 `-fno-strict-aliasing`。独立对照 O1/O3 的结果、代码体积、内存和 CPU 时间。目标为两端使用验证通过的同一发布配置。禁止把这项差异直接算到 GNM worker 上。
2. `supplement.py:166–181,212–213,236–237` 只给 Mac 补充库生成和打包精确的顶点读取表，并调用 `final_msl`。本机旧缓存中，同名计算程序 `g3_40e31a6e2c3526e4_0` 的手机输入含 6 处 `[[clang::optnone]]`，Mac 为 0，去掉这 6 处后两份文本逐字节一致。需同步检查基础库 `shaders.py` 与补充库，不能据此推断 Build 15 所有 shader 的状态或收益。
3. `play.py::link`、`native.py::runtime`、`build.py::link`、`part.py` 的源文件和依赖必须一起检查。非 Play 的 `build.py::link` 缓存仅显式纳入顶层 `*.m/*.h` 等，容易漏掉 `Geometry.inc` 和第三方嵌套文件。用编译器依赖清单覆盖传递依赖。分别改动一份 `.inc`、一份离线生成器和一个配置值，确认正确的对象、着色器与最终产物重建。两端保留各自目标三元组和工具链产物。
4. 本机两套 SDK 对五个生产文件做前端检查均通过，但 `tests/ios_timeline.m:395` 在 iPhone 编译时找不到 `wroteRuns:count:base:generation:`。该接口在 `MetalReplay.h:52–54` 和 `MetalReplay.m:847` 附近仅为 Mac 编译。第一项修复要让真实批量写回实现和测试同时进入两端，并核对别名失效。禁止只补声明、放宽检查或跳过该测试。

## 3. 按这个顺序交付

每批都先复用现有实现，通过薄适配层消化接口差异。若原代码保留了隐含的系统假设，先按同一输入复现，再记录最小改动及原因。每批完成后更新源码对照、回归和运行证据，单独提交，便于逐批回退。

| 批次 | 交付内容 | 进入下一批的依据 |
|---|---|---|
| 0　基线 | 对齐 Build 15、建立双 SDK 清单、记录实际模式、补统一计时和差异检查 | 能定位一个功能在源码、构建、链接及运行四处的状态。已知失败有复现命令 |
| 1　内存与提交安全 | 统一映射、物理索引、批量写回、屏障、Timeline、后台准入、无后续提交时回收 | `wroteRuns` 测试通过。别名、双门控、失败、暂停与恢复通过 |
| 2　资源与绘制 | 统一上传、驻留、材质、uniform、顶点、参数表、查询、Pass 和离线程序。先在同步对照模式验行为 | 同输入像素、查询、标签和写回一致。能测出缓存命中及内存峰值 |
| 3　异步执行 | 两端接同一 Record/Replay、切段、合批和提交实现。先锁定 VideoOut 生产者交接，再允许手机开启 | 同步与异步输出一致，实际入队可追踪，后台切换、迟到回调与多批次压力通过 |
| 4　显示 | 统一 GPU-only 输出、显示环、节奏与帧计数，去除已证明冗余的 CPU 等待 | 同槽复用、跨队列消费、重复 flip、真读回与恢复测试均正确 |
| 5　默认与清理 | 恢复双端同一默认路径，清理迁移用旧分支，持续集成拦截回退 | 两端实测报告和全部例外公开可查。架构一致、画面正确、性能达标分别判定 |

### 第一批改动怎样落地

- **首个可独立合并的修复**　同一批改动打通 `src/runtime_memory.c:1044` 的 `runtime_memory_write_backing_runs`、`MetalReplay.h/.m` 的 `wroteRuns` 和 `Screen.m:943–974` 的实际计算结果写回。保留 `GOW3_IOS` 所需的运行时边界，按原顺序只合并连续字节。中途失败只让已成功的前缀失效，再报告错误。用跨页、保护页、映射变化及部分写入用例验证，Mac 和 iPhone 都要编过同一个调用点。
- **统一配置**　把 `DM_NVN_ENC_THREAD`、`DM_NVN_CUT`、`DM_NVN_CUT_BUSY`、`DM_NVN_PASS_SPLIT`、`DM_NVN_SUB_MERGE`、`G3_BATCH_QUERY_POST`、`G3_OPTIMIZE_MATERIALS`、`G3_EXACT_QUERY_SPANS`、`G3_STRICT_WAITS` 及预算参数逐项登记到一份共享配置。沿用原有经验证的默认值，区分默认切段与实验性额外合批。Mac 参数和手机诊断设置在初始化前解析成同一字段。保留原开关供历史复测。检查上游静态缓存只读一次的行为，切换模式时重新启动进程。
- **提交记录样例**　对每个差异写清“原调用处 → 新的唯一实现 → 哪个输入能触发 → 两端实测证据 → 回退点”。例如批量写回要同时报告两个目标的可链接符号、触发次数、写入字节、失败前缀和另一 VA 上的缓存失效结果。只有接口同名无法验收。

**可以并行**　批次 0 后，离线 shader 与 AOT 构建可独立推进，资源组从物理映射入手，提交组从 Timeline 和实际入队点入手。由一人集中修改 `Screen.m`、`MetalReplay.m`，避免不同模块各自维护一套状态。跑性能时停止本任务的其他构建和 GPU 测试。

### 逐项迁移对照

下表路径以 `packaging/ios/` 为基准，另注明仓库根目录的文件。每行都要有两端的调用证据。凡是两端原已共用的部分，保留现有代码并补回归。

| 模块与源码入口 | 必须统一的行为与验收重点 |
|---|---|
| 构建与入口 · `play.py`、`native.py`、`build.py`、`aot.py`、`App.m`、`tests/ios_play.m` | 一份核心源清单、编译策略与功能默认表。宿主负责提供设备、预算、时钟、前后台状态和日志出口。检查源清单、链接图和最终二进制。保留 `metal_guard.py`、目标架构和禁用动态代码检查 |
| 提交与 PM4 · `Gnm.cpp`、`CommandStream.cpp`、`Submit.c::g3_submit/process/execute`、`GnmLabels.h` | 共用串行 GNM 生产者、寄存器及 dirty mask、提交边界、WAIT_REG_MEM、间接缓冲读取、标签、谓词、DMA。保留主命令快照与需按序读取的客体数据。队列服务等级集中配置。测试前一 flip 依赖提交线程时无死锁 |
| 映射与资源 · `src/runtime_memory.c`、`PhysicalIndex.h`、`SurfaceMap.h`、`MetalReplay.m::track/validRegion/sharedWindow/wroteRuns` | 共用带映射代的地址缓存、锁内读取和匹配。复用同一物理区间索引处理别名、脏区与提交序号。跨窗口、保护页、同 VA 换物理页、不同 VA 同页、部分重叠全部测试。登记失败不发布新纹理，不把旧映射当成有效内容 |
| 写回与同步 · `QueueOrder.h`、`Screen.m::releaseGuest/queryGuest/dmaGuest`、`MetalReplay.m::afterGPU/waitPredicate/mirrorExposure` | 统一写入范围、事件发布、批量失效、跨别名查询与按生产者等待。保留曝光、计算写回、整数传输、真实 CPU 读回。统一编码器起始屏障，保留 Device 和 ResourceAlias。未确定依赖时保守同步 |
| 完成与生命周期 · `Timeline.h/.m`、`MobileLifecycle.c`、`MetalReplay.m::retire/begin` | 同一完成队列支持反馈、共享事件监听、等待者提前处理、按序领取及去重。两端都分清客体完成、资源释放和分配器复用。手机活跃时间、场景代和提交计数接入公共提交适配层 |
| 上传与驻留 · `UploadArena.h`、`MetalReplay.m::flight/beginShared/allocate`、`MetalBatches.h` | 共用按 fence 回收的上传区、共享命令分配器、驻留增删与在途引用。预算限制同时看字节数、提交数及待编码量。复用前等待最后使用者。避免把编译期上界当成手机应预分配的资源量 |
| 纹理与材质 · `Material.inc`、`MaterialCache.h`、`MetalReplay.m::sampled/cacheSampled/evictSampled`、`Screen.m::surface` | 共用描述符键、采样器、物理有效性、按成本淘汰和内存压力处理，替换手机独立的 `NSCache` 查找路径。保留现有 BC、分块、mip、数组、反馈读取和 resolve 规则。测相同内容反复解平铺及上传次数、活跃集和在途峰值 |
| 几何与参数 · `Geometry.inc::g3Layout/stream/snapshot/uniform/bindStage`、`UniformSnapshot.h`、`VertexInput.h` | 批读连续描述符和顶点属性，统一索引 min/max、顶点基址、零顶点、可直绑窗口及必要快照。保留 4096 槽、64 KiB 上限和逐字节复核。排除可写别名，验证补零及最后一字节变化。按上传内存代际复用只读快照，每个 pass 重新绑定，映射或存储代变化后失效 |
| 绘制与后处理 · `BindingPlan.h`、`DrawState.h`、`PostArguments.h`、`Screen.m::drawGuest` | 复用参数表、纹理与采样器绑定、每阶段 1024 字节辅助块、裁剪变换及后处理上传。新编码器、布局或绑定改变时正确失效。缓存命中仍保证资源存活和驻留，录制的旧命令不可读取后来覆盖的参数 |
| Pass 与查询 · `PassPlanner.h`、`PassLookahead.h`、`Geometry.inc::finishGeometry`、`Visibility.h`、`VisibilityPool.h` | 对齐 clear 折叠、Load/Store、仅模板附件、深度边界能力判断和中断原因。统一可见性池、切段累加、查询写回及谓词等待。验证连续查询、池满回退、读者跨段、ZPASS 写入全部计数。未证明可丢弃的内容必须存储 |
| 离线程序与 PSO · `shaders.py`、`supplement.py`、`vertex_fetch.py`、`MetalPipelines.m`、`MetalArchive.m` | 共用程序选择优先级、精确 G3V1、布局和变体校验、严格数学处理、PSO 键、预热及失败诊断。按目标 SDK 编译离线库。设备本地归档按设备、工具链、库及布局版本隔离。核对基础库命中和补充库命中，避免只改未使用的程序 |
| 录制与回放 · `MetalRecord.h`、`MetalBatches.h`、`SegmentPolicy.h`、`MetalReplay.m::enableRecording/submit` | 复用现有 nxnative 录制块、代理、独立编码线程、提交前驻留和背压。区分实际入队与 GPU 完成。单生产者约束显式检查。第二个实例、重复打开或录制初始化失败必须记录，禁止静默改变产品模式 |
| 输出与节奏 · `Bootstrap.c::submit_flip/scanout_frame`、`Screen.m::scanout/renderSource`、`PresentRing.h` | 同一代次和事件模型覆盖全屏、索引绘制、复制、显示和重用。复用 gamma、显示队列、每次读取的完成序号和统一 pacer。诊断像素比较与产品路径分开 |
| 可观测性 · `NxTiming.c`、`GPUProfile.h`、`GameFPS.h`、`FPSHUD.h`、`MobileLog.c` | 共享提交、GPU、查询、缓存与新绘制统计。吸收手机已有的暂停过滤、错误码、PSO 首用及输入确认。平台只适配可用计数器和输出渠道，不能用其他计数冒充缺失值 |

### 已有源码的优先级

优先使用本仓库已经接好的实现和 `third_party` 里的原样切片。上游核对依据为 `docs/ios-metal4-migration.md`、`docs/mac-nxnative-coverage.md`、`packaging/ios/third_party/nxnative/README.md` 和 `packaging/ios/third_party/ps4-native-mac/README.md`。保留各项目的许可证与署名。对照表逐项记录提交、文件、函数、直接复用部分、必要改动及两端结果。

- nxnative 公开版 `0c679a982d70d043a5d824ca625557f18e237d4c` 的 `dm/gfx/nvn/nvn_rec.h`、`nvn_mtl.m`。重点核对 `rec_publish/rec_thread`、`post_claim/post_complete/post_early`、`ub_snap`、`present_offscreen_m4`、`present_offscreen_wait`、`present_copy`。本机 `ae275e9e` 的上传区和回读池另记版本。原样片段按来源行段做字节比对。
- ps4-native-mac `40062a1a9fb4dfa06d14e2a4447f8800ec963181` 的等待、DMA、`ps4_gnm_membudget.c` 与 `ps4_gnm_backend_metal4.mm`。已有物理索引和 GNM 生命周期继续作为权威资源记录。
- 本地实验 `b8145bc` 的纹理用途策略、`f6c67d4` 的停止提交后回收、`0cb09bd` 所在的纹理修复分支、`f128d8b` 的成绩核验及 `9a4b880` 的手机几何错误诊断，先查祖先和具体差异，避免重复搬运。其他实验分支同样登记通用改动及取舍。可移植的实验功能也共享代码和开关。保留现有纹理用途为默认，exact-color 独立验证，adaptive 继续隔离，禁止为了触发升级而改变游戏输入。

## 4. 三条必须先证明的执行顺序

### 4.1 每次 GPU 提交都经过同一个入口

在现有提交函数外收敛一层共用适配。清点 `MetalReplay.m` 的直接提交与分段、`MetalBatches.h:88–105` 的实际合批提交、`Screen.m` 的 scanout 和 drawable，以及其他队列的提交、signal 与 wait。先把老路径全部接进来，再打开独立编码线程。保留 Metal 4 命令分配器、命令队列、参数表与驻留模型，参照 [Apple Metal 4 核心 API](https://developer.apple.com/documentation/metal/understanding-the-metal-4-core-api)。

- 区分逻辑序号、物理 commit、GPU signal、反馈到达和客体写回完成。一次物理 commit 合并多个命令缓冲时，只为这次 commit 配对一份生命周期计数。每个逻辑序号仍保留自己的动作和资源。失败、取消、未真正入队都必须清理对应引用，不能伪造完成。
- iOS 在实际提交线程接入 `g3_mobile_begin_gpu/end_gpu`。处理从准入到 commit 之间的暂停竞态，使停止准入与实际提交交接有明确顺序。关闭准入后禁止新 GPU 工作，已批准工作按系统要求在后台切换前完成调度。反馈路径保持可执行。等待前台时不持有提交锁、驻留锁或 Timeline 锁，UIKit 主线程不等 GPU。恢复时按场景代重新取得 drawable，旧回调只结清自己的任务。遵守 [Apple 后台 GPU 规则](https://developer.apple.com/documentation/metal/preparing-your-metal-app-to-run-in-the-background)。
- `RO_NOTE` 只证明录制线程已执行前面的调用。共享事件只能证明同一队列的已完成前缀。单个反馈只证明对应提交。按序领取 → 查询、标签和写回 → 发布客体事件 → 推进完成序号 → 唤醒等待者。迟到错误记录并停止后续工作。独立验证最后一次提交后仍会通知、解除引用和回收驻留，无需下一次 `begin`。
- Mac 主线使用三个初始 allocator，`SUB_FLIGHT_MAX` 是 512 个提交的记录上限。手机旧版是三个在途槽和 16 个完成记录。统一分配与回压算法，按预算选择容量，保证未完成记录不会被覆盖。压到小容量强制环绕，验证上一代反馈不会清空新一代。不得把 512 当成并行帧数。

### 4.2 每个录制块都要知道自己读哪一代数据

| 数据 | 取得与释放规则 |
|---|---|
| 主 PM4、即时参数、每次绘制的绑定 | 在客体语义要求的时刻保存快照。间接命令、同步标记和 GPU 生产的值在满足依赖后读。后台线程不能延迟解引用可被改写的原始指针 |
| 稳定顶点、索引和纹理 | 保留映射代、物理范围、内容代、持有对象和最后 GPU 使用序号。CPU 可能提前覆盖时转为保留旧内容的快照。资源活着并不能阻止像素被写坏 |
| 同一内存的多种用途 | 一次查询共用物理索引，区分完全相同的存储与部分重叠。CPU 写、DMA、标签和 GPU 回写触发对应失效，清掉派生 resolve、来源和版本。旧 mask 被新目标复用时，同一编码器仍须读取正确的新旧两版 |
| 录制块、参数表、上传区、驻留集合 | 记录时持有，回放后交给在途批次，最后一次真实使用结束后释放。录制器限单生产者，多队列各有进度。合批不能跨过必须对客体可见的查询、读回、中断或 flip 边界 |

### 4.3 VideoOut 先保证正确交接，再移走冗余等待

`Submit.c::process` 与 `Bootstrap.c::scanout_frame` 分别在不同串行队列运行。`Screen.m:1346–1359` 的全屏写入和 `Geometry.inc:874–890` 的索引绘制都可能写输出槽。后者设置绘制标记时 pass 可能尚未结束。当前位图能用于统计，不能作为目标已提交的证明。

1. 为每次槽注册分配存储代，每次写入记录内容序号。给 flip 绑定预期的槽、存储代、最后写入序号及真实提交依赖。生产者按客体顺序结束对应 pass 并封口，录制路径要等到实际入队。禁止让 scanout 线程直接修改生产者状态，也不要从 flip 同步堵住可能反向等待它的整个 GNM 队列。
2. 先保持 scanout 复制完成后的事件发布点不变。只把已经验证无需 CPU 取像素的逐次输出写入从同步 drain 改为提交后继续。无纹理不自动等于 clear。相同 Metal 队列保留提交顺序与编码器屏障。跨队列使用显式事件。图像复制读完前，下一代不能抢写同一存储。若须提早重用，先换有独立内容的存储。
3. 再接 `PresentRing.h` 的写入、发布、开始读取、最后读取四步。游戏目标槽与显示环槽分别跟踪。保留 gamma、空白与重复 flip、事件顺序和等待者唤醒。复制失败不发布成功事件。重复显示同一张图也要等最后一次读取结束。仅保留一套客体节奏控制，等待目标时不占用提交锁。
4. 对照 nxnative `nvn_mtl.m:39227–39254` 的异步复制与等待包装。CPU 需要可见结果时仍等待相应生产者。曝光、谓词、查询、标签、截图与真正读回逐类验收。禁止全局删除 drain 或屏障。检查等待有没有转移到另一个槽、反馈或 flip。

## 5. 每批怎样验收

### 现有基线可以直接复跑

在本机项目根目录使用 zsh。下面两个资产变量仅供本机现有测试使用。计算测试要求**优化前**的 MSL，当生成器统一后需从原始离线输入另存测试样本，避免使用已去掉属性的产物。不要把这些文件提交进仓库。

```zsh
export BASE="${GOW3_BATTLE_ROOT:?Set GOW3_BATTLE_ROOT to your local benchmark directory}"
export GOW3_VERTEX_TEST_CACHE="$BASE/host/User/cache/CUSA01740:$BASE/final-session/User/cache/CUSA01740:$BASE/gcn-outputs"
export G3_SHADER_MATH_REAL_MSL="$BASE/ready/_ios-arm64-build/iphoneos/metal/g3_40e31a6e2c3526e4_0.metal"
(
  cd tests || exit 1
  python3.12 -B -m unittest -v test_ios_metal4 test_ios_timeline test_ios_lifecycle \
    test_ios_nx_timing test_ios_mobile_log test_ios_pipelines \
    test_ios_reference test_mac_record test_mac_binding \
    test_mac_stage_reads test_mac_membudget test_mac_material \
    test_mac_window test_mac_visibility test_mac_present_ring \
    test_mac_transfer_runs test_mac_surface_map test_mac_shader_math \
    test_mac_vertex_fetch
)
```

本机 2026-12-24 在 `af7384b` 运行上列 48 项，**47 通过、1 个 iPhone SDK 编译错误、0 跳过**。错误是第 2 节的 `test_ios_timeline.IosTimeline.test_iphone_sdk_syntax`。另用下列命令确认两个 SDK 各自能编译检查当前五个生产文件。这里未链接整包或运行手机。

```zsh
export BASE="${GOW3_BATTLE_ROOT:?Set GOW3_BATTLE_ROOT to your local benchmark directory}"
for sdk in macosx iphoneos; do
  minimum=-mmacosx-version-min=26.0
  if [ "$sdk" = iphoneos ]; then minimum=-miphoneos-version-min=26.0; fi
  xcrun --sdk "$sdk" clang -arch arm64 "$minimum" -fobjc-arc -fblocks \
    -DGOW3_IOS_PLAY=1 -fsyntax-only -Ipackaging/ios -I"$BASE/touchnx/core/resources" \
    packaging/ios/{Screen,MetalReplay,Timeline,MetalPipelines,MetalArchive}.m || exit 1
done
```

完整构建沿用 `packaging/ios/PLAY.md` 的 `part.py --play … --host` 双目标流程，分别核查 `play-test`、`play-linked` 的 ARM64、链接图、Metal 4 审计和实际配置。新建构建目录，不覆盖原包。若新版本构建入口已变，以取得的 Build 15 实际命令为准，并保留两端等价构建证据。

### 需要补的测试

- **同一批数据跑两端**　提取不依赖桌面宿主的合成输入与预期值，连接真实 `G3Screen`、`G3MetalReplay` 和 `G3Timeline`。在 Mac 运行，在 iPhone 编入独立诊断入口并上机运行。保留原有提取式单元测试，另加生产入口测试。CPU 字节、整数结果、查询值及事件顺序精确比较。浮点差异需保留参考图、误差范围及原因，不能自动放过缺图、漏绘或丢失 MSAA 样本。
- **组合与反例**　拆开 `tests/test_mac_record.py:71–77` 绑定在一起的材质与录制开关。固定其他变量，分别测试直接编码、录制、切段、合批、材质布局和 uniform。明确标记不适用组合。强制一次登记失败、同址内容改变、命中数为零、未实际入队、回调乱序和缺失数据，确认检查器能拒绝错误结果。
- **GPU 门控**　复用 `tests/ios_timeline.m`、`tests/mac_record.m`、`tests/mac_present_ring.m`。先挡住旧一代读取，再写新一代，随后分别放行。覆盖全屏加索引绘制、同槽连续 flip、重复显示、重注册、跨队列、无新提交、槽复用后旧反馈、后台中断、恢复及首次显示。检查旧帧仍是旧内容，通知恰好一次，错误路径无泄漏或挂起。
- **回归与压力**　延用 `tests/ios_lifecycle.c`、`tests/test_mac_window.c` 和查询、材质、顶点、严格数学测试。验证局部物理别名、低预算、内存警告、频繁再上传、PSO 冷热、短时锁屏与多次切前后台。统计旧代、驻留和活跃页峰值及回落。调试轮开 Metal API Validation，跑分轮关验证、热段日志和采样器。

## 6. 统一之后，怎样判断 10 FPS 的原因

沿用 iPhone Air 精简版首战、独立存档、38 个输入确认、720 个新绘制帧。Build 14 为 720 / 66.113 秒，约 10.89 FPS。Build 15 A1 为 720 / 70.830 秒，约 10.17 FPS，平均 98.375 ms/帧。B1 结果待补。冷启动、稳定段和 720 帧后的缺失程序 `a5a3c083f47d0810` 分开记录。程序缺失仍需独立修复，不能算作通过完整游戏。

每个 job、提交、槽内容代、flip、新绘制输出都分配可关联的编号。一个输出可能含多个 job，一个 job 也可能服务多个输出，记录范围与未归属样本。`Submit.c::process` 使用线程 CPU 时间，`MetalReplay.m::profileFrame` 按输出汇总 GPU 反馈。统一到相同窗口后再比较，禁止把 80.57 ms/job、26–27 ms/输出和含等待的 17.7–21.2 ms/输出直接相加。

| 优先做的实验 | 只改变什么 | 如何推翻假设 |
|---|---|---|
| 1　CPU 准备与资源复用 | 先复查同包 uniform A/B。统计每千 draw 的 CPU 时间、每个新帧的 job 数、映射与绑定时间、比较/复制字节、材质有效命中、相同内容重传、解平铺时间、冷 PSO 时间。随后以相同方式单独比较共享材质缓存 | 高命中但 CPU 时间与帧间隔未超出对照自然波动，就降低 uniform 的优先级。若重传和解平铺成本接近零，排除缓存抖动。旧版 192 MiB 缓存配置和 Mac 约 490 MiB 缓存总量只用于提出假设 |
| 2　VideoOut 等待 | 参数、画质和其他功能固定，只切换已验证的 GPU-only 写入等待。分别测编码、入队、排队、GPU、反馈唤醒、槽复用、scanout、节奏等待。同步记录错误、漏图和查询 | 等待移到其他位置、真实新帧速率没变，就不能把原等待全算成收益。任一代次或画面错误，立即退回共同的保守策略 |

性能轮每个设备用同一签名程序按 ABBA 再 BAAB 串行对照。区分禁用磁盘 PSO 的冷跑、进程内复用、正常产品配置。分别记录样本数、实际执行功能、PM4 与绘制差异、p50/p95/p99、最慢连续 60 帧窗口、最长停顿、热状态与内存压力。用 [Apple 的 Game Performance 时间线](https://developer.apple.com/documentation/xcode/analyzing-the-performance-of-your-metal-app/) 看 CPU、GPU 空闲和重叠。不同程序、不同画质、未命中策略、负载不符或未完整运行，单列观察值。

**验收分三栏**　① 架构共享是否完成。② 画面、查询、同步与稳定性是否通过。③ 真机性能是否达到目标。新绘制、相邻像素变化、生成帧和确认上屏分开。无有效上屏回调则写不可测，不得将回调频率当作新绘制。Mac 既有 660 输出窗口可用于历史回归，另加与手机相同的 720 新绘制窗口。不同资产或输入不强行配对。

建议用完整首战和最慢连续 60 帧同时判断稳定性。iPhone 以 33.33 ms/帧、Mac 以 16.67 ms/帧为预算，报告超预算比例和持续掉帧区间。连续复测未达目标时标明差距。不能用降采样、插帧、重复 flip、跳 draw、关查询、改读回或放宽浮点规则换取通过。

## 7. 防止以后再次分叉

把下面的检查放进两个构建入口和持续集成。没有真机时可以完成源代码和主机验证，真机结论保留待验。

1. **源码**　为第 3 节每行建立对照记录，字段包括功能、唯一实现、能力条件、两端默认值、来源、运行证据、例外原因与回归测试。列清全部条件指令及 Python 构建分支。迁移期间阻止新增未解释的分叉，最终核心里按操作系统选算法的分支数必须为零。第三方原样代码保留来源，平台调用由适配层提供。
2. **构建**　用两个真实 SDK 生成依赖和预处理清单，只比较自有核心文件、关键实现、调用关系、功能配置及生成器输出。不能只比较文件名。按目标检查链接、禁止后端和离线库。对一份人工删掉录制入口或顶点读取表的测试样本，检查必须能报错。
3. **运行**　两端用同一份合成场景输出请求值、能力值、最终策略、未启用原因、调用次数和有效命中数。日志仅含必要的版本与数值。编译进去了但没有执行、请求开启却回退、统计缺失都要显式失败或标为未覆盖。适用场景未触发时用专项测试证明，不能把测试命中计入游戏。
4. **交付**　同一个提交同时更新 `docs/ios-metal4-migration.md`、`docs/mac-nxnative-coverage.md` 及必要的来源表。提交并推送已完成批次，核对远端 SHA。只提交源码、测试与文档。ROM、游戏生成代码、着色器资产、存档、完整日志和构建包留在本地。每批列出回退提交和开关，已验收的共用路径不得长期保留手机专用旧副本。诊断包不作为可玩版发布。

**完成定义**　平台入口只负责适配，全部通用功能有唯一实现、相同默认策略、可复现的双端构建和执行证据。此后新增优化必须在同一个变更中覆盖两端，能力或资源确实不允许时给出可验证的具体理由。任何一端缺少运行证据，交接表就明确写出缺口。
