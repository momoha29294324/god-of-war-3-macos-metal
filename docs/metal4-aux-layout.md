# Metal 4 着色器常量布局与校验

2026-12-26，关联 [Issue #1](https://github.com/devinhurry/gow3-macos-arm64/issues/1)。
代码从 `0c88cc3` 起使用布局版本 1。已有 `shaders-21c732.img` 可直接复用。
构建应用时从库中提取布局，生成新的 `Pair.plist` 并随应用签名。旧配对文件需要重新生成。

**每种布局只定义一次。编译时核对字段，选定函数后确定写法，绘制时只填本次的值。**
从 GNM 状态和渲染目标取得视口、尺寸及资源。布局由着色器生成方式和实际编译产物决定。
新游戏若沿用已有布局，就能复用写入代码。新增布局只需在对应转换器及其宿主接口中定义和验证。

## 为什么要分开处理布局和函数

同一个 `AuxData` 名称、同一个 Metal 缓冲区槽位，甚至同一个库内，都能出现不同布局。
在 `21c732` 中逐个反汇编主库和补充库的 AIR 函数，按参数槽位、结构体大小、对齐和
完整成员记录分组，得到如下结果。两种结构体都位于槽位 0，均要求 16 字节对齐。

| 函数声明 | 主库 | 补充库 | Metal 结构体大小 | 关键字段的字节偏移 |
|---|---:|---:|---:|---|
| 带场景尺寸的转换布局 | 1,249 | 364 | 656 | 物理尺寸 124，逻辑尺寸 128，逻辑图像尺寸数组 132 |
| PS4Recomp 的 GCN 布局 | 0 | 1 | 288 | 缓冲区长度数组 56 |
| 未声明 `AuxData` | 114 | 73 | — | 其他参数照常按各自的绑定处理 |

统计单位是两个库的 1,801 个函数条目，包含两库间的同名条目。没有统计
`prebake.bin` 内的特化库、独立显示库或现场编译结果。声明某个字段也不等于读取了它。
这组数据足以支持相同布局共用写法，未来遇到新布局要单独验证。

复核时用 [metal_exports.py](../packaging/ios/metal_exports.py) 的 `_records` 分别列出
`guest.metallib` 和 `native.plist` 中 `library` 的条目，再用 `metal-opt -S` 读取每个条目的 AIR。
对 `air.arg_type_name` 为 `AuxData` 的参数，比较 `air.location_index`、`air.arg_type_size`、
`air.arg_type_align_size` 和解引用后的 `air.struct_type_info` 全部成员。缺失成员信息应单独报错。

首战旧代码按 32 位字下标 29、30 写入尺寸，实际覆盖了 `buf_offsets2` 的后四字节和
`motion_param`。着色器读取的 `scene_size` 和 `logical_scene_size` 位于 31、32，仍然为零。
每一笔写入都在分配范围内，单查越界发现不了这类错误。

注意区分字段占用的空间、Metal 要求的大小和宿主分配的空间。
[转换器的 PushData](../gpu/shadps4/shader_recompiler/resource.h) 有 644 字节有效数据，
Metal 对齐后为 656 字节，[宿主](../packaging/ios/GuestAux.h) 为它预留 768 字节。
强制三个大小相等会误报，只检查容量又会漏掉[首战场景尺寸写错字段](ios-shadow-handoff-20261226.md)。
核对时要明确哪些字段打包在一起。例如宿主的 40 字节缓冲区偏移表在 Metal 中拆成
两个 `uint4` 和一个 `uint2`。按这种映射核对类型、偏移、数组长度和步长，再检查绑定地址对齐、容量和相邻区域的边界。

## 两个仓库各解决什么问题

### ps4-native-mac 让调用方按字段写值

GCN 编译器公开 [gcn_push_data](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/3rdparty/gcn-recompiler/include/gcn_recompiler.h#L592-L604)，
[绘制代码](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/pkg/runtime/modules/libSceGnmDriver/ps4_gnm_draw.mm#L5623-L5629)
直接写 `pd.buf_sizes[bb.buffer_slot]`。[编译期检查](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/3rdparty/gcn-recompiler/src/api/gcn_recompiler.cpp#L1671-L1672)
确认长度表偏移，[提交前](https://github.com/manjarqo/ps4-native-mac/blob/40062a1a9fb4dfa06d14e2a4447f8800ec963181/pkg/runtime/modules/libSceGnmDriver/ps4_gnm_push_data.h)将 280 字节补齐到 288。

本项目的[几何绘制](../packaging/ios/Geometry.inc)和[计算](../packaging/ios/Compute.inc)
原来有四处写 `14+i`。现在共用 `g3GcnBufferSize`，按 GCN 编号写入 `buf_sizes[slot]`，
并检查下标和字节数。[图形](../packaging/ios/LiveShader.cpp)和[计算](../packaging/ios/ComputeShader.cpp)
转换时还会确认槽号与下标相等。

### nxnative 让打包工具和宿主共用定义

宿主包含 [dmsh_abi.h](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/dmsh_abi.h)，
[离线工具](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/tools/dmsh_abi.py)严格读取同一份定义，修改布局会改变构建指纹。
[着色器反射信息](https://github.com/seedds/nxnative/blob/0c679a982d70d043a5d824ca625557f18e237d4c/dm/gfx/nvn/nvn_refl.m)
在加载时转成绑定记录。我们用 [BindingPlan](../packaging/ios/BindingPlan.h) 缓存资源绑定信息和验证过的布局编号。

PS4 的寄存器和描述符继续按 GNM 解释。nxnative 的 NVN 驱动常量表无需引入。
通用性来自共享布局规则和绑定流程。游戏专用的分辨率策略、图像尺寸和材质选择留在调用侧。

## 从编译到绘制

1. [字段表](../gpu/shadps4/shader_recompiler/aux_layout.h)给出成员名、类型、偏移、数组长度和宿主成员。
   [SPIR-V 生成器](../gpu/shadps4/shader_recompiler/backend/spirv/spirv_emit_context.cpp)
   从表中取场景布局的字段名和偏移。[GuestAux.h](../packaging/ios/GuestAux.h) 用编译期断言检查成员位置及容量。
   [GcnAux.h](../packaging/ios/GcnAux.h) 还会核对外部编译器的 `gcn_push_data`。
2. [打包工具](../packaging/ios/aux_layout.py)读取同一份定义，逐个核对 AIR 中的成员、类型、数组步长、对齐和大小。
   `Pair.plist` 的 `aux_layouts` 保存版本、库摘要和按库、阶段、入口名索引的编号。
   0 表示该函数无此块，1 表示场景布局，2 表示 GCN 布局。普通计算参数也能占用槽位 0。
   [包校验](../packaging/ios/shader_package.py)从实际库独立重建并比较表，挂载时检查版本和库摘要。
   缺少入口会在使用时失败，不能当作编号 0。布局版本参与管线缓存标识。
3. [绘制代码](../packaging/ios/Geometry.inc)先选库、别名、裁剪和特化变体，再按实际入口取布局，
   将编号写入管线的绑定计划。绘制时按计划填值，资源描述符格式不再决定常量布局。
   固定后处理和计算路径各自检查所选入口，限制为能处理的布局。
4. GCN 的预编译特化库、设备缓存和首次编译都可能使用 `g3_live` 入口。
   新翻译先核对 SPIR-V [成员偏移和步长](https://github.com/KhronosGroup/SPIRV-Cross/blob/aa217aeb6c9f0ace7a0ab233b28807edf45eb165/spirv_cross.hpp#L506-L507)。
   创建对应管线时，[宿主](../packaging/ios/AuxBinding.h)用 [Metal 4 类型反射](https://developer.apple.com/documentation/metal/mtl4shaderreflection)
   核对最终布局，随管线或计算特化缓存结果。新特化需重新验证。完整离线审计还检查 `prebake.bin` 中的特化库。

## 扩展和验证

当前 AOT 配置使用相同的物理和逻辑尺寸，`g3GuestDimensions` 接受两组独立宽高。
图像尺寸按统一描述符编号索引，GCN 长度按缓冲区编号索引。新增着色器若使用现有布局，无需增加游戏或材质 ID 分支。
引入新布局时需更新字段表、版本、写入函数、打包与运行时验证，并重新生成配对文件。

[AIR 单测](../tests/test_ios_aux_layout.py)覆盖同名同槽的不同布局、无参数、偏移回退、数组步长、类型和对齐错误。
[Metal 绑定测试](../tests/mac_binding.m)检查写入的实际字节和参数生命周期。
另见[首战阴影对照](ios-shadow-stencil-opval-20261226.md)和[重构后的 Mac 回归](metal4-aux-regression-20261226.md)。
