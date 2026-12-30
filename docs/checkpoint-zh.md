# 从已有进度制作《战神 III》练习存档

用 [scripts/checkpoint.py](../scripts/checkpoint.py) 把一个自动档或手动档另存成独立的手动槽。最稳的办法是先在游戏里触发目标附近的自动保存，等写入结束，退出游戏，再复制存档。这样会保留难度、装备、机关、过场和战斗进度。只改槽名和标题时，`SAVEDATA` 逐字节保留。

脚本用 Python 3.10+ 标准库，在仓库根目录运行。已用 CUSA01740 01.00 的 Play 存档测试。输入需要是 Play 可读取的明文目录或 ZIP，不支持直接读取主机的加密备份。

## 把自动存档做成手动槽

先备份整个 `save/`。在已确认挂载的游戏盘上准备两个独立目录，分别保存输入副本和成品。不要在游戏正在使用的目录、Git 仓库或 iCloud 同步目录生成文件。以下示例中的 `SAVE` 指向备份的 `save/`，`OUT` 指向已存在的成品目录。请替换为本机的绝对路径。

```sh
SAVE="/Volumes/游戏盘/存档备份/save"
OUT="/Volumes/游戏盘/练习存档"
python3 scripts/checkpoint.py list "$SAVE"
python3 scripts/checkpoint.py inspect "$SAVE/AUTOSAVE"
```

检查输出的 `area`、`camera`、`xyz`、`label` 和 `detail`。同一区域可能有多个进度点。下面是 Mac ARM64 Play 实测的一条简单难度路线，可用来挑选底档。

| 区域 | 镜头 | 进度 |
| --- | --- | --- |
| `WAD_Pos350` | `RCM_CamGGR55` | 阿瑞斯的坟墓，前往大门 |
| `WAD_Pos350` | `RCM_CamGGR60` | 开门打第二只水马前 |
| `WAD_Pos600` | `RCM_CamTGS40` | 进入盖亚心脏，石块机关尚未解开 |
| `WAD_Pos650` | `RCM_CamZRW20` | 解谜后越过第一个抓钩，抵达上层 |
| `WAD_Pos700` | `RCM_CamZRW40` | 通往波塞冬的最后一段攀爬 |
| `WAD_Pos800` | `RCM_CamFAC11` | 波塞冬本体开战，自动档标题含 `Poseidon` |

选一个未使用的 `SD-年月日时分秒`（12 位数字，每项两位）。下面先预览，再写入。将两次命令放在不同步骤执行，以便核对 `source` 和 `result`。

```sh
SLOT="SD-$(date +%y%m%d%H%M%S)"
DEST="$OUT/$SLOT.zip"
python3 scripts/checkpoint.py create "$SAVE/AUTOSAVE" "$DEST" \
  --slot "$SLOT" --label "波塞冬前 · 盖亚心脏"
```

确认预览里两个 `sha256` 相同，且 `written` 为 `false`。再运行下面的命令。

```sh
python3 scripts/checkpoint.py create "$SAVE/AUTOSAVE" "$DEST" \
  --slot "$SLOT" --label "波塞冬前 · 盖亚心脏" --apply
python3 scripts/checkpoint.py inspect "$DEST"
```

- 源目录旁必须有同名的 `.sce_sys` 目录，内含 `param.bin` 和 `icon0.png`。脚本只打包这两个文件和槽内的 `SAVEDATA`，不复制 `USERDATA`。标题最多 127 个 UTF-8 字节，省略时沿用原值。
- 单槽 ZIP 可直接替换上述输入路径。多槽 ZIP 先运行 `python3 scripts/checkpoint.py list 存档.zip` 查看各槽的地点和标题。把选中条目的 `path` 传给 `inspect` 和 `create`，例如 `--select savedata/1/CUSA01740/SD-261213014530`。
- 输出必须是新文件。脚本在目标目录写临时包，读回核对后通过硬链接发布。目标卷须支持硬链接（例如 APFS）。遇到文件已存在、未知布局或磁盘错误即退出。请先解决错误，再重试。

## 导入和验收

1. 彻底退出游戏。解压 ZIP，把同级的 `SD-…` 和 `SD-….sce_sys` 两个目录一起放进存档目录，避免多套一层目录。若任一名称冲突，重新选槽打包。显式使用 `--slot AUTOSAVE` 会生成自动槽包，导入前尤其要注意保留旧自动档。
2. iPhone 完整版和精简版用「文件 → 我的 iPhone → 战神 III → save」，开场版用 `opening/save/`，目标关卡需包含在已安装的资源里。Mac Play 的隔离测试目录为对应用户根下的 `savedata/1/<游戏编号>/`。
3. 启动后选「加载游戏」，按标题和难度选手动档。确认人物落地、镜头正常、机关能触发，继续到下一次自动保存，退出并重读。保留验证通过的 ZIP 并记录游戏版本、位置和 `sha256`。

## 实验功能：同一场景内改出生位置

只在隔离副本中试。先用 `inspect` 记录源槽的 `sha256`（对应 `SAVEDATA`，不是 ZIP）和原坐标。优先使用同一场景、同一事件阶段已实测能站立的位置。下面的 `HASH`、`X`、`Y`、`Z` 要先设为实际值。预览后确认无误，才在末尾加 `--apply`。

```sh
python3 scripts/checkpoint.py create "$SAVE/AUTOSAVE" "$OUT/position-test.zip" \
  --slot "SD-$(date +%y%m%d%H%M%S)" --label "位置试验" \
  --expect-sha256 "${HASH:?填写源档哈希}" --at "${X:?}" "${Y:?}" "${Z:?}"
```

脚本按记录长度定位一到两个镜头目标和角色位置，给它们加同一段位移，保留朝向、场景、镜头编号和剧情状态。哈希不匹配就停止。它不检查碰撞和资源是否已加载。成功生成 ZIP 只说明文件读回一致。

实测从盖亚心脏入口越过深坑后，游戏才加载了 `Pos700`。直接把入口档的坐标挪到上层远端，读档时仍只加载了 `Pos600` 和 `Pos650`，角色会跌出场景。要做后续 Boss 战前档，应先取得对应进度的源档。

## 回归测试

```sh
python3 -B -m unittest discover -s tests -p 'test_checkpoint.py' -v
```

测试只用合成数据。请勿将真实存档、生成的 ZIP 或游戏数据提交到 Git。
