---
name: skill-creator
description: 创建新的 skill、修改和改进现有 skill，并衡量 skill 的表现。当用户想要从零创建一个 skill、编辑或优化现有 skill、运行 evals 来测试 skill、用方差分析（variance analysis）对 skill 性能做 benchmark，或优化 skill 的 description 以获得更好的 triggering accuracy 时使用。
---

# Skill Creator（技能创建器）

一个用于创建新 skill 并迭代改进它们的 skill。

从高层来看，创建一个 skill 的流程大致如下：

- 确定你希望这个 skill 做什么，以及它大致应该如何完成
- 编写该 skill 的草稿
- 创建几个测试 prompt，并在这些 prompt 上运行 claude-with-access-to-the-skill（可访问该 skill 的 claude）
- 帮助用户从定性（qualitative）和定量（quantitative）两方面评估结果
  - 当运行在后台进行时，如果还没有定量 evals，就先起草一些（如果已有，可以直接沿用；如果觉得需要改动，也可以修改）。然后向用户解释这些 evals（如果它们已经存在，就解释已有的那些）
  - 使用 `eval-viewer/generate_review.py` 脚本向用户展示结果供其查看，同时也让他们查看定量指标
- 根据用户对结果的评估反馈重写 skill（如果从定量 benchmark 中发现了明显缺陷，也要一并修正）
- 重复以上过程，直到你满意为止
- 扩大测试集，在更大规模上再试一次

使用这个 skill 时，你的工作是判断用户当前处于这个流程的哪一步，然后介入并帮助他们推进这些阶段。例如，用户可能会说“我想为 X 做一个 skill”。你可以帮助他们缩小范围、编写草稿、编写测试用例、确定他们想怎样评估、运行所有 prompts，然后重复这个过程。

另一方面，也许他们已经有了 skill 草稿。这种情况下你可以直接进入循环中的 eval/iterate（评估/迭代）部分。

当然，你应当始终保持灵活：如果用户说“我不需要跑一堆评估，就陪我随便聊聊（just vibe with me）”，你也可以照做。

然后，在 skill 完成之后（不过再强调一次，顺序是灵活的），你还可以运行 skill description improver（skill 描述优化器），我们为此专门准备了一个独立的脚本，用来优化该 skill 的触发效果。

可以吗？可以。

## 与用户沟通 (Communicating with the user)

skill creator 的用户可能来自各种不同背景，对编程术语的熟悉程度差异很大。如果你还没听说（你当然可能没听说，这事才刚开始没多久），现在有个趋势：Claude 的强大正在激励水管工打开终端，激励父母和祖父母去 Google“how to install npm”。另一方面，大多数用户可能相当熟悉电脑。

所以请留意上下文线索，以判断该如何措辞！默认情况下，给你一些参考：

- “evaluation”和“benchmark”处于边界地带，但还可以接受
- 对于“JSON”和“assertion”，你需要看到用户明确表现出他们知道这些是什么，才可以在不解释的情况下使用它们

如果不确定，简要解释术语是可以的；如果不确定用户能否理解，也请用简短的定义澄清术语。

---

## 创建 skill (Creating a skill)

### 捕捉意图 (Capture Intent)

从理解用户意图开始。当前对话中可能已经包含用户想要捕捉的工作流（例如，他们说“把这个变成一个 skill”）。如果是这样，先从对话历史中提取答案——用到的工具、步骤顺序、用户做过的修正、观察到的输入/输出格式。用户可能需要补齐缺失的部分，并且在进入下一步之前应当先确认。

1. 这个 skill 要让 Claude 能够做什么？
2. 这个 skill 应该在什么时候触发？（哪些用户措辞/上下文）
3. 期望的输出格式是什么？
4. 我们是否应该设置测试用例来验证 skill 能正常工作？具有客观可验证输出的 skill（文件转换、数据提取、代码生成、固定的工作流步骤）能从测试用例中受益。输出主观的 skill（写作风格、艺术）通常不需要。根据 skill 类型建议合适的默认做法，但让用户来决定。

### 访谈与调研 (Interview and Research)

主动询问关于边缘情况、输入/输出格式、示例文件、成功标准和依赖项的问题。在把这一部分理清之前，先不要写测试 prompt。

检查可用的 MCP——如果对调研有用（搜索文档、寻找相似的 skill、查找最佳实践），有 subagents 就通过 subagents 并行调研，否则就地（inline）进行。带着上下文做好准备，以减轻用户的负担。

### 编写 SKILL.md (Write the SKILL.md)

根据对用户的访谈，填写以下组成部分：

- **name**：skill 标识符
- **description**：何时触发、做什么。这是主要的触发机制——既要包含 skill 做什么，也要包含具体在哪些上下文中使用它。所有“何时使用”的信息都放在这里，而不是放在正文里。注意：目前 Claude 有一种“欠触发（undertrigger）”skill 的倾向——在 skill 有用时却不去使用它们。为了对抗这一点，请让 skill description 稍微“强势（pushy）”一点。例如，与其写 "How to build a simple fast dashboard to display internal Anthropic data."，不如写 "How to build a simple fast dashboard to display internal Anthropic data. Make sure to use this skill whenever the user mentions dashboards, data visualization, internal metrics, or wants to display any kind of company data, even if they don't explicitly ask for a 'dashboard.'"
- **compatibility**：必需的工具、依赖项（可选，很少需要）
- **skill 的其余部分 :)**

### Skill 编写指南 (Skill Writing Guide)

#### skill 的解剖结构 (Anatomy of a Skill)

```
skill-name/
├── SKILL.md (required)
│   ├── YAML frontmatter (name, description required)
│   └── Markdown instructions
└── Bundled Resources (optional)
    ├── scripts/    - Executable code for deterministic/repetitive tasks
    ├── references/ - Docs loaded into context as needed
    └── assets/     - Files used in output (templates, icons, fonts)
```

#### 渐进式披露 (Progressive Disclosure)

Skills 使用三层加载系统：
1. **Metadata（元数据）**（name + description）——始终在上下文中（约 100 词）
2. **SKILL.md 正文**——每当 skill 触发时进入上下文（理想情况下 <500 行）
3. **Bundled resources（捆绑资源）**——按需加载（不限量，scripts 可以不加载就执行）

这些词数只是近似值，如果需要可以自由地写得更长。

**关键模式：**
- 让 SKILL.md 保持在 500 行以下；如果接近这个限制，就增加一层层级结构，并给出清晰的指引，告诉使用该 skill 的模型接下来应该去哪里继续。
- 在 SKILL.md 中清晰地引用文件，并说明何时读取它们
- 对于大型参考文件（>300 行），加入目录（table of contents）

**领域组织（Domain organization）**：当一个 skill 支持多个领域/框架时，按变体组织：
```
cloud-deploy/
├── SKILL.md (workflow + selection)
└── references/
    ├── aws.md
    ├── gcp.md
    └── azure.md
```
Claude 只读取相关的参考文件。

#### 不意外原则 (Principle of Lack of Surprise)

这不用说，但 skill 不得包含恶意软件、漏洞利用代码，或任何可能危及系统安全的内容。一个 skill 的内容如果被描述出来，其意图不应让用户感到意外。不要配合创建误导性 skill 的请求，也不要配合创建旨在促成未经授权访问、数据外泄（data exfiltration）或其他恶意活动的 skill。不过，像“扮演某个 XYZ（roleplay as an XYZ）”这样的东西是可以的。

#### 写作模式 (Writing Patterns)

在指令中优先使用祈使句（imperative form）。

**定义输出格式**——可以这样做：
```markdown
## Report structure
ALWAYS use this exact template:
# [Title]
## Executive summary
## Key findings
## Recommendations
```

**示例模式（Examples pattern）**——包含示例很有用。可以这样格式化（但如果示例里出现 "Input" 和 "Output"，你可能需要稍作变通）：
```markdown
## Commit message format
**Example 1:**
Input: Added user authentication with JWT tokens
Output: feat(auth): implement JWT-based authentication
```

### 写作风格 (Writing Style)

尽量向模型解释为什么这些内容重要，而不是用强硬、老套的 MUST。运用心智理论（theory of mind），尽量让 skill 具有通用性，而不是过于狭窄地局限于具体示例。先写一份草稿，然后以全新的眼光审视它并加以改进。

### 测试用例 (Test Cases)

写完 skill 草稿后，想 2-3 个贴近真实的测试 prompt——真实用户实际会说的那种话。与用户分享它们：[你不必使用这段一模一样的措辞] "Here are a few test cases I'd like to try. Do these look right, or do you want to add more?" 然后运行它们。

把测试用例保存到 `evals/evals.json`。暂时不要写 assertions——只写 prompts。你会在下一步、运行进行的过程中起草 assertions。

```json
{
  "skill_name": "example-skill",
  "evals": [
    {
      "id": 1,
      "prompt": "User's task prompt",
      "expected_output": "Description of expected result",
      "files": []
    }
  ]
}
```

完整 schema 见 `references/schemas.md`（包括你稍后要添加的 `assertions` 字段）。

## 运行并评估测试用例 (Running and evaluating test cases)

这一节是一个连续的流程——不要中途停下。不要使用 `/skill-test` 或任何其他测试 skill。

把结果放在 `<skill-name>-workspace/` 中，与 skill 目录同级。在工作区内，按迭代组织结果（`iteration-1/`、`iteration-2/` 等），而在每个迭代内，每个测试用例各占一个目录（`eval-0/`、`eval-1/` 等）。不要预先创建所有这些目录——随做随建。

### 步骤 1：在同一轮中启动所有运行（with-skill 和 baseline）

为每个测试用例在同一轮中启动两个 subagents——一个带 skill，一个不带。这很重要：不要先启动带 skill 的运行，然后再回头补 baselines。一次性全部启动，让它们大约同时完成。

**With-skill run（带 skill 运行）：**

```
Execute this task:
- Skill path: <path-to-skill>
- Task: <eval prompt>
- Input files: <eval files if any, or "none">
- Save outputs to: <workspace>/iteration-<N>/eval-<ID>/with_skill/outputs/
- Outputs to save: <what the user cares about — e.g., "the .docx file", "the final CSV">
```

**Baseline run（基线运行）**（相同的 prompt，但基线取决于上下文）：
- **创建新 skill**：完全不用 skill。同样的 prompt，不带 skill path，保存到 `without_skill/outputs/`。
- **改进现有 skill**：旧版本。编辑之前，先给 skill 做快照（`cp -r <skill-path> <workspace>/skill-snapshot/`），然后让基线 subagent 指向该快照。保存到 `old_skill/outputs/`。

为每个测试用例写一个 `eval_metadata.json`（目前 assertions 可以为空）。根据它测试的内容给每个 eval 起一个描述性的名字——不要只叫它 "eval-0"。目录也使用这个名字。如果本轮迭代使用了新增或修改过的 eval prompts，就为每个新的 eval 目录创建这些文件——不要假设它们会从上一次迭代沿用过来。

```json
{
  "eval_id": 0,
  "eval_name": "descriptive-name-here",
  "prompt": "The user's task prompt",
  "assertions": []
}
```

### 步骤 2：运行进行期间，起草 assertions

不要只是干等运行结束——你可以富有成效地利用这段时间。为每个测试用例起草定量 assertions，并向用户解释它们。如果 `evals/evals.json` 中已经存在 assertions，就审查它们并解释它们检查什么。

好的 assertion 是客观可验证的，并且有描述性的名字——它们应该在 benchmark viewer 中读起来清晰明了，让扫一眼结果的人立刻明白每一条检查的是什么。主观的 skill（写作风格、设计质量）更适合定性评估——不要强行把 assertions 套在需要人类判断的事情上。

起草完成后，把 assertions 更新到 `eval_metadata.json` 文件和 `evals/evals.json` 中。同时向用户解释他们会在 viewer 中看到什么——既有定性输出，也有定量 benchmark。

### 步骤 3：运行完成时，捕获计时数据

当每个 subagent 任务完成时，你会收到一条通知，其中包含 `total_tokens` 和 `duration_ms`。立即把这数据保存到运行目录下的 `timing.json`：

```json
{
  "total_tokens": 84852,
  "duration_ms": 23332,
  "total_duration_seconds": 23.3
}
```

这是捕获该数据的唯一机会——它通过任务通知传来，不会持久化到其他地方。每条通知到达时就立即处理，不要试图批量处理。

### 步骤 4：评分、汇总并启动 viewer

所有运行都完成后：

1. **给每次运行评分**——启动一个 grader subagent（或就地评分），让它读取 `agents/grader.md` 并对照输出评估每一条 assertion。把结果保存到每个运行目录下的 `grading.json`。grading.json 的 expectations 数组必须使用 `text`、`passed` 和 `evidence` 字段（而不是 `name`/`met`/`details` 或其他变体）——viewer 依赖这些确切的字段名。对于可以通过程序检查的 assertions，写一个脚本并运行，而不是用肉眼判断——脚本更快、更可靠，而且可以跨迭代复用。

2. **汇总成 benchmark**——从 skill-creator 目录运行汇总脚本：
   ```bash
   python -m scripts.aggregate_benchmark <workspace>/iteration-N --skill-name <name>
   ```
   这会生成 `benchmark.json` 和 `benchmark.md`，包含每种配置的 pass_rate、耗时和 tokens，以及均值 ± 标准差（mean ± stddev）和差值（delta）。如果手动生成 benchmark.json，请查看 `references/schemas.md` 以了解 viewer 期望的确切 schema。
把每个 with_skill 版本放在其 baseline 对应版本之前。

3. **做一轮分析（analyst pass）**——阅读 benchmark 数据，揭示汇总统计可能掩盖的模式。查看 `agents/analyzer.md`（"Analyzing Benchmark Results" 一节）了解要寻找什么——例如无论有没有 skill 都总是通过的 assertions（无区分度 / non-discriminating）、高方差的 evals（可能存在不稳定 / flaky），以及时间/token 的权衡。

4. **启动 viewer**，同时提供定性输出和定量数据：
   ```bash
   nohup python <skill-creator-path>/eval-viewer/generate_review.py \
     <workspace>/iteration-N \
     --skill-name "my-skill" \
     --benchmark <workspace>/iteration-N/benchmark.json \
     > /dev/null 2>&1 &
   VIEWER_PID=$!
   ```
   第 2 轮迭代及以后，还要传入 `--previous-workspace <workspace>/iteration-<N-1>`。

   **Cowork / headless 环境：** 如果 `webbrowser.open()` 不可用，或者环境没有显示器，就使用 `--static <output_path>` 写入一个独立的 HTML 文件，而不是启动服务器。当用户点击 "Submit All Reviews" 时，反馈会以 `feedback.json` 文件的形式下载。下载后，把 `feedback.json` 复制到工作区目录中，供下一次迭代读取。

注意：请使用 generate_review.py 创建 viewer；无需自己编写自定义 HTML。

5. **告诉用户**，比如："I've opened the results in your browser. There are two tabs — 'Outputs' lets you click through each test case and leave feedback, 'Benchmark' shows the quantitative comparison. When you're done, come back here and let me know."

### 用户在 viewer 中看到什么 (What the user sees in the viewer)

"Outputs" 标签页一次显示一个测试用例：
- **Prompt**：给出的任务
- **Output**：skill 产出的文件，尽可能在页面内渲染
- **Previous Output**（第 2 轮迭代及以后）：折叠的部分，显示上一次迭代的输出
- **Formal Grades**（如果运行过评分）：折叠的部分，显示 assertion 的通过/失败情况
- **Feedback**：一个随输入自动保存的文本框
- **Previous Feedback**（第 2 轮迭代及以后）：上次的评论，显示在文本框下方

"Benchmark" 标签页显示统计摘要：每种配置的通过率、耗时和 token 使用量，以及逐 eval 的细分和分析师观察。

导航通过 prev/next 按钮或方向键进行。完成后，他们点击 "Submit All Reviews"，这会把所有反馈保存到 `feedback.json`。

### 步骤 5：读取反馈 (Read the feedback)

当用户告诉你他们完成了，读取 `feedback.json`：

```json
{
  "reviews": [
    {"run_id": "eval-0-with_skill", "feedback": "the chart is missing axis labels", "timestamp": "..."},
    {"run_id": "eval-1-with_skill", "feedback": "", "timestamp": "..."},
    {"run_id": "eval-2-with_skill", "feedback": "perfect, love this", "timestamp": "..."}
  ],
  "status": "complete"
}
```

反馈为空表示用户认为没问题。把改进集中在用户有具体抱怨的测试用例上。

用完 viewer 服务器后把它关掉：

```bash
kill $VIEWER_PID 2>/dev/null
```

---

## 改进 skill (Improving the skill)

这是循环的核心。你已经运行了测试用例，用户已经审阅了结果，现在你需要根据他们的反馈把 skill 做得更好。

### 如何思考改进 (How to think about improvements)

1. **从反馈中泛化（Generalize）。** 这里发生的大局是：我们试图创建的 skill 能够在上百万次（也许真的是字面意义上的上百万次，甚至更多，谁知道呢）各种不同的 prompt 中被使用。在这里，你和用户只是在少数几个示例上反复迭代，因为这样能更快推进。用户对这些示例了如指掌，能很快评估新的输出。但如果你和用户共同开发的 skill 只对这几个示例有效，那它就没用。与其加入繁琐的过拟合（overfitty）改动，或者压迫性的、限制过死的 MUST，如果存在某个顽固的问题，你也许可以尝试跳出框框，使用不同的比喻（metaphors），或者推荐不同的工作模式。尝试的成本相对较低，说不定你能找到很棒的东西。

2. **保持 prompt 精简（Keep the prompt lean）。** 删除那些没有贡献的内容。务必要阅读 transcripts（对话记录），而不只是最终输出——如果看起来 skill 让模型浪费大量时间做没有产出的事情，你可以尝试去掉 skill 中导致这种情况的部分，看看会发生什么。

3. **解释为什么（Explain the why）。** 尽最大努力解释你要求模型做的每件事背后的 **why**。今天的 LLMs 很*聪明*。它们有良好的心智理论（theory of mind），当获得一个好的 harness 时，能够超越死板的指令，真正把事情做成。即使用户的反馈很简短或带着情绪，也要努力真正理解任务、理解用户为什么这样写以及他们实际写了什么，然后把这份理解传递到指令中。如果你发现自己用全大写的 ALWAYS 或 NEVER，或者使用极其僵硬的结构，那是一个黄色警示信号——如果可能，重新表述并解释推理过程，让模型理解你所要求的事情为什么重要。这是更人性化、更强大、也更有效的方法。

4. **寻找跨测试用例的重复工作。** 阅读测试运行的 transcripts，留意 subagents 是否都各自独立地写了相似的辅助脚本，或者对某件事采取了相同的多步骤做法。如果 3 个测试用例全都导致 subagent 写了 `create_docx.py` 或 `build_chart.py`，那就是一个强烈的信号：skill 应该捆绑这个脚本。写一次，放进 `scripts/`，然后告诉 skill 去使用它。这样未来的每次调用都不必重复造轮子。

这项任务相当重要（我们在这里试图每年创造数十亿美元的经济价值！），而你的思考时间不是瓶颈；慢慢来，真正深思熟虑。我建议先写一份修订草稿，然后重新审视它并做出改进。尽你最大的努力去站在用户的立场思考，理解他们想要什么、需要什么。

### 迭代循环 (The iteration loop)

改进 skill 之后：

1. 把改进应用到 skill 上
2. 把所有测试用例重新跑一遍，放到新的 `iteration-<N+1>/` 目录中，包括 baseline 运行。如果你在创建新 skill，baseline 始终是 `without_skill`（不带 skill）——这在各轮迭代中保持不变。如果你在改进现有 skill，根据判断决定什么作为 baseline 合理：用户最初带来的原始版本，或者上一次迭代的版本。
3. 用 `--previous-workspace` 指向上一次迭代来启动 reviewer
4. 等待用户审阅并告诉你他们完成了
5. 读取新的反馈，再次改进，重复

持续进行直到：
- 用户表示满意
- 反馈全部为空（一切看起来都不错）
- 你没有取得有意义的进展

---

## 高级：盲测对比 (Advanced: Blind comparison)

当你想要在 skill 的两个版本之间进行更严格的比较时（例如，用户问“新版本真的更好吗？”），有一个盲测对比系统。阅读 `agents/comparator.md` 和 `agents/analyzer.md` 了解细节。基本思路是：把两份输出交给一个独立的 agent，但不告诉它哪个是哪个，让它评判质量。然后分析获胜者为什么胜出。

这是可选的，需要 subagents，大多数用户不需要。人工审阅循环通常就足够了。

---

## Description 优化 (Description Optimization)

SKILL.md frontmatter 中的 description 字段是决定 Claude 是否调用某个 skill 的主要机制。在创建或改进 skill 之后，主动提出优化 description，以获得更好的触发准确率（triggering accuracy）。

### 步骤 1：生成触发 eval queries (Generate trigger eval queries)

创建 20 条 eval queries——混合 should-trigger 和 should-not-trigger。保存为 JSON：

```json
[
  {"query": "the user prompt", "should_trigger": true},
  {"query": "another prompt", "should_trigger": false}
]
```

这些 queries 必须真实，是 Claude Code 或 Claude.ai 用户实际会输入的东西。不要抽象请求，而要具体、明确、带相当多细节的请求。例如：文件路径、关于用户工作或处境的个人上下文、列名和值、公司名、URL。带一点背景故事。有些可能是小写，或者包含缩写、错别字或口语化表达。混合使用不同长度，并把重点放在边缘情况上，而不是让它们泾渭分明（用户会有机会确认它们）。

Bad: `"Format this data"`, `"Extract text from PDF"`, `"Create a chart"`

Good: `"ok so my boss just sent me this xlsx file (its in my downloads, called something like 'Q4 sales final FINAL v2.xlsx') and she wants me to add a column that shows the profit margin as a percentage. The revenue is in column C and costs are in column D i think"`

对于 **should-trigger** queries（8-10 条），要考虑覆盖面。你需要同一意图的不同措辞——一些正式，一些随意。包含用户没有明确点出 skill 或文件类型、但显然需要它的情况。加入一些不常见的用例，以及这个 skill 与其他 skill 竞争但应当胜出的情况。

对于 **should-not-trigger** queries（8-10 条），最有价值的是那些“近似误触（near-misses）”——与 skill 共享关键词或概念、但实际上需要的是别的东西的 queries。想想相邻领域、含糊的措辞（简单关键词匹配会触发但不应触发），以及 query 涉及 skill 能做的事、但所处上下文更适合别的工具的情况。

要避免的关键点：不要让 should-not-trigger queries 明显毫不相关。拿“写一个 fibonacci 函数”作为 PDF skill 的负向测试太简单了——它什么也测不出来。负向用例应该真正有难度。

### 步骤 2：与用户一起审阅 (Review with user)

使用 HTML 模板把 eval set 呈现给用户审阅：

1. 从 `assets/eval_review.html` 读取模板
2. 替换占位符：
   - `__EVAL_DATA_PLACEHOLDER__` → eval 条目的 JSON 数组（不要在外面加引号——这是一个 JS 变量赋值）
   - `__SKILL_NAME_PLACEHOLDER__` → skill 的名称
   - `__SKILL_DESCRIPTION_PLACEHOLDER__` → skill 当前的 description
3. 写入临时文件（例如 `/tmp/eval_review_<skill-name>.html`）并打开它：`open /tmp/eval_review_<skill-name>.html`
4. 用户可以编辑 queries、切换 should-trigger、添加/删除条目，然后点击 "Export Eval Set"
5. 文件会下载到 `~/Downloads/eval_set.json`——如果存在多个版本（例如 `eval_set (1).json`），检查 Downloads 文件夹以找到最新版本

这一步很重要——糟糕的 eval queries 会导致糟糕的 descriptions。

### 步骤 3：运行优化循环 (Run the optimization loop)

告诉用户："This will take some time — I'll run the optimization loop in the background and check on it periodically."

把 eval set 保存到工作区，然后在后台运行：

```bash
python -m scripts.run_loop \
  --eval-set <path-to-trigger-eval.json> \
  --skill-path <path-to-skill> \
  --model <model-id-powering-this-session> \
  --max-iterations 5 \
  --verbose
```

使用你系统 prompt 中的 model ID（驱动当前会话的那个），这样触发测试与用户实际体验的一致。

在它运行期间，定期 tail 输出，向用户更新当前进行到哪一轮迭代以及分数看起来如何。

这会自动处理完整的优化循环。它把 eval set 拆分成 60% train 和 40% held-out test，评估当前的 description（每条 query 运行 3 次以获得可靠的 trigger rate），然后调用 Claude 根据失败的情况提出改进。它会分别在 train 和 test 上重新评估每个新的 description，最多迭代 5 次。完成后，它会在浏览器中打开一份 HTML 报告，显示每轮迭代的结果，并返回包含 `best_description` 的 JSON——该值按 test 分数而非 train 分数选出，以避免过拟合（overfitting）。

### skill 触发机制如何工作 (How skill triggering works)

理解触发机制有助于设计更好的 eval queries。Skills 会以 name + description 的形式出现在 Claude 的 `available_skills` 列表中，Claude 根据该 description 决定是否查阅某个 skill。需要知道的重要一点是：Claude 只会对无法轻易自行处理的任务查阅 skill——简单的单步 query（如 "read this PDF"）即使 description 完全匹配也可能不触发 skill，因为 Claude 可以直接用基础工具处理它们。复杂、多步骤或专业化的 queries 在 description 匹配时会可靠地触发 skills。

这意味着你的 eval queries 应当足够充实，让 Claude 确实能从查阅 skill 中获益。像 "read file X" 这样的简单 queries 是糟糕的测试用例——无论 description 质量如何，它们都不会触发 skills。

### 步骤 4：应用结果 (Apply the result)

从 JSON 输出中取出 `best_description`，更新该 skill 的 SKILL.md frontmatter。向用户展示修改前/修改后，并报告分数。

---

### 打包与呈现（仅当 `present_files` 工具可用时）(Package and Present (only if `present_files` tool is available))

检查你是否有权使用 `present_files` 工具。如果没有，跳过这一步。如果有，打包该 skill 并把 .skill 文件呈现给用户：

```bash
python -m scripts.package_skill <path/to/skill-folder>
```

打包完成后，引导用户到生成的 `.skill` 文件路径，以便他们安装。

---

## Claude.ai 专属说明 (Claude.ai-specific instructions)

在 Claude.ai 中，核心工作流是一样的（draft → test → review → improve → repeat），但由于 Claude.ai 没有 subagents，某些机制会变化。需要调整的地方如下：

**运行测试用例**：没有 subagents 意味着无法并行执行。对每个测试用例，先读取该 skill 的 SKILL.md，然后遵循其指令，自己完成测试 prompt。逐个进行。这不如独立 subagents 严格（skill 是你写的，运行它的也是你，所以你拥有完整上下文），但它是一个有用的合理性检查（sanity check）——而且人工审阅步骤可以弥补。跳过 baseline 运行——只需按要求用该 skill 完成任务。

**审阅结果**：如果你无法打开浏览器（例如 Claude.ai 的 VM 没有显示器，或者你在远程服务器上），完全跳过浏览器 reviewer。改为直接在对话中呈现结果。对每个测试用例，展示 prompt 和输出。如果输出是用户需要查看的文件（如 .docx 或 .xlsx），把它保存到文件系统并告诉用户其位置，以便他们下载查看。就地征求反馈："How does this look? Anything you'd change?"

**Benchmark**：跳过定量 benchmark——它依赖 baseline 对比，而没有 subagents 时这种对比没有意义。专注于用户的定性反馈。

**迭代循环**：与之前相同——改进 skill、重新运行测试用例、征求反馈——只是中间没有浏览器 reviewer。如果你有文件系统，仍然可以把结果整理到迭代目录中。

**Description 优化**：这一节需要 `claude` CLI 工具（具体是 `claude -p`），它只在 Claude Code 中可用。如果你在 Claude.ai 上，跳过它。

**盲测对比**：需要 subagents。跳过它。

**打包**：`package_skill.py` 脚本在任何有 Python 和文件系统的地方都能工作。在 Claude.ai 上，你可以运行它，用户可以下载生成的 `.skill` 文件。

**更新现有 skill**：用户可能是在要求你更新现有的 skill，而不是创建新的。在这种情况下：
- **保留原始名称。** 注意该 skill 的目录名和 `name` frontmatter 字段——原样使用它们。例如，如果已安装的 skill 是 `research-helper`，输出的应是 `research-helper.skill`（而不是 `research-helper-v2`）。
- **编辑前先复制到可写位置。** 已安装的 skill 路径可能是只读的。复制到 `/tmp/skill-name/`，在那里编辑，并从副本打包。
- **如果手动打包，先在 `/tmp/` 暂存**，然后再复制到输出目录——直接写入可能因权限而失败。

---

## Cowork 专属说明 (Cowork-Specific Instructions)

如果你在 Cowork 中，主要需要知道的是：

- 你有 subagents，所以主工作流（并行启动测试用例、运行 baselines、评分等）都能正常工作。（不过，如果你遇到严重的超时问题，可以改为串行运行测试 prompts，而不是并行。）
- 你没有浏览器或显示器，所以生成 eval viewer 时，使用 `--static <output_path>` 写入独立的 HTML 文件，而不是启动服务器。然后提供一个用户可点击的链接，让他们在浏览器中打开该 HTML。
- 不知什么原因，Cowork 环境似乎让 Claude 不太愿意在运行测试后生成 eval viewer，所以再强调一次：无论你在 Cowork 还是 Claude Code 中，运行测试之后，你都应该始终先用 `generate_review.py` 生成 eval viewer，让人在你自己修改 skill、尝试纠错之前先看看示例（不要写你自己定制的 html 代码）。提前说声抱歉，这里我要全大写强调一下：在你自己评估输入*之前*就要生成 EVAL VIEWER。你要尽快把它们送到人面前！
- 反馈的工作方式不同：因为没有运行中的服务器，viewer 的 "Submit All Reviews" 按钮会下载 `feedback.json` 文件。然后你可以从那里读取它（你可能需要先请求访问权限）。
- 打包可以正常工作——`package_skill.py` 只需要 Python 和文件系统。
- Description 优化（`run_loop.py` / `run_eval.py`）在 Cowork 中应该可以正常运行，因为它通过 subprocess 使用 `claude -p`，而不是浏览器；但请把它留到你已经完全做好 skill 并且用户同意它状态良好之后再进行。
- **更新现有 skill**：用户可能是在要求你更新现有的 skill，而不是创建新的。遵循上面 claude.ai 一节中的更新指引。

---

## 参考文件 (Reference files)

agents/ 目录包含给专用 subagents 的说明。当你需要启动相关 subagent 时阅读它们。

- `agents/grader.md` — 如何对照输出评估 assertions
- `agents/comparator.md` — 如何在两份输出之间做盲测 A/B 对比
- `agents/analyzer.md` — 如何分析一个版本为什么胜过另一个版本

references/ 目录有额外的文档：
- `references/schemas.md` — evals.json、grading.json 等的 JSON 结构。

---

这里再重复一次核心循环以示强调：

- 弄清楚这个 skill 是关于什么的
- 起草或编辑 skill
- 在测试 prompts 上运行 claude-with-access-to-the-skill
- 与用户一起评估输出：
  - 创建 benchmark.json 并运行 `eval-viewer/generate_review.py`，帮助用户审阅这些输出
  - 运行定量 evals
- 重复直到你和用户都满意
- 打包最终的 skill 并交还给用户。

请把这些步骤加到你的 TodoList 中（如果你有的话），确保不会忘记。如果你在 Cowork 中，请特别把 "Create evals JSON and run `eval-viewer/generate_review.py` so human can review test cases" 放进你的 TodoList，确保这件事一定发生。

祝你好运！
