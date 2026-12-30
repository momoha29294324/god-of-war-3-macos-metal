# Mac / iPhone 原生 Metal 4 核心统一：阶段交付

本表对应执行计划第 3 节。版本基线是 Mini 主线 `4639d1b`；手机独立实验 B15 `2c0e94a`、B16 `3a02dfb`、B17 `d3a9619` 以保留双方历史的两亲合并 `0afdf8e` 纳入源代码。Mac 传统社区版不在本次范围。构建、真机运行、完整正确性与性能是四栏不同证据。

| 计划项目 | 唯一实现／来源／默认以及证据 | 尚未验收 |
|---|---|---|
| 构建与入口 | `play.py/native.py/build.py/part.py` 使用共同源清单和 clang 传递输入收据；同一 `G3_AOT_OPT` 参数，保留严格 FP 和别名语义。真实 arm64 macOS/iPhoneOS 链接，静态 Metal 4 守卫，7 项核心对象依赖及预处理，37 个 AOT 对象／目标，299 个完全相同的 G3V1 元数据；生成器/嵌套 inc/参数、缺符号/元数据负例。 | 保守默认仍 Mac O3／iPhone O1，性能、内存与尺寸对照未在手机验收；不等同于两个 SDK 字节相同。 |
| 提交与 PM4 | `Submit.c` 原已有共同 PM4、调用、WAIT_REG_MEM 与标签路径；同一 QueueOrder Device|ResourceAlias 与显式 QoS，M2 历史跑分 launcher 明确传 1；绑定原样 ps4-native-mac `40062a1` QoS 切片。双端同源不撤销 B17 诊断标志。 | 手机同输入 worker 线程 CPU、实际 GNM 队列行为仍未复验。 |
| 映射与资源 | `runtime_memory.{c,h}` 锁内映射代和共享快照；`MetalReplay` 复用物理别名索引及共同纹理所有权。`7a92841`、`45a7b03`、`60a1ba3`；同址新页、别名、保护页、间隙和部分范围测试。 | 全游戏全部资产路径、手机临界压力不由主机夹具证明。 |
| 写回与同步 | 两端生产 `wroteRuns` 实际入链，按成功前缀失效且保留重叠顺序及发布边界。曝光只在保守路径下延迟，真实 CPU 读回仍等待，双 GPU 门控和字节/标签检查。 | 尚未证明异步发布对所有 guest 读者/别名安全，未全局删除 drain。 |
| 完成与生命周期 | `MetalSubmit.h` 唯一物理 commit；按实际 commit 一次准入，反馈去重与无后续提交资源回收，`Timeline` 能按设备预算选容量。真实 M2 双缓冲同一回调、迟到反馈、暂停竞态软件夹具。 | iPhone 已断开；实际后台调度、锁屏恢复及 drawable 生命周期未验收。 |
| 上传与驻留 | `MetalReplay` 共同 arena、allocator、按 fence 持有、驻留及受压淘汰；nxnative `ae275e9e` arena、回读池原样切片，独立编码完成后才能回收。供给预算同公式、受设备上限约束、初始使用不预分配 512 个实体。 | iPhone 上内存峰值、热态和长时回落未验证。 |
| 纹理与材质 | 统一 `sampled/cacheSampled`、采样器、SurfaceMap、材料键/范围、失败不发布，沿用现有纹理用途；未将 Mac-only B/C PFV 实验默认为 iPhone 策略。原样 ps4-native-mac 缓存预算。 | Mac 历史 B/C 为其他分支；两端纹理用途动态敏感项仍要独立命中与设备验收。 |
| 几何与参数 | `BindingPlan/Geometry/UniformSnapshot` 精确同一份 1024 字节辅助块、批读、映射代、4096 槽与 64 KiB 上限及末字节、裁剪、AOT guest bytes、2× 控制。`3070f6a` 到 `902c134`。 | uniform 使用同一预算门槛，高预算才默认开；已知 B15 A/B 不足以将显式手机 B 档推广。 |
| 绘制与后处理 | 共用阶段参数表、arena 中不可覆盖块、反射检查纹理/采样器、同一后处理 1616 字节 ABI；`a191666` 去除手机逐次新建表/常量 GPU buffer。 | 既有桌面诊断着色和像素读回还是独立；不宣布完整逐像素 Mac/iPhone 对比。 |
| Pass 与查询 | `PassPlanner/PassLookahead/VisibilityPool/MetalReplay` 共用现有 source、资源屏障和精确等待，查询不跳过、纯深度安全折叠、保留 Load/Store。回归含池环绕、别名和待完成前缀。 | 不自动启用任何猜测性的建链、半屏/子资源 tile cut 或 Early-Z。 |
| 程序和 PSO | `shaders.py/supplement.py` 两 SDK 共用 MSL 正规化与严格计算规则；MetalPipelines/Archive 和 B14 compact D2 fix 保留。离线编译仅为每个不同 target 分别产出；Mac 基准与 iOS 产品的归档开关需显式记录。 | 实机 B17 以后没有冷/热匹配结果。缺失的 `a5a3c083f47d0810` 是历史首战后阻塞，不宣称全流程。 |
| Record/Replay | `MetalReplay` 核心不靠系统宏分开，直接录制代理、批次与在途 backpressure 均编入，两种路径经真实 M2 合成同步/录制输出比对。Mac 完整首战 ON、OFF 各一轮合法，不能当性能 A/B 胜负。 | iPhone 暂沿生产直接路径；缺原生目标槽 producer 下载入 ticket，不开手机录制，不抢先发 guest flip。 |
| 输出与节奏 | `Bootstrap`、`Screen` 三槽 `PresentRing` 共用源；按支持延迟发布的宿主能力控制等待重叠；`VideoOutOrder.h` 纯 C 安全模型含换代、重读、二次 writer/旧反馈和 ASan/UBSan 证明。独立的显示诊断提交 `c4420b2` 在实验分支上追踪实际显示的图像，本次纹理合并保留原有显示回调统计。 | 模型未接入 guest draw/slot 热路径。独立的 `sceVideoOutSubmitFlip` 没有真实 GNM producer 水位，不能用“看到录制命令”或跨线程同步整条 GNM 替代；手机继续保守完成/复制。 |
| 可观测性 | Mac 旧 660 样本独立；新增完整 720 同一窗口、逐次输出时间和 GPU 反馈，装置比较独立于真实 Drawable。B17 CPU/job 和阶段日志保存原样。两端共用 HUD“成功扫出且有新绘制”口径。 | 不拼接 CPU/job、GPU/output 或屏幕 Hz，iPhone 实时相同时窗关联没有真机证据。 |
| 默认和 CI | `tools/audit_shared_metal_core.py` 分别验证依赖闭包、核心链接符号、严格 AOT、实际嵌入离线库与 G3V1；审核保留平台/构建条件清单，去掉的路径没有iOS替身。短跑非每个功能真实命中，未触发的专项记录另列。 | 自动化脚本已有负例和实产物收据；尚未在 CI 接硬件/资产运行。仍存诊断、能力及少数未证实策略例外，不能声称所有核心系统分支已归零。 |

参考切片：nxnative `0c679a9`（录制/切段/完成/显示）、本地 `ae275e9e`（arena/回读）和 ps4-native-mac `40062a1`（PM4/DMA/物理预算）的精确来源和许可见 [nxnative](../packaging/ios/third_party/nxnative/README.md)、[ps4-native-mac](../packaging/ios/third_party/ps4-native-mac/README.md)。原始上游例程不是整个生产路径的字节副本。独立纹理接受分支、B15/B16/B17、旧 macOS release 及 native renderer 都可回退。硬件/签名二进制、完整日志、画面、游戏卷和存档留在本机。

## M2 拆分阈值复核

共享核心沿用 Mac 上已经验收的优化。手机需要的生命周期保护、内存限制和输出同步单独验证。每次调整共享初始化时，先检查 Mac 端实际使用的参数，再比较相同纹理模式和负载下的首战表现。

`c796cdf` 将 nxnative 的长渲染通道拆分阈值提前到 Replay 初始化时读取。M2 启动器在初始化之后才设置 64，导致渲染器已缓存 256。日志中的 `cut=64` 是编码器结束后切段的参数，长通道中途拆分需要看 `split`。本地存档中 `f452844`、`8c95e32` 和 `f522eff` 都实际用了 256。这几轮仍可复核功能，但不能用作 M2 阈值为 64 的性能基线。

`b76d4db` 在 Replay 初始化前设置 M2 的默认阈值 64，并在首战验收时核对主机设置与核心实际取值。详见[同包交叉测试](mac-metal4-texture-usage.md#m2-pass-split-retest)。本次仅调整 Mac 启动器和验收工具。iPhone 的异步录制和 VideoOut 写入顺序仍需单独验证。

`f522eff` 已合入纹理验收分支 `0cb09bd`。三种模式的首战数据和验收边界见[纹理合并实测](mac-metal4-texture-usage.md#first-battle-on-the-shared-core-2026-12-24)。下表保留合入前各阶段的记录。

## Mini 实景：完整 CUSA01740，720p，客体 2× MSAA，无生成帧

| 精确代码与开关 | 真实新绘制／像素变化 | 新绘制率 | GPU ms／旧 660 窗口输出 | 帧间隔 p95／最慢连续 60 帧 |
|---|---:|---:|---:|---:|
| `902c134`，旧 660 窗口 | 660 个像素判为不同；旧日志不宣称同口径 720 | 56.405 像素变化/s | 16.390 | 不适用 |
| `f452844`，录制 ON | 720 / 720 | 51.551/s | 16.409 | 23.290 ms / 46.324 FPS |
| `f452844`，录制 OFF | 720 / 720 | 47.401/s | 17.351 | 26.940 ms / 43.153 FPS |
| `8c95e32`，录制 ON，两个产品严格链接检查通过 | 720 / 720 | 51.200/s | 16.459 | 23.212 ms / 45.593 FPS |

共同首战锚点 3101，各组 12×60 个完整真实输出，新增 720 计算与旧 660 区间独立，各组都保留原始新绘制、变化、0 合成，以及算术不混用。后两档 `f452844` 控制仅 ON→OFF 一次；均未通过历史输入帧数容差，两组 draws/output 2014.782 与 2046.936，不是匹配负载的收益验收。`8c95e32` 的首战在系统上看到另一独立的 macOS clang/ld；这是正常结束、覆盖完整的功能回归，不当作纯净性能比较。测到约 30 Hz 正回调；旧的回调标注不证明与同一源帧绑定，更不证明真实上屏 60 Hz。最后一轮 720 次输出 p95 超过 16.67 ms，Mac 稳定真实 60 未通过。iPhone 没有连接、没试跑、没签新包，稳定真实 30 未验；手机未运行的 B17 不算新结果。

本地证据目录在 CUSA01740 既有构建根下，依次为 `shared-core-checkpoint-02-03/mac-gameplay`、`shared-core-checkpoint-04/mac-record-{1,0}`、`shared-core-checkpoint-05/mac-final`。第 05 轮精确 `source.commit`，`binaries.sha`，`compare.audit.json`，两端 compiler/link 回执，`verify.zsh`；两端真实 SDK、静态 Metal 4。源码后追加文档不改变产品标识。回放数据不入仓库。独立的选中 Drawable 源跟踪尚未随这一经实测版本交付；这版显示统计只用旧回调观察。

## 下一道验收门槛

1. 接入一个来自 guest 调用、可以确定真实入队的 writer/flip 序号，明确全屏＋索引两种写入、完整同槽复用和可能反向等待的顺序；保留默认保守等待。仅编译/封闭模型不能代替该证明。
2. 以能确定物理屏、窗口和源编号的 opt-in 跟踪核对真实 Drawable 动态；未知、0 或虚拟 60 Hz 回调不能算真实上屏。不得改变显示设置以制造结果。
3. 手机可用时再测试同样 720p 2×、同输入、无生成、热状态和内存按计划的 ABBA/BAAB；先回归后台/暂停和精确同步。B15 A1 10.17/A3 14.27；旧 B3 UB 8.80；B1/A2 未到接受锚点，均不能代替新枝实测；B17 未启动。现有数据不证明手机 GPU 低或差异仅由某一模块造成。

## PS4 Native 五项：保留代码，默认关闭（Mini）

详见 [五项试验及原始口径](mac-metal4-ps4-native-five-gaps.md)。原签 `b76d4db` 的完整版 CUSA01740 在 Mini M2 复测为 58.759 新绘制/s、58.639 不同画面/s。这个参照用 720p、客体 2× MSAA、exact-color、有效长通道 split 64、没有生成帧；exact-color 并非主线默认。

实验以固定 `77b2900` 二进制跑 A/B/B/A，四次都到锚点 3101、38 个战斗输入确认、720 次实际新绘制且全部像素变化、0 生成帧。A/B 真绘制均值 58.645 / 58.773，GPU 14.568 / 14.573 ms/输出，p95 20.808 / 20.327 ms。两对真绘制差值 −0.020 和 +0.275/s，参与绘制数不同；2% 近匹配窗口无法证明净收益。确认的窗口呈现仍约 30 Hz，不能称稳定真实 60。

- 索引：仅精确相同的不可变快照可复用，B 两次战斗统计命中 85,960 / 77,845；抽样求界 CPU 时间未下降。实时共享索引维持原扫描。
- GPU 纹理解平铺：每轮仅片头命中一次，战斗窗口 0；离线 Metal 4 的 RGBA8 / sRGB 像素夹具通过。GPU copy 合链：战斗 21 / 24 次，保留真实 Blit 屏障和所有 guest CPU 读回。
- GPU compute：两轮各 1,320 个资格起点，安全同 job 配对 0 次。最多两个明确互不重叠输出，共用 encoder 不延迟原提交或取消等待。
- Nonblocking flip：引入独立的 `VideoOutProducer.h` 和实际 Metal 队列证明。当前 guest 的独立 `sceVideoOutSubmitFlip` 三槽各 240 次、arg 全为 0，不能证明 writer。未把合同接到生产调用；现有同步 copy、flip 事件发布与失败行为保持原样。不带旧严格枝的 allocator 改动。

四个实验开关及统计开关在正常产品均未设置。副本原始日志、失败轮、回放命令和逐轮回执仅在本机 NAS 交接目录 `ps4-native-five-gaps-Mini-20261224`，不进仓。未用手机真机、未打包或分发。

合入验收（Mini，产品源 `92cb905`）：两个 arm64 Play 完整链接和 paired audit 通过（7 个核心对象、299 份相同 G3V1）；38 项回归通过，另有索引/compute 资格及原生 Metal 4 copy、detile、compute 逐字节夹具。当前实现不为普通索引/材质热路径反复解析实验开关；现有移动诊断条件没有增加。默认实景复测不传纹理覆盖或任何 PS4 Native 开关，实际 legacy、M2 split=64。锚点 3101、38 个战斗输入、720/720 新绘制且有像素变化、0 生成帧；55.691 真绘制/s，p95 21.610 ms，物理呈现回调仍是约 30 Hz。旧版同属 legacy 的一次结果为 55.789 真绘制/s；两次 draw 数不同，这是一轮行为回归，不宣称没有性能影响或达成稳定 60。iPhone 只验证 SDK 与链接。

## 原生 Mac Play 的纹理默认切换

未设置 `G3_TEXTURE_USAGE` 时，原生 Mac Play 请求 `exact-color`，再走已有 Apple5 能力检查；不支持时回退 `legacy`。显式 `legacy` / `exact-color` / `adaptive` 仍优先，非法配置仍报告原因并回退。选项只影响符合原 exact-color 条件的颜色纹理；2× MSAA、M2 split、同步、所有 PS4 Native 实验默认和传统 macOS 社区版不变。

iPhone 的默认仍为 `legacy`，未安装或运行。双 SDK 的完整 arm64 Play 链接、七项核心编译依赖及 299 份 G3V1 配对审计通过；iPhone 执行文件与前一主线逐字节相同。Mac 37 项测试通过，覆盖默认、显式覆盖、能力回退及真实 Metal 4 1×/2× sRGB、resolve、swizzle、纹理所有权和存储迁移控制。

Mini 实景（产品源 `3dc5fc2`）：未传纹理覆盖或任何 PS4 实验开关，日志确认 `requested=exact-color actual=exact-color reason=none`，实际有最小用途分配。完整版 CUSA01740，720p、2×、split 64，锚点 3101、38 次战斗输入确认、720/720 新绘制且像素变化、无生成帧。实测 58.946 新绘制/s，独立 660 窗口 58.857 不同画面/s，GPU 14.767 ms/输出，p95 20.182 ms，最慢滑动 60 帧 50.805/s，约 30 Hz 的呈现回调另列。单轮只验证新默认，没有证明稳定 60。原始回执仅保存在 NAS 的 `mac-exact-color-default-20261224`。
