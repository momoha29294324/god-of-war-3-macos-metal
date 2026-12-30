# Metal 4 首战 1× 换机交接

2026-12-30 · `main` · CUSA01740 01.00 · Mac 原生 ARM64 回放

**M2 mini 固定 720p 首战平均 121.35 FPS，仍有掉帧。** [`325889a` 四轮独立热跑](main-fps-ledger.md#sample-set-s2-late-m2-20261230)分别为 120.82、121.38、121.94、121.26 FPS。按总耗时计算，2,880 次真实新绘制平均每帧 8.241 ms。每轮都看到首战敌群。保留运动矢量、绘制、纹理、查询、谓词和读回，0 插帧。1% low 为 69.94–73.66 FPS，连续 60 帧最低 106.12 FPS。没有物理显示反馈。iPhoneOS 只验证了 ARM64 构建，未测真机。

[交接时的 116.56 FPS](main-fps-ledger.md#depth-s2-late-m2-20261230)之后，同机主线依次测得 [121.76](main-fps-ledger.md#owner-s2-late-m2-20261230)、[118.78](main-fps-ledger.md#output-s2-late-m2-20261230) 和 [121.35 FPS](main-fps-ledger.md#sample-set-s2-late-m2-20261230)。实际绘制数量和窗口位置有差异，期间也合入了调色、输出和曝光优化。单独交替测量时，[复用附件查找](metal4-battle-ab.md#attachment-owners-m2-20261230)和[按地址查询采样数](metal4-battle-ab.md#output-live-m2-20261230)分别使每笔完成间隔平均缩短 0.085 和 0.110 ms。两项已进入 Mac 与 iPhone 共享路径。

**[复测](#复测固定-720p-首战平均帧率)用 A、S2、[H 训练记录](#训练并复测来宾-cpu-优化)和 `--late-combat`。** S2 是在 [S1](#固定-720p-重编与后段复测) 上增加六个离线候选并重新采集 231 条预热管线的本机实验图形包。程序、资源、清单和缓存须分别核对。较早的 `f4a6a34` 的 [S1 四轮](main-fps-ledger.md#attachment-mini-m2-20261230)为 117.50 FPS，[S2 单轮热跑](main-fps-ledger.md#s2-mini-m2-20261230)为 117.43 FPS。各轮绘制量不同，未证实整帧提速或回退。H 和重编图形包都是可选项。

**[首次使用时的长帧](metal4-battle-ab.md#combat-s2-m2-20261230)与持续掉速分开追踪。** S1 中一个 167.53 ms 间隔附近记录到片元程序 `15734c2a1f9c9782` 从源码编译。S2 把它和实际绘制管线提前准备好。两轮在计时段内再次命中离线库，附近的输出间隔为 14.35 和 11.36 ms。没有同一作业的对照。其余五支程序在 1× 下仍需重新生成源码。已有旧包可按[补包说明](../packaging/ios/SHADER_COVERAGE.md#add-combat-materials-to-an-older-bank)增量编译。

**按每帧 8.333 ms 的预算看窗口两端。** 最前 180 帧平均 8.803 ms，GPU 覆盖 8.304 ms，12 个 60 帧块中 6 个仅 GPU 就超预算。最后 180 帧平均 8.693 ms，GPU 覆盖 7.056 ms，空档 1.632 ms，12 个块全部超预算。CPU 与 GPU 时间重叠。

若继续改善慢帧，优先看两处。

1. [首战输入与 GPU 空档](metal-battle-input.md)已分开计时。自动回放改用本地数据报，需要重建 Mac 的 `play-test`。最后 180 笔中，最慢 8 笔平均花 0.541 ms 复制常量，其余 172 笔为 0.230 ms。下一步区分等待映射读锁、上传页分配、线程暂停和实际复制。保留映射版本检查、读锁及全部内容检查。
2. [主场景灯光上限](metal-light-bounds.md)前 180 帧已有 32 种组合，全窗 58 种。固定 9 盏灯的候选重复回放有颜色差异。将完整区间检查移至循环入口，40 个通道的附件一致，整帧完成间隔未稳定缩短。保留原包为默认。若继续追踪，优先区分顶点程序本身的耗时与索引量估算，避免按单个上限组合继续特化。

**保留现有分批门槛。** 普通分批 64，忙时提前提交 224，长通道拆分 128，最多两次。H 的[上一轮对照](metal4-battle-ab.md#producer-m2-20261230)改善了提交线程 CPU 和完成间隔。[交替复核绑定缓存](metal4-battle-ab.md#raylate-m2-20261230)时 PM4 线程每笔节省 0.138 ms，完成间隔差 −0.017 ms，95% 区间 −0.095 至 +0.061。[分解提交时序](metal4-battle-ab.md#queue-lead-m2-20261230)的 LEAD 对照侧后半段，调用和信号入队合计只占约 0.020 ms 空档。全局或只在主场景调整提前提交都没有稳定收益。另一次按直接写入者检查 720 帧，没有命中[光束遮罩](metal-ray-mask.md)。单独[训练渲染器](metal4-battle-ab.md#renderer-profile-m2-20261230)的两轮为 114.68 和 119.51 FPS，绘制量不同，未启用。

**[运动矢量分阶段实验](metal4-battle-ab.md#motion-stage-m2-20261230)已完成。** 后半段顶点均值 0.723 ms，片元 0.042 ms。重复的四个骨骼地址已经被编译器合并。额外合并边界检查让顶点平均少 0.024 ms，整帧差 +0.003 ms。提前提交可见性查询也没有稳定的整帧改善。S1 和批次策略保持原样。

**[首次忙等的计数器已确认](metal4-battle-ab.md#motion-task-m2-20261230)。** 后半段的另一处睡眠轮询在等两笔之前的 GPU 标签，其中 GPU 结束后只剩约 0.080 ms。保留完成条件。每笔八次忙等中，第一次返回位置为 `1b0104`，占约 0.94 ms。两轮共 1,440 笔确认，每笔所跟踪的六个工作中，最后递减到零的计数器与主线程第一次等待的地址一致。只在 `1fce00` 临时提高优先级，忙等少 0.226 ms，整帧多 0.079 ms。保留三个 utility 线程。

**[最后归零的任务](metal4-battle-ab.md#六个任务在哪一步拖住主线程)在入队后很快开始。** 用原优先级实测 719 笔作业，主线程平均等 0.978 ms，只有 0.005 ms 与该任务排队重叠。工作回调开始到进入 `1fba90` 的这段重叠 0.553 ms，函数内重叠 0.417 ms。后半段有 313/359 笔是第 4 或第 5 个任务最后归零。强制内联 `1fb750` 没有加快整帧。

**[第 4、5 个任务的计算已分段](metal4-battle-ab.md#worker-m2-20261230)。** 在 `0563397` 的后半段，最后归零的任务平均调用 `1fc690` 470 次，所在循环与主线程等待重叠 0.401 ms。四路浮点比较改写通过 16,384 组合成输入和 2,791 组实战输入的结果检查，实战输入单独重放时原 H 平均每次 475 ns，改写后 492 ns。两轮交替测试整帧多 0.084 ms。[复用终结批次的时间线信号](metal4-battle-ab.md#worker-event-m2-20261230)每笔少发 3.49 次内部信号，整帧多 0.042 ms。两项都没有稳定提速，保留原路径。

**[分批空档](metal4-battle-ab.md#long-gap-m2-20261230)和[主场景顶点](metal4-battle-ab.md#light-cache-m2-20261230)已分开测。** 在 `7eabb8f` 上，后半段每笔多出 0.807 ms 空档，其中 0.450 ms 跟在长通道拆分后。取消第二次深度查询拆分、提前交出 CPU 录制块都没有稳定加快整帧。三个灯光复用方案虽然通过合成输入逐位检查，主场景顶点均未稳定变快。保留现有图形包。

**两项跟进均已实测。** [灯光按作业分组](metal4-battle-ab.md#owner-light-m2-20261230)后，前后段通道数相同、绘制和索引量分别相差不超过 4% 的 22 对，顶点用时 2.491 和 1.482 ms。按索引估算的灯光循环为 912 万与 568 万次。展开两次在 42 个区组中全部更慢。另一端，[逐批记录提交时刻](metal4-battle-ab.md#attachment-owners-m2-20261230)发现最后 180 帧约 80% 的空档发生在上批结束时 CPU 尚未发起下批提交的批次上。复用相邻绘制的附件查找已进入主线，未采用直接调用绑定方法的实验。

用[后段固定帧回放](#后段固定帧回放)先做原版对原版。颜色隔离只适合验证隔离范围之外的改动。涉及主场景自身时必须核对快照之前的附件、颜色读回和可见性。再用 `--late-combat` 正反轮换，比较完成间隔、GPU 空档和最慢 8 笔。固定回放的 GPU 用时不能代替实际新绘制 FPS。

**不要用旧窗口判定首战达到 120 FPS。** 固定 720p、1×、保留运动矢量的短窗口曾得到 138.655 和 132.018 FPS，但两次末帧都在开场对白。按帧号发出的输入得到了确认，游戏进度仍有差异。现在用 `--late-combat` 从锚点 +2100 起找到首个完整的 60 帧块，连续取 720 次输出，单独核对末帧、工作量和最慢区间。参见[重编与实测](metal4-battle-ab.md#retune-m2-20261230)和[主线账本](main-fps-ledger.md#retune-m2-20261230)。

**运动矢量 B 继续只用于诊断。** 两轮 A 对 A 固定步长对照的最后 720 张输出没有任何相同的完整摘要，绘制序列也不同。继续验证 B 需要同一帧的输入快照。不能把相同的手柄记录当成相同的 GPU 输入。

## 前一轮运动矢量实验

**换机 A/B 已完成。下一步用相同的绘制序列核验画面和读回。** M2 mini 的两轮独立进程对照及两轮交替实验确认，动态模糊关闭时从源头进入空列表出口，可以消除两种运动矢量绘制。配对测得 GPU 完成间隔平均缩短 0.499 ms，实验组仍为 8.742 ms，超过 120 FPS 的 8.333 ms。B 只用于诊断。参见[实验与验证缺口](metal4-battle-ab.md#velocity-m2-20261230)和[主线成绩](main-fps-ledger.md#velocity-m2-20261230)。

1. 固定同一帧的实际命令、绑定、初始附件内容和可见性状态，先在两次独立运行中验证 A 对 A 可重复。避免在同一提交里反复编码整帧。无法对齐输入或复现对照时，停止等价性判断。
2. 在副本上对照 A/B 的最终颜色、后续依赖的深度和模板、查询、谓词、CPU 可见读回及跨帧读取。运动矢量附件本身预期会改变，必须追到其所有使用方。任一外部可见差异都否决当前开关。保留快速转镜、翻滚、透明物体、过场、暂停和重新打开动态模糊的检查。
3. 将固定尺寸与动态档位分开报告。主线仅在明确开启动态分辨率、选择 80 或 120 FPS 且可变步长生效时调整升降档门槛。实测动态 120 档首战降至 360p，约 118 FPS。当时固定 432p 不限帧的两轮平均超过 120，固定 720p 的更新结果见页首。

## 上一台机器的记录（2026-12-29）

- 实测源码基线 `3ff689eb4f9fc1d3880e10f8434a44362683e1a2`。M2 Air 上 720p 主场景带深度的 sRGB 通道平均累计 4.515 ms。运动矢量材质开头的通道约 400 次绘制，累计 1.300 ms/作业。通道时间可重叠。
- 关闭动态模糊时仍产生运动矢量。追踪颜色、深度以及子视图后，72 个采样窗口里未发现这两张 640×360 纹理被采样。跨帧复用、CPU 读回和别名还没排除。
- A 是当前主线。B 在 AOT 阶段校验 `f_175100` 整个函数的摘要，在原来的列表数量判断处，动态模糊关闭时进入已有的空列表出口 `L_175557`。保留清理逻辑。不要在 Metal 层按着色器 ID 丢弃绘制。B 只用于测试，不能发布。
- [当时的实验](metal4-battle-ab.md#frag1x-20261229)在外置盘断开时中断。恢复后同进程切换实验在首战前停止。换机脚本改用两份独立进程，避免依赖本机私有插桩和缓存。两份源码已经用真实输入核验，B 版对应翻译单元通过 iPhoneOS ARM64 编译。
- CPU 表面布局复用另测得进程 CPU 能耗每作业下降 3.75%，默认关闭。先不要在这轮 A/B 打开。旧片元法线实验曾两次 GPU 挂起，勿复用它的多次编码方案。

## 本机准备

在新的 Apple Silicon Mac 上拉取 `main`，记录实际提交。按 [Play 构建说明](../packaging/ios/PLAY.md) 准备 Xcode、Python 3.12、Host 依赖与自己的配对资源。请在仓库外的本机配置中设好以下绝对路径。克隆仓库不会带上游戏、图形包、用户数据或预热缓存。

| 变量 | 内容 |
|---|---|
| `GAME` | 已挂载、核验过卷 UUID、可写且有足够余量的游戏根目录 |
| `RES` | Mac 应用的 Contents/Resources，含 build-manifest.json 和 Recompiler |
| `PROFILE` | 与 RES 配套的 1280x720-60 profile，含 boot-linked.bin、analysis.json、profile.json |
| `TN`、`DEPS` | TouchNX 源码根目录和已用 play_deps.py --host 准备好的依赖根目录 |
| `ROM` | 完整 romfs.img，本机 49,497,814,400 字节 |
| `SHADERS` | 配套 shaders.img，本机 SHA-256 为 `45c22d661ddd58e98fbd97d46c712852fcd6f4556d40d97a9b75c30942fe6542` |
| `BUNDLE` | 同版 Play 包的 Game 目录，含 Pair.plist、pso_manifest.tsv、boot-linked.bin、content.bin、patches.bin |

使用自己的同版配对包时记录不同的摘要，分别建立 A/B 对照。旧包缺少当前辅助布局等配对字段时，核验同版三份启动文件和图形包，再用当前 Play 打包流程重建实验用清单。保留原包，禁止放宽校验。以下命令在仓库根目录的同一个 zsh 会话按段执行。先核验挂载点，不能自动创建缺失的挂载点。使用新实验目录，两个程序共享构建输入和 PSO 缓存。构建脚本会将各自的 play-test、链接图和图形收据移入同卷 A、B 子目录。

```zsh
set -eu
umask 077
git status -sb
git rev-parse HEAD
diskutil info "$(df -P "${GAME:?}" | tail -1 | awk '{print $1}')" | grep 'Volume UUID'
df -h "$GAME"
test -w "$GAME/_build/experiments"
test -f "${BUNDLE:?}/Pair.plist"
cmp "${PROFILE:?}/boot-linked.bin" "$BUNDLE/boot-linked.bin"
stat -f '%z' "${ROM:?}"
shasum -a 256 "${SHADERS:?}" "$BUNDLE/Pair.plist"
```

```zsh
EXP="$GAME/_build/experiments/velocity-$(date +%Y%m%d-%H%M%S)"
mkdir "$EXP" "$EXP/tmp"
export TMPDIR="$EXP/tmp" PYTHONDONTWRITEBYTECODE=1
unset G3_AOT_PROFILE G3_AOT_SURFACE_CACHE G3_AOT_HALF_PARTICLES G3_AOT_WAD_BUDGET G3_IOS_FIRST_BATTLE_BUILD
{ date; git rev-parse HEAD; stat -f '%d:%i %N' "$EXP"; echo "pid=$$ velocity AB running, remove scratch on success, interrupted 48h"; } > "$EXP/status"
W="$EXP/_ios-arm64-build"
python3.12 -B tests/mac_velocity.py build --work "$W" --resources "${RES:?}" \
  --profile "$PROFILE" --touchnx "${TN:?}" --deps "${DEPS:?}" --shaders "$SHADERS" \
  --jobs 4 > "$EXP/build.log" 2>&1
cat "$W/velocity.json"
```

本次 A / B 的 `unit` 摘要前缀为 `b4bbd9dd2295` / `a42edcb8f125`。不同主线可能影响源码。遇到未校验的函数、配置或图形包直接检查输入，不要放宽摘要校验。

## 复测固定 720p 首战平均帧率

已有实验图形包 S2 和训练记录 H 时可直接走这段。先按[本机准备](#本机准备)核验卷、游戏和依赖。下面新建独立实验目录，`S2` 指向同一轮配对的 `shaders.img` 和 `Game/` 所在目录，`H` 指向训练好的 `guest.profdata`。从旧包重建时，先做[离线重编](#固定-720p-重编与后段复测)，再[补首战候选](../packaging/ios/SHADER_COVERAGE.md#add-combat-materials-to-an-older-bank)，用完整包重新采集并绑定清单。H 可按[下文](#训练并复测来宾-cpu-优化)重训。各自核对来源。换机后的管线清单和训练摘要可能不同。

```zsh
(
  set -eu
  umask 077
  EXP="${GAME:?}/_build/experiments/late-s2-$(date +%Y%m%d-%H%M%S)"
  mkdir "$EXP" "$EXP/tmp"
  export TMPDIR="$EXP/tmp" PYTHONDONTWRITEBYTECODE=1
  unset G3_AOT_SURFACE_CACHE G3_AOT_HALF_PARTICLES G3_AOT_WAD_BUDGET G3_IOS_FIRST_BATTLE_BUILD
  export G3_AOT_PROFILE="${H:?}"
  test -s "$H"
  test -s "${H}.json"
  W="$EXP/_ios-arm64-build"
  { date; git rev-parse HEAD; stat -f '%d:%i %N' "$EXP"
    echo "pid=$$ S2 H first battle, clean on success, interrupted 48h"
    shasum -a 256 "$H" "${S2:?}/shaders.img" "$S2/Game/pso_manifest.tsv"
  } > "$EXP/status"
  python3.12 -B tests/mac_velocity.py build --control-only --work "$W" \
    --resources "$RES" --profile "$PROFILE" --touchnx "$TN" --deps "$DEPS" \
    --shaders "$S2/shaders.img" --jobs 4 > "$EXP/build.log" 2>&1
  unset G3_AOT_PROFILE
  for run in c0 c1 w1 w2 w3 w4; do
    python3.12 -B tests/mac_velocity.py run --arm A --work "$W" --rom "$ROM" \
      --bundle "$S2/Game" --shaders "$S2/shaders.img" --late-combat \
      --run-dir "$EXP/$run" > "$EXP/$run.out" 2>&1
  done
)
```

分别检查各轮的 `play.log`、`summary.json` 和末帧。按实际启动编译数区分冷启动、补全和热跑。只汇总战斗输入确认、实战进度及 720 次真实新绘制均通过的热跑。用总新绘制数除以各轮 `raw_720.elapsed_seconds` 之和，同时报告超预算间隔、1% low 和最慢滑动 60 帧。程序默认安装和本机 S2、H 实验配置应分开记录。

## 固定 720p 重编与后段复测

按上面的准备步骤核验本机外置卷和输入。另设 `CACHE` 为自己的 SPIR-V 目录，`BUNDLE` 必须包含当前 Play 生成并与原图形包配对的预热清单。使用新的实验目录，下面的构建不需要先编译 B。工作目录与 profile 要在同一卷，三份启动文件用硬链接。保持原始文件只读。图形包、采集和测试存档只留在本机。

```zsh
set -eu
umask 077
EXP="$GAME/_build/experiments/retune-$(date +%Y%m%d-%H%M%S)"
mkdir "$EXP" "$EXP/tmp" "$EXP/home"
mkdir -p "$EXP/home/Library/Caches"
export TMPDIR="$EXP/tmp" PYTHONDONTWRITEBYTECODE=1
unset G3_AOT_PROFILE G3_AOT_SURFACE_CACHE G3_AOT_HALF_PARTICLES G3_AOT_WAD_BUDGET G3_IOS_FIRST_BATTLE_BUILD
{ date; git rev-parse HEAD; stat -f '%d:%i %N' "$EXP"; echo "pid=$$ retune 1x running, clean on success, interrupted 48h"; } > "$EXP/status"

W="$EXP/_ios-arm64-build"
R="$EXP/variant"
HOME="$EXP/home" G3_OFFLINE_TUNE=alpha,focus,lighting,offsets,packed_lights,rigid_depth,saturated_lights,skinning,volume \
  python3.12 -B tests/mac_retune.py --image "$SHADERS" --bundle "$BUNDLE" \
  --cache "${CACHE:?}" --profile "$PROFILE" --touchnx "$TN" --out "$R"
python3.12 -B tests/mac_velocity.py build --control-only --work "$W" \
  --resources "$RES" --profile "$PROFILE" --touchnx "$TN" --deps "$DEPS" \
  --shaders "$R/shaders.img" --jobs 4 > "$EXP/build.log" 2>&1
```

上面命令构建 S1。复现 T1 时仅去掉 `saturated_lights`，从同一原配对包开始，输出到新的实验目录。两包各自采集和配对，不能互换清单。

先看 `variant/tuning.json`。本机按 SPIR-V 内容摘要匹配后，基础库改动 5 项，补充库改动 62 项，缺失 6 项保留原程序。已改动程序的原始编译、链接结果必须能复现旧 AIR。所有其他程序要核验最终指令。工具只归一化编译器版本和匿名类型编号。改写后的程序仍需实测画面和读回。不要把此图形包作为正式版发布。

```zsh
run_late_case() {
  local folder="$1" run="$2"
  shift 2
  python3.12 -B tests/mac_velocity.py run --work "$W" --arm A --rom "$ROM" \
    --shaders "$R/shaders.img" --bundle "$folder" --run-dir "$EXP/$run" \
    --late-combat "$@" > "$EXP/$run.out" 2>&1
}
run_late_case "$R/Game" first --capture-pso
HOME="$EXP/home" python3.12 -B tests/mac_retune.py --pair-only \
  --image "$R/shaders.img" --bundle "$R/Game" --cache "$CACHE" \
  --profile "$PROFILE" --touchnx "$TN" --out "$EXP/paired" \
  --capture "$EXP/first/pso_seed_capture.tsv"
run_late_case "$EXP/paired/Game" repeat
run_late_case "$EXP/paired/Game" batch --batch-query-post
```

只接受本轮新写入且完整图形包编号匹配的采集。可重复给出 `--capture` 合并多次同包实采。同一图形包用 `--pair-only` 时会保留通过配对校验的旧清单行，合并后再核对导出和阶段。重编图形包时重新采集。第二阶段重新生成 Game 目录，复用原图形包。上面三轮共用缓存，后两轮不能说明全新缓存的预热效果。每轮分别看 `run_ok`、`raw_720`、76 次相对输入确认及末帧。报告真实新绘制、像素变化、Metal 输出与 1% low，禁止用开场或插帧数代替实战成绩。

## 训练并复测来宾 CPU 优化

从上节已配对的 S1 继续，沿用已核验的同卷实验目录和 `run_late_case`。训练只在 Mac 跑，优化版可在两端编译。下面两次构建各用新的工作目录，共享同一份游戏和图形包。它们的项目管线缓存各自独立，分别统计冷跑和热跑。用同一路径重建时仍需记录实际程序摘要。

```zsh
(
  unset G3_AOT_PROFILE
  W="$EXP/train/_ios-arm64-build"
  mkdir "$EXP/train" "$EXP/pgo"
  python3.12 -B tests/mac_velocity.py build --train-aot --control-only --work "$W" \
    --resources "$RES" --profile "$PROFILE" --touchnx "$TN" --deps "$DEPS" \
    --shaders "$R/shaders.img" --jobs 4 > "$EXP/train/build.log" 2>&1
  run_late_case "$EXP/paired/Game" counters
)
```

检查 `counters/summary.json` 的输入确认、绘制量和末帧。收集计数会明显减慢游戏。若训练结束时已进入死亡菜单，可用同一训练程序在新目录去掉 `--late-combat` 重采。实测这次短训练仍在交战。下例第二段使用原目录，重采时把 `counters` 换成实际选中的目录。最终优化版和对照版测速都保留 `--late-combat`。

```zsh
(
  export G3_AOT_PROFILE="$EXP/counters/guest.profdata"
  test -s "$G3_AOT_PROFILE"
  test -s "${G3_AOT_PROFILE}.json"
  W="$EXP/pgo/_ios-arm64-build"
  python3.12 -B tests/mac_velocity.py build --control-only --work "$W" \
    --resources "$RES" --profile "$PROFILE" --touchnx "$TN" --deps "$DEPS" \
    --shaders "$R/shaders.img" --jobs 4 > "$EXP/pgo/build.log" 2>&1
  unset G3_AOT_PROFILE
  run_late_case "$EXP/paired/Game" pgo-cold
  run_late_case "$EXP/paired/Game" pgo-warm
)
```

只把 `pgo-cold` 和 `pgo-warm` 用于独立优化版验证。训练轮开销很高。保留 `guest.profdata` 和同目录的 `guest.profdata.json` 供后续本机构建，详情见 [Play 的编译设置](../packaging/ios/PLAY.md#optional-guest-cpu-profile)。下面的运动矢量对照另用最初包含 A 和 B 的工作目录。

## 后段固定帧回放

`84e2758` 起，开场按游戏提交的七个 DCB 序列识别前奏，适用于[直接深度读取](metal-direct-depth.md)减少主机渲染通道后的版本。沿用上面的配对目录和 `run_late_case`，另建 Mac 诊断程序。下面先用原版对原版检查[深度测试的颜色隔离和附件](metal4-battle-ab.md#light-cache-m2-20261230)。若要带训练记录，只在构建前设置已核验的 `G3_AOT_PROFILE`。

```zsh
(
  mkdir "$EXP/fixed"
  W="$EXP/fixed/_ios-arm64-build"
  G3_EOP_PROBE_BUILD=1 python3.12 -B tests/mac_velocity.py build --control-only \
    --work "$W" --resources "$RES" --profile "$PROFILE" --touchnx "$TN" \
    --deps "$DEPS" --shaders "$R/shaders.img" --jobs 4 > "$EXP/fixed/build.log" 2>&1
  run_late_case "$EXP/paired/Game" late-aa --fixed-control depth-aa --fixed-window 2130 28 24 1
)
```

核对 `late-aa/summary.json` 的 `run_ok`、`fixed_replay` 和 24 个作业的附件字节数。四个参数依次是相对首个大作业的偏移、步长、帧数和每帧的四次回放组数。省略 `--fixed-window` 时，普通窗口从 +675 开始，后段从 +2115 开始。固定回放要求固定 720p、关闭动态分辨率及 GPU 分阶段采样。重复绘制会改变整窗吞吐量，用普通构建另测实战 FPS。

原版对原版通过后，在同一次诊断构建里用 `W="$EXP/fixed/_ios-arm64-build" run_late_case "$EXP/paired/Game" late-ab --fixed-control depth --fixed-window 2130 28 24 2` 做配对。实测 24 帧中 23 帧直接读取更快，平均每帧少 0.174 ms GPU 时间。附件及最终输出检查均通过。这个收益已经包含在主线四轮热跑内。

## 对照顺序

```zsh
run_velocity_case() {
  python3.12 -B tests/mac_velocity.py run --work "$W" --arm "$1" \
    --rom "$ROM" --bundle "$BUNDLE" --shaders "$SHADERS" \
    --run-dir "$EXP/$2" --gpu-every "$3" "${@:4}" > "$EXP/$2.out" 2>&1
}
run_velocity_case A probeA 13
run_velocity_case B probeB 13
```

先查两组的 `play.log`、`summary.json` 和末帧截图。确认 `msaa=1`、`motion_blur=0`、1280×720 固定、无插帧、读回正常。核对 `[gnm-program]` 中的 `d0b03eebc03ffde3`、`d5294e78f998dd83`，检查实测总绘制数和通道耗时，不能只看通道首个程序。若两组都没有这类工作，先查版本、场景和生产函数命中。若有画面、查询、读回错误，停止性能对照，保留失败日志。

```zsh
run_velocity_case A a1 0
run_velocity_case B b1 0
run_velocity_case B b2 0
run_velocity_case A a2 0
```

单独复测正式路径的帧率档位时只用 A。下列两轮分别测试动态 120 档和不限帧固定 432p，逻辑输出仍为 1280×720。核对 `Metal 4 scene` 切换日志和 `summary.json` 的 `run_note`。不要把这两轮放进上面的运动矢量 A/B。

```zsh
run_velocity_case A adaptive120 0 --adaptive-fps 120
run_velocity_case A fixed432 0 --height 432
```

- 对每轮单独检查 `run_ok`、锚点、手柄确认、`raw_720`。窗口需有 720 次新绘制、720 次像素变化、720 次 Metal 输出、0 生成。对比 GPU 覆盖、GPU 空档、每帧绘制数、实际新绘制 FPS 与 1% low，保留冷、热和反序复测。脚本检测菜单后发输入，若菜单信号缺失应检查录像和日志。
- 这是实战输入对照，时序和镜头会变化。**仍需固定相同的绘制序列验证画面**。检查相机快速移动、翻滚、透明物体、过场、暂停和重新开启动态模糊。核对相同输入的颜色、深度、模板、查询与外部可见读回。不要用不同进度的末帧截图证明逐像素等价。
- 把结果和复现元数据写入 [实验记录](metal4-battle-ab.md)。实际测到主线 A 的 FPS 时另记 [主线账本](main-fps-ledger.md)。核验后把日志与简要结果保存到实验目录之外，按 AGENTS.md 清理本次临时输出。只提交不含游戏数据的代码和结论。
