# Canvas 规范（生成 / 更新 / 校验）

本文件说明 `scripts/canvas_tool.py` 的输入输出，以及“什么算一张合格的工作流 canvas”。

## 1. Obsidian canvas 基本结构

`.canvas` 是 UTF-8 JSON：

```json
{
  "nodes": [
    {
      "id": "input_target",
      "type": "text",
      "text": "# 输入：目标 PDF\n- 只读\n- 统计页数",
      "x": 0,
      "y": 0,
      "width": 420,
      "height": 160,
      "color": "1"
    },
    {
      "id": "group_input",
      "type": "group",
      "label": "输入",
      "x": -28,
      "y": -58,
      "width": 476,
      "height": 246
    }
  ],
  "edges": [
    {
      "id": "e_input_check",
      "fromNode": "input_target",
      "fromSide": "right",
      "toNode": "check",
      "toSide": "left",
      "label": "输入就绪"
    }
  ]
}
```

### 节点类型

| type | 必填 | 说明 |
|---|---|---|
| `text` | `text`, `x`, `y`, `width`, `height` | 指令/说明节点；`text` 支持 Markdown |
| `group` | `label`, `x`, `y`, `width`, `height` | 语义容器；后绘制的节点在上层 |
| `file` | `file` | 指向仓库内文件；相对 canvas 所在目录 |
| `link` | `url` | 外部链接 |

可选 `color`：`"1"` 红、`"2"` 橙、`"3"` 黄、`"4"` 绿、`"5"` 青、`"6"` 紫。
不要写未定义字段；Obsidian 会忽略，但可能影响其他工具。

### 连线

- `fromNode` / `toNode` 必须是已存在节点 id；
- `fromSide` / `toSide`：`left` / `right` / `top` / `bottom`；
- `label` 写条件或产出（如“核查通过”“用户说归档”），不要空着；
- 同一对节点不要重复连线；自环/环要显式说明。

### 与 canvas-skill 的兼容

`canvas-skill/scripts/parse_canvas.cjs` 会把：

- 每个 `text` 节点当**硬约束**逐条执行；
- `group.label` 含“全局/约束/规则”时，视为贯穿全流程；
- `edge.label` 当条件/产出；
- `file` 节点要求实际打开。

因此生成的 canvas 必须：

1. 每个关键步骤独立 `text` 节点，不要把多条规则挤成一句；
2. 全局约束单独一个节点，放在 `全局约束` 分组；
3. 每条边有 label；
4. 不生成悬空边、重复 id。

生成后自检：

```bash
python scripts/canvas_tool.py validate "工作流.canvas"
node "<canvas-skill>/scripts/parse_canvas.cjs" "工作流.canvas"
```

## 2. spec 格式（`create --spec`）

`canvas_tool.py create` 接收一个更简单的 JSON，自动布局、估算高度、生成分组框和边方向。

```json
{
  "title": "工程图纸PDF水印签章工作流",
  "nodes": [
    {
      "id": "goal",
      "text": "# 任务目标\n给施工图 PDF 加水印与签章。\n- 原文件只读\n- 输出另存",
      "group": "目标",
      "color": "4",
      "width": 420
    },
    {
      "id": "input",
      "text": "# 输入：目标 PDF\n- 统计页数、尺寸、旋转\n- 识别图框/签字栏",
      "group": "输入",
      "color": "1"
    },
    {
      "id": "check",
      "text": "# 核查\n1. 页数一致\n2. 签章位置正确\n3. 像素对比无越界",
      "group": "处理",
      "color": "2"
    },
    {
      "id": "out",
      "text": "# 产出\n- `<原文件名>_成果.pdf`\n- `处理报告.md`",
      "group": "产出",
      "color": "5"
    }
  ],
  "edges": [
    {"from": "goal", "to": "input", "label": "明确范围"},
    {"from": "input", "to": "check", "label": "处理完成"},
    {"from": "check", "to": "out", "label": "核查通过"}
  ],
  "groups": [
    {"id": "g_goal", "label": "目标", "color": "4"},
    {"id": "g_input", "label": "输入", "color": "1"},
    {"id": "g_process", "label": "处理与核查", "color": "2"},
    {"id": "g_out", "label": "产出", "color": "5"}
  ]
}
```

字段：

| 字段 | 必填 | 说明 |
|---|---|---|
| `title` | 否 | 用于默认输出名 |
| `output` | 否 | 输出路径；也可用 `--output` |
| `nodes[].id` | 否 | 缺省自动 `node_N`；重复会自动加后缀 |
| `nodes[].text` | 是 | Markdown 文本 |
| `nodes[].group` | 否 | 分组 id 或 label；未定义的组会自动建 |
| `nodes[].width` | 否 | 220–820，默认 420 |
| `nodes[].height` | 否 | 缺省按文本估算 |
| `nodes[].x/y` | 否 | 显式坐标；不填则自动布局 |
| `nodes[].color` | 否 | 1–6；非法值回退为 4 |
| `edges[].from/to` | 是 | 节点 id |
| `edges[].label` | 否 | 强烈建议填写 |
| `edges[].fromSide/toSide` | 否 | 缺省按相对位置推断 |
| `groups[].id/label` | 是 | 分组定义；`color` 可选 |

### 自动布局

- **每组一列**：分组框不会互相覆盖；组内节点按 spec 声明顺序纵向排列；
- 组顺序：名称含“全局/约束/规则”的组固定最左；其余按成员的平均拓扑深度排序，同深度按 spec 顺序；
- 列宽 = 组内最大节点宽 + 56；组间距 90；行距 44；
- 未分组节点放最后一列，按拓扑深度排列；
- 分组框包住成员，四周留 28；顶部留 58 放 label；
- 边方向：左右优先，其次上下；
- 文本高度：按 14px 字号、CJK 宽度 2、ASCII 宽度 1 估算，避免截断；
- 显式 `x/y` 的节点保持原位，分组框按实际坐标包住成员。

布局不完美时，可以：

1. 在 spec 里给关键节点写 `x`/`y`，其余自动排；
2. 生成后用 Obsidian 手工拖动，再保存；
3. 调整 `width` 让长文本更矮。

## 3. 更新已有 canvas（`append`）

```bash
python scripts/canvas_tool.py append \
  --canvas "工程工作流.canvas" \
  --text "- 成果文件必须保留可编辑源文件`n- 签章不得缩放" \
  --link-to check,out
```

行为：

1. 找 `--node-id`（默认 `requirements`）；
2. 没有就找标题以 `# 新增要求与约束` / `# 新增要求` / `# 全局约束` 开头的节点；
3. 还没有就新建一个，放在最左侧或最下方，橙色 (`2`)；
4. 按 `## YYYY-MM-DD` 分节追加 `- 条目`；
5. 完全相同的条目跳过，不重复；
6. `--link-to` 给受影响节点加 `约束/要求` 边；
7. 修改前备份到 `.guidang/canvas_backup/<时间戳>_<文件名>`；
8. 写前重新估算高度，写后校验；校验失败不覆盖原文件。

### 新要求怎么写

好：

```
- 成果 PDF 必须保留可编辑源文件，目录 `02_成果文件/可编辑源/`
- 签章按 1:1 叠加，不得缩放；旋转页先反旋转
- 第 56、155 页原表只有“编制/复核”，不补“审核”
```

差：

```
- 注意质量
- 按之前说的做
- 有问题再说
```

每条要求应能回答：**对谁、做什么、达到什么判据、例外是什么**。

## 4. 没有 canvas 时生成什么

`archive` 在无 canvas、无 spec 时会生成兜底工作流。兜底结构：

| 节点 | 内容 |
|---|---|
| `goal` | 任务目标、交付物、归档目标 |
| `inputs` | 本次 `01_目标文件` + `03_源文件` 清单 |
| `constraints` | 原文件只读、不覆盖、顺序、本次追加要求、脚本/核查记录 |
| `process` | 按实际脚本/步骤执行，中间结果放 `07_过程文件` |
| `verify` | 数量/命名/关键结果/清单/异常五项核查 |
| `outputs` | 本次 `02_成果文件` 清单 |
| `archive` | 归档目录、七分类、合并规则、清单/索引 |

边：`goal→inputs→process→verify→outputs→archive`，`constraints→process/verify`。
分组：目标与约束 / 输入 / 处理与核查 / 产出与归档。

兜底版只保证“有图可循”。如果对话里有明确的页级规则、参数、例外，**必须**手写 spec 增补，
否则 canvas 不能反映真实工作流。

## 5. 质量清单

生成/更新后逐项检查：

- [ ] 节点 id 唯一；边端点都存在；
- [ ] 每条边有 label；
- [ ] 全局约束单独成组，且组名含“全局/约束”；
- [ ] 每个关键步骤有独立节点，含动作 + 判据；
- [ ] 输入节点写明文件用途和只读要求；
- [ ] 产出节点写明确切文件名/目录；
- [ ] 核查节点写可验证的判据（页数/坐标/金额/像素/数量）；
- [ ] 归档节点写触发词与目录规则；
- [ ] 没有重叠遮挡（`inspect` 告警 <35%）；
- [ ] `validate` 通过，`parse_canvas.cjs` 能解析；
- [ ] 新要求有时间、来源、去重；
- [ ] 原 canvas 已备份。

## 6. 常见故障

| 现象 | 原因 | 处理 |
|---|---|---|
| 打开 canvas 空白 | JSON 语法错 / 顶层不是对象 | `validate` 看错误；从备份恢复 |
| 节点叠在一起 | 显式坐标冲突 | 删掉冲突节点的 `x/y` 重新生成 |
| 文字被截断 | 高度估算偏小 | 增大 `height` 或 `width` |
| 边连不上 | id 拼错 / 节点被删 | `validate` 会列出悬空边 |
| 分组框不包住节点 | 手工移动后未更新 group | 在 Obsidian 里拖动分组框，或重新生成 |
| 中文乱码 | 文件不是 UTF-8 | 用脚本重写；不要用 GBK 保存 |
| `append` 说内容已存在 | 条目完全重复 | 正常，不重复追加 |
| `append` 校验失败 | 原文件结构本来就有错 | 先 `validate` 修原文件；备份保留 |

## 7. 最小合格示例

```json
{
  "title": "任务工作流",
  "nodes": [
    {"id": "goal", "text": "# 目标\n完成 X，交付 Y。", "group": "目标", "color": "4"},
    {"id": "constraints", "text": "# 全局约束\n- 原文件只读\n- 不覆盖", "group": "目标", "color": "2"},
    {"id": "input", "text": "# 输入\n- `a.pdf`：只读", "group": "输入", "color": "1"},
    {"id": "step", "text": "# 处理\n1. 读取\n2. 生成 `b.pdf`", "group": "处理", "color": "3"},
    {"id": "check", "text": "# 核查\n- 页数一致\n- 关键位置抽查", "group": "处理", "color": "6"},
    {"id": "out", "text": "# 产出\n- `b.pdf`", "group": "产出", "color": "5"},
    {"id": "archive", "text": "# 归档\n用户说“归档”后执行。", "group": "产出", "color": "5"}
  ],
  "edges": [
    {"from": "goal", "to": "input", "label": "明确范围"},
    {"from": "input", "to": "step", "label": "输入就绪"},
    {"from": "constraints", "to": "step", "label": "约束贯穿"},
    {"from": "step", "to": "check", "label": "处理完成"},
    {"from": "check", "to": "out", "label": "核查通过"},
    {"from": "out", "to": "archive", "label": "用户说“归档”"}
  ],
  "groups": [
    {"id": "g1", "label": "目标", "color": "4"},
    {"id": "g2", "label": "输入", "color": "1"},
    {"id": "g3", "label": "处理", "color": "3"},
    {"id": "g4", "label": "产出", "color": "5"}
  ]
}
```
