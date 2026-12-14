# scripts/dev：window.py 拆分与证明（M2）

这套脚本只在**搬运** window.py 时使用，不属于运行时，也不进入测试套件。

## 前置

- 仓库根目录执行；Python 3.13（与 `requirements.txt` 同一套依赖）。
- 需要 PySide6（只有 `dump` / 截图比较会用到 Qt，其余是纯 AST）。
- `window_split.py` 的输入必须是**单体** window.py（拆过一次后会校验失败，这是有意的）。

## 1. 拆分

```sh
# 从基线取出单体文件（不要依赖当前工作树）
git show <基线提交>:vmgui/console/window.py > vm/scratch/window_base.py

# 只检查：打印每个模块行数、方法归属，不写文件
python scripts/dev/window_split.py --source vm/scratch/window_base.py --check

# 真写：覆盖 vmgui/console/window*.py 与 vmgui/console/pages/*.py
python scripts/dev/window_split.py --source vm/scratch/window_base.py --write
```

脚本的输入假设全部**显式校验**，任何一条不满足就退出（不会写半套文件）：

- 顶层必须有 `class ConsoleWindow`，以及 `UiBridge / Item / StatusInput / StatusBadge / _EmptyPane`；
- 必须存在 `set_kind / status_items / _diag_entries / _crop_tooltip / parse_bt_report / parse_snd_report / snd_report_cmd`；
- `ConsoleWindow` 的**每个方法必须恰好归属一个模块**：新增方法不加进映射会报
  「这些方法没有归属」，同名映射到两个模块会报重名；
- 任一模块超过 900 行就报错。

模块划分：`window.py` 只留装配/生命周期与 `closeEvent/keyPressEvent/keyReleaseEvent`；
`window_bwrap.py`（`BwrapMixin`）放 bwrap 六个方法；其余按状态栏/工具条/动作/画面与六个页面分。
`ConsoleWindow` 的基类顺序由脚本固定，`vmgui/tests/test_window_structure.py` 会守住这个 MRO。

## 2. 证明（搬运当下）

```sh
# P1：AST 函数集合与函数体哈希（基线 vs 拆分后的模块）
python scripts/dev/window_split_proof.py p1 --baseline vm/scratch/window_base.py

# P2：公开名字存在，且 re-export 是同一个对象
python scripts/dev/window_split_proof.py p2

# P5：每个模块在全新解释器里单独 import + 依赖图
QT_QPA_PLATFORM=offscreen python scripts/dev/window_split_proof.py p5

# P3：窗口结构 dump（在 HEAD 的 worktree 与拆分后的工作树各跑一次，再 diff JSON）
QT_QPA_PLATFORM=offscreen python scripts/dev/window_split_proof.py dump --out vm/scratch/window_work.json
```

P4 用 `vmgui/tests/render_console_shots.py` 分别在 HEAD worktree 与工作树渲染
（`--scale 1.0` / `--scale 1.5`），再用下列脚本比较：

```sh
python scripts/dev/window_render_compare.py --head1 <HEAD run1> --head2 <HEAD run2> --work <工作树>
```

口径：HEAD 自己跑两遍的差异作为「活读数噪声」，工作树只允许在噪声字节上不同。

## 3. 长期守卫

函数体哈希**不进**测试套件；长期只保留结构性约束：

```sh
QT_QPA_PLATFORM=offscreen python -m unittest vmgui.tests.test_window_structure
```

它检查：公开名字与对象身份、没有模块 import `window.py`、单模块 ≤900 行、
mixin 之间无同名方法、MRO 固定、信号/槽清单固定、每个 mixin 的方法名清单固定。
