# 严格版：iPhone 复用主线 Mac Metal 4 路径

当前候选从主线 `60c7b15` 重新切出。见下文「真实 guest 与显示交接」，不要将前两批的未接入状态当作最新结论。

第一批历史基线为 `main@6d1f5251bb6dfd7e6084696d67d9dcea1e116cda`。此分支不改变 Mac 的算法、默认设置或构建。以同一工具链和产物依赖分别重新编译并链接两份完整 Mac arm64 Play，再比较整个执行文件；比较不通过就不能交付。iPhone 仍是静态 ARM64 AOT ＋原生 Metal 4，不替换采样或省略绘制。

## 第一批：删除分支

`Screen.m::finishGeometry` 中原仅 Mac 执行的 allocator 时间推进现在两端调用同一个 `G3MetalReplay::advanceFrame`，仍然在成功的 `G3_SEAL` 或 `G3_QUERY` 后执行。原先的 Mac 统计仍只编进 Mac；不移动提交、查询或 GPU 完成等待。失败、只结束编码器、普通读回、谓词、内存标签与 DMA 等待不推进。每次实际提交仍受原 allocator 计数、最后 GPU fence 和设备在途上限约束。没有改 split、QoS、内存预算、纹理模式或 AOT 级别来代替分支删除。

Mini 夹具用真实 Play renderer 对象（替换测试入口但无 ROM），从 `G3Screen.display.flush` 驱动 Metal 4。在共享事件门后发出两次成功 seal，确认上一 job 的 allocator 尚被 GPU 持有时，下一 job 不再复用上一代；query 解门后按原顺序完成。注入失败的 seal/query 验证不推进；取回、谓词、标签及 DMA 仍走同步。在已构建的 Mac Play 上执行：

```sh
python3.12 -B tests/check_ios_job_epoch.py <play-work> <ff-macosx/dist>
```

iPhoneOS 的编译与链接验证包含相同的 `finishGeometry` 路径，不能代替在 iPhone 上的性能或后台恢复测试。

## 暂时必须保留的边界

| 调用点 | 保留与下一道删除门槛 |
|---|---|
| `Screen.m::drawGuest` 的非 indexed 输出（`slot < 16`） | iPhone 保留原 drain；Mac GPU-only 路径在没有 CPU 诊断读回时直接 submit。除真实 CPU 读回必须等待外，还要为指定 VideoOut 槽证明 guest 期望的 writer、实际入队及读完成后才重用；随后才用同一个 Mac submit 路径。只看 `_renderedSlots` 不足：`Geometry.inc` 的 indexed 路径可能在 encoder 未封口时就置位。 |
| `Screen.m::prepare` 启用 Recorder、`Bootstrap.c::scanout_frame` 延迟发布／环 | 当前 `g3_submit` 和 `submit_flip` 将工作发往不同串行队列。`g3_submit_done` 只置一个标记；下次 GNM submit 才排队清前缀，不能拿它给本次 flip 关联目标 writer。等待整条 GNM 队列可能撞上 guest 对 flip 的反向等待。应把 guest 已证实的 writer 元组送入现有 `VideoOutOrder.h` 在实际 enqueue 处发布，持有真实存储直到 consumer 读完，再接现有 Mac 环与 Recorder；保留同槽失效、重复 flip、延迟反馈、暂停、失败无事件的测试。不能用最新已完成图像或录制命令的存在猜目标。 |
| UIKit/AppKit、Metal SDK、MobileLifecycle、真正的 CPU 读回 | 这些是系统适配与依赖保证，不是重复渲染算法。iPhone 继续在物理 commit 处按场景准入，后台退场不改变 guest 工作失败语义；曝光、查询、谓词、标签、DMA 和真正取像素仍有原同步。 |

本批未启动游戏或手机，不声称帧率改善，也不称两端已完全统一。

## 真实 guest 与显示交接（Mini，2026-12-24）

**发布边界。** 本严格分支没有合并进 `main`。默认仅共享了 allocator epoch；显示实验默认关，未声称 iPhone 已稳 30。Mini 可完整交叉链接 iPhoneOS Play，但不能代替 iPhone 的前后台、内存压力或实景性能验收。未签名、未装包、未上传。Mac 发布路径保持原样；只在单独测试构建中编入 `G3_HOST_EOP_PROBE`。这份记录没有收入私有游戏输入、程序或图像。

### 已接入的因果关系

- 在本机已准备的 CUSA01740 输入上，唯一直接调用 SubmitFlip 的逻辑先等专用 GRAPHICS EOP（类型 0x40）队列，从 guest 状态取槽，参数 arg=0，随后等待独立 VIDEO flip 队列。没有把「最近提交的 job」或 arg 当 writer。结论适用范围是此程序，不是所有 guest。
- GNM 接受时把序号与实际 dispatch 入队放在同一临界区。封口处捕获真实注册目标的槽/存储代/写入代，再把凭据放入实际 GPU 完成动作；成功写 guest 标签后才触发事件。Darwin kqueue 用私有标签携带同一事件；不改变 guest 的 id、fflags、data 或 udata。每次新的 wait 清空旧凭据，仅单个可归属事件可供该线程的下一次 SubmitFlip 消费；延迟交付、合并、取消、过期及达标签上限均不猜。
- 只靠观测，第二轮首战 720/720 的 guest EOP 和槽直接写匹配，但其中 715/720 在复制入口仍有后续 job 执行、接受前缀未退役。5/720 的瞬间空闲不是读租约。全程（含开场/结束）有未能唯一归属的 flip，不能将此游戏的所有请求假设成同一形态。
- 不能在 `g3_submit` 单凭已复制的一级 DCB 声明后续 job 写集：现有 walker 遇间接 IB 要先经过真正 flush，之后才在 guest 映射锁下取内容。计算、第二颜色附件、物理别名也不是一个 guest 槽号能概括。拒绝“当前没有命中 = 将来不会写”的捷径。

### 受保护的输出与回退

`Documents/env.txt` 可设置 `G3_EOP_TRACE=1` 只打开因果诊断，或 `G3_EOP_SNAPSHOT=1` 打开实验。保持 0 或不设时，不在每次批次取准入锁、不分配快照/显示环、不更改逐槽等待。强制等待、曝光、查询、DMA、读回、暂停与错误仍有独立处理。

1. 对成功识别的单个注册目标，在真实 EOP 封口后、客体通知前，沿现有原生 Metal 队列把目标**完整复制进独立私有纹理**。只有实际 GPU 完成才标为可领取。每份包含 job、slot、存储代、写入代和不可回绕票号。限单采样、BGRA8Unorm_sRGB、最大 1280×720；最多四份（720p 约 14.06 MiB 原始 texel，不含驱动分配粒度或显示环）。未完成/被读/失败的资源都不得重用；满池、旧票或能力不符回退，不等游戏队列。不要把一份额外的全帧拷贝当作免费提速。
2. 消费端仅领取属于该事件和该注册槽代的快照，强持有到真正的 GPU 读取完成；复制不成功不发成功 flip，资源保守禁用。即便更新的 job 已经改写原槽，也无需推断它的完整写集。共享原来的 Mac `G3PresentRing`、gamma、节奏及 presentation 读写顺序：**有已钉住的快照**才允许 GPU 复制与刷新等待重叠，未领取到仍先等刷新再复制。真正画面新旧按显示的那个槽版本计数，不吞掉更新 writer 的 HUD 计数。
3. 在注册输出编码完成处，两端共用原 Mac 的 `drain : submit(NO, G3Present)` 执行体。iPhone 实验只在同一已拥有的 PM4 数据块内、除真正 NOP/Type2 padding 外紧接精确的 WAIT 或 DMA 后继时，允许先 submit。将必须兑现的等待绑定到该后继地址；在探测 guest WAIT 内存、标签、DMA 或执行其他有副作用的命令**之前**兑现。失败、错误后继或遗漏不可继续假装成功。若后继本来就必须同步，只付一次；若 WAIT 此刻已满足，仍保留原有等待。不能把“延后兑现”全算成消除等待。真实 CPU 读回及 Mac 的验证读回仍同步。
4. **Recorder 不全局启用。** 它只允许在启动、没有已发行工作时接入，不能在有/无凭据的相邻 flip 间安全切换。EOP 发生在写入之后；晚到的票不能使此前每个写入天然可异步。其他注册输出保留保守依赖。当前结果是部分闭合，不是两端架构已完全统一。

### Mini 验证范围

- `tests/test_eop_snapshot.py` 开启 Metal API Validation：真实 GPU 先写快照，再改写原目标；仍逐字节读回原快照。覆盖早读、错代、池满、迟到归还和失败完成。已有 producer fixture 的同队列／跨队列／先读后开放 writer 门仍通过。
- `tests/test_ios_event_stop.py` 中的生产 kqueue、PM4 测试覆盖：通知合并、重新注册、事件已经出内核后另一通知抢先、超时、仅一次消费、停止、错地址、GPU 失败、准备好和未准备好的 WAIT；包括原始等待必须先于 guest 读且不会多付一次。
- 基线和候选匹配相同 Mac 编译 SDK、输入、构建级别。12 个 Mac 编译单元预处理 token 一致（含 Events、Submit 和 Screen）；完整 arm64 Play 与 `60c7b15` 的 SHA-256 同为 `43268b1652e182a0a4ccfcb8e2d11a57df173176cf487b226233937508b87620`，逐字节相同。
- 单独 Mini 实景观测构建，CUSA01740 固定开场／首战，anchor=3101、窗口输出 3781–4500。启用不可变快照、显示环和受控 WAIT 交接：全程 4,500 次快照领取、3 次保守回退、0 次复制失败；窗口 720/720 次从快照读，720 真绘制、720 次像素变化、0 生成帧。全程 12,276 次注册槽非 indexed 写里 888 次满足精确 WAIT/DMA 交接；首战对应的 720 个 job 共 2,160 次注册槽非 indexed 写，**0 次**满足。不要拿开场的 888 次当战斗收益。不同轮数以单轮实际值汇报，不把观测构建帧率当 iPhone 或发布版性能。
- `python3 tests/summarize_eop_order.py <saved-run>` 会核对真实每 60 次 scanout 的对齐标记，按窗口的实际 EOP job 统计注册槽写/快照，拒绝损坏或不完整的窗口。私人原始日志在 Mini 外置实验目录 `strict-eop-20261224-0311`；不提交游戏素材。

### 如何复核失败，不能用成功轮覆盖

额外 Mini 测试版每 60 个 job 在同一个受序 Metal 提交中把原目标和不可变快照两份完整 1280×720 BGRA 拷入独立缓冲区，在成功反馈后比较 3,686,400 字节。该重探针的第一轮**没有跑完首战**：约第 3,287 个输出，`Geometry.inc:723` 的深度附件联合条件拒绝了 indexed triangles。该位置可能是附件缺失、格式、有效性、尺寸或 sample 数不符，仅凭该行无法选出具体原因。此前完整像素比对未见差异；不能据此排除调试负载、游戏调度或上游旧缺陷，也不能认证 iOS 稳定。保持可选实验关闭；不要通过忽略附件检查、改变采样或用错画面来掩盖问题。

### 首战每种后继究竟做什么

第二轮全像素 QA 完整通过。固定 720 个可归属 job 中，取每 60 个 job 的一次，共 12 个 1280×720 样本，每个 3,686,400 字节；原目标与其同一批次 GPU 封存的快照 **12/12 全字节相等**。这不是所有 720 帧的全像素逐帧比对，不撤销前一轮重探针的失败。本轮输出窗仍是 720 个新绘制、720 次像素变化。后继分类来自同一批确切的 job（每个 job 三次注册槽非 indexed 输出），不是按日志出现时间猜测：

| 在注册槽写之后 | 次数 | 实际依赖与结论 |
|---|---:|---|
| EVENT_WRITE `0x46:0x716` | 720 | 默认非严格屏障时，该两字 cache event 自己不写 CPU 内存；后面是 ACQUIRE_MEM（0x58）和真正的 `DRAW_INDEX_AUTO`（0x2d），并重复出现。它不是 ZPASS（0x139），也不是已存在的 CPU 完成等待。不能称它必定需要 drain；但直接把等待移到更晚的 WAIT 会跨过其他真实绘制，超出已证明的同一槽、同一读者范围。严格屏障模式的 flush 必须保留。 |
| 后继直接 DRAW_INDEX_AUTO | 720 | 跳过纯寄存器写后已有新绘制，不能用 EOP 的最终图像证明前面每次中间写入都可见或可舍弃。现有 lookahead 不声明下一 draw 的完整读写集、物理别名和所有观察者，因此不授权跨 draw 搬移。 |
| 后继直接非中断 EVENT_WRITE_EOP | 720 | 第一条 360 次为 source=4/irq=0（完成时写 64 位 GPU 时钟），360 次为 source=2/irq=0（64 位数据）。后续还有 source=1 标签，才到 `WAIT_REG_MEM f=0x14` 和中断 EOP。抽查 12 个 job 的实际成功 `gow3_ios_publish` 记录：source 1/2/4 分别 120/48/72 次写入客体 backing，均成功。没有证明 guest CPU 首次读取的时点，不能将这些真实写回与时钟视作空描述、吞掉或推迟至最后 WAIT。 |

**剩余具体门槛。** 若要继续消除这 2,160 次的 CPU 等待，需要在真实 Metal 命令入队、每个可能覆盖注册图像的 writer／别名、无 EOP 凭据的读者，以及客体可见标签写回之间建立同一段可验证的顺序。已有 EOP 快照解决最终 flip 的独立存储，不覆盖此前每个中间 draw、非中断标签被 guest 读取的时刻和 Recorder 的整进程启用条件。无证据时保守；单独增加快照或换成相同参数不算完全统一。

## Recorder 独立接入（Mini）

- iPhone Play 与 Mac Play 在同一 `Screen.m::prepare` 入口调用原有 `enableRecording`，开关缺省沿用 Mac（开）。只移除入口的 macOS 条件，没有新增另一套实现。
- iPhone 的 `Documents/env.txt` 可设 `DM_NVN_ENC_THREAD=0` 做对照，设 `1` 恢复，每次改动后重启。受限解析器只接受 0/1；已有启动环境变量优先。与 `G3_EOP_TRACE`、`G3_EOP_SNAPSHOT`、`G3_STRICT_BARRIERS` 独立；默认不打开这些试验。此变更不删 GNM/VideoOut 等待，不改 EOP/标签、查询、DMA、读回或槽复用。
- Mini 真 GPU：直接/Recorder × 不合批/合批四组，64 draws 与 2053 dispatches 每组每 replay，最后 1,058,640 字节逐字节比对一致。生产 Replay submit/retire 通过真实双 flight 顺序、完成通知、保活释放和无后续 submit；Timeline 六种路径通过真实 GPU 数据门和错误顺序验证。移动 env 入口已验证默认开、文件可关、无效值忽略、启动环境优先。
- Mini 上完整 iPhoneOS arm64 链接通过（未签名、未安装），Play SHA-256 `0b9dbbf415acff2c0f5576efef06f979b444729fa179766d05d2d777a09dec0f`。Mac 完整可执行文件与 `main@60c7b15` 逐字节相同，SHA-256 `43268b1652e182a0a4ccfcb8e2d11a57df173176cf487b226233937508b87620`。没有 iPhone 真机 FPS。

Mini 原生同一二进制 720p／2× 首战，关闭其他新试验及额外合批，串行粗测一次 OFF→ON。开场锚点均为 3101；后段各 720 个不同画面、720 次新绘制、0 个生成帧，两组错误列表为空。OFF→ON 为 55.175→55.658 个新绘制/秒，GNM CPU 11.927→10.976 ms/job，GPU 16.473→16.393 ms/输出，P99 新绘制间隔 26.531→26.110 ms；每输出 draw 数 1978.273→1989.782，历史参考输入精确及容差检查未通过。仅证明两种模式都打完整个固定窗口，不把 0.483 帧差说成稳定增益，更不是 iPhone 结果。Mini 本地原始证据：`$GOW3_BATTLE_ROOT/strict-recorder-20261224/rec-{0,1}/`。

## 第二次复核：原 Mac writer 与移动端显示适配

基于正式主线 `31388ea` 的产品改动（Mac Play 缺省 exact-color，iPhone 未改），另建本地 strict 试验分支。试验可通过 `Documents/env.txt` 设置 `G3_MAC_WRITER_EXPERIMENT=1`，不依赖 EOP 快照或其他实验。对注册到 VideoOut 且非 indexed 的 draw，直接复用原 Mac 的 `submit:NO reason:G3Present`；前置 CPU 读回（如曝光）及之后共享 PM4 的真实 CPU 结果等待不改。没有以另一个等待来替换 draw 的全 drain。独立 `G3_MAC_RING_EXPERIMENT=1` 使用原显示环；关闭时仍用移动版单输出纹理。两个开关均需重启，默认保留未验收路径供安全对照。

实际因果次序：`drawGuest` 完成 encoder，Recorder 终末等的是**真正入队**而非整个 GPU 完成。EOP 自己封口，由 Timeline 的成功 GPU feedback 加序号推进，再发布客体标签／GRAPHICS 中断；来宾的实际 SubmitFlip 调用先等该中断。Flip 的 gamma/copy 在与 writer 相同的 `_queue`，执行有 `orderedCompute` barrier；环的另一条 UI 队列只读已复制并发布的环纹理。Mac 与 iPhone 使用的是同一组目标和同一队列机制，不能把两个 CPU dispatch queue 误说成两个无序 GPU 队列。后续客体 job 的重叠是两端共有，不能作为 iPhone 独有的全 drain 理由。原始寄存器查询、谓词、真实 CPU readback、DMA、标签写回继续由原位置等待。

确实不同的是 `MetalSubmit.h` 上的移动场景准入、UIKit drawable 回调、较低设备在途预算与移动 Active-time timeout。前后台适配在实际 GPU commit 前生效，不因 writer 的试验绕开；仍无 iPhone 设备端证据。不能把开场少量没有匹配 EOP 凭据、或者其他场景中未验收的读写，写成已证明安全。Mac Play 完整 binary 与正式 exact-color 构建字节一致（SHA256 `b38b8edcd951bfcc56424ec82a478b483594bcf064a29f930d1296b9ffa17093`）；iPhoneOS SDK ARM64 完整未签名链接通过（`adc39a79b22be08e2bfff4a6bdcfa125727bbbca7e18edd4020f3b91783a3d4a`）。

### 实景对照结果

同一 Mini M2 诊断 binary、同一 Recorder 开、exact-color、split64、关闭额外合批，均使用原 Mac 显示环。编入 `G3_HOST_EOP_PROBE` 使 Mini 能强制执行旧 iPhone 全等待分支作为 A；B 去掉全等待并走共享 Mac writer。此诊断不把 macOS 当 iOS，真实 UIKit 不参与。

| 同一后段范围（输出 3781–4500） | A·强制旧 full drain | B·原 Mac writer |
| --- | ---: | ---: |
| 新绘制／画面变化／插帧 | 720／720／0 | 720／720／0 |
| 真正 GPU EOP 与目标配对 | 720/720 | 720/720 |
| 新绘制/秒 | 43.546 | 58.408 |
| blanket readback 等待（次数、ms/输出） | 3.0、10.924 | 0（真实 compute/memory/predicate 等待保留） |
| GPU feedback ms/输出 | 17.116 | 14.806 |
| 绘制调用/输出 | 2072.991 | 1932.945 |

采样累计到第 12,240 次注册槽绘制，A 12,240 drain，B 12,235 非阻塞提交 + 5 Mac 自有取样 drain。两轮均到限额停止，错误列表为空。A/B 锚点 3102／3112，历史输入容差未满足，最终 PNG 字节不同；两轮不是同负载、不能把约 15 帧差全算成该改动，也不宣称实景逐像素一致。独立 Mini fixture 在同队列和跨队列以实际纹理 sentinel 验证色值字节，跨队列先进入 reader 的反例必须等真实 writer 事件；读租约、显示环受门控复用及重复读取通过。iOS 模拟前后台准入和真实 Metal4 物理批次测试通过，不代替真机。这批原始证据在 Mini `$GOW3_BATTLE_ROOT/strict-mac-path-20261224`。

### 严格前台版默认行为

待真机验证的本地严格正常 Play 已将共享 writer 设成缺省；仍按原逻辑保留真正的 CPU 读回、EOP、标签、查询、DMA、stall 和 UIKit/物理提交的前后台准入。独立预览和 `G3_IOS_FIRST_BATTLE` 不跟随此缺省。显示只在获得实际 GPU 成功 EOP 对应的单次槽／storage generation 快照租约时允许提前复制／共用 Mac 环；无凭据、复用冲突、格式不符、资源耗尽或环不可用，保留原等待节奏与同步 scanout，不提前发 Flip。环不能初始化时退回原单显示缓冲。跟踪用于凭据，但默认不打逐 Flip 证据日志。

手机要比较旧路径，在 `Documents/env.txt` 同时设 `G3_MAC_WRITER_EXPERIMENT=0` 和 `G3_EOP_SNAPSHOT=0` 后重启；分别设置可隔离 writer/显示。正式 Mac exact-color Play 的整个二进制仍相同（`b38b8edc…`），新默认 iPhone arm64 Play 完整未签名链接 `fc1a11e11d69954635420eb36307976b862984b437fd81b65a90086124f6ec26`，未安装。

不传 writer、Recorder、EOP 或纹理指定参数，以同一 Mini probe 模拟严格正常前台缺省：日志确认 `mac=1 control=0`、Recorder 开、环已建立、exact-color、split64，EOP 路径已执行。固定后段 720 次新绘制、720 个变化画面、0 生成，58.642 个新绘制/秒，错误列表为空；第 12,240 次采样前 12,235 个共享 submit、5 次实际 Mac 诊断读取等待。锚点为 3101，历史输入仍不满足容差。此数为 Mini 的功能烟测，不能推算手机 FPS；默认性能、内存峰值和前后台只在真机验收。
