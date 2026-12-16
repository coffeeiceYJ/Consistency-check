# ConsistencyCheck · 需求文档与 UML 一致性检查

把一份需求文档和一组 UML 文本模型放在一起，检查**哪些业务规则没有画出来、哪些画法与原文冲突，以及哪些设计缺少需求依据**。报告给出相关需求、模型元素和引用，便于逐项复核。

例如，会议室预约的[第 9 条需求](examples/meeting-room/requirements.md#L9)要求用户点击确认时，系统再次检查时段是否可用，并把最终检查和写入作为一个原子操作。[反例顺序图](examples/meeting-room/bad/sequence.puml)有查房时的初步检查，却在确认时直接写入。[正例](examples/meeting-room/good/sequence.puml)把最终检查与写入都放在同一个 `critical` 片段中。只看图里有没有“检查”两个字，区分不了这两种设计。

[离线演示](#离线演示) · [检查自己的文档](#检查自己的文档) · [检查原理](#检查原理) · [报告解读](#报告解读) · [开发与验证](#开发与验证)

## 离线演示

需要 **Python 3.12 或更高版本**。从源码运行只用 Python 标准库，无需 API 密钥。请保留完整仓库：演示和测试会读取 [examples/meeting-room](examples/meeting-room)，只复制 `src/` 或只安装 wheel 会缺少这些输入。

在仓库根目录打开 PowerShell：

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m consistency_check demo --case bad --output outputs/meeting-room-bad
python -m consistency_check demo --case good --output outputs/meeting-room-good
```

macOS / Linux：将前两行改为 `export PYTHONUTF8=1 PYTHONPATH="$PWD/src"`，并使用对应的 Python 3.12+ 命令。新开终端时需重新设置这两个变量。

打开 `outputs/meeting-room-bad/report.html`，在报告里查找 `R009`，再与正例对照。**每次导出请用新的或空的目录**，以免覆盖旧报告。

| 会议室示例 | 一致性缺陷 | 待人工核查 | 追踪与覆盖信息 | 已通过检查 |
| --- | ---: | ---: | ---: | ---: |
| 反例 `bad` | 9 | 0 | 40 | 13 |
| 正例 `good` | 0 | 2 | 43 | 29 |

表格是这组离线示例的报告摘要。终端打印的是**原始检查记录**：反例中 13 条 `Missing` 和 2 条 `Conflict`，归并后对应 [9 个预设缺陷](examples/meeting-room/README.md)。例如，最终检查消失，还会影响顺序和原子性规则。这些规则可以指向同一次修改。

演示使用同一份[人工审核基准](examples/meeting-room/baseline.json)、约定好的术语和离线规则。它验证的是这组检查能否复现，不能据此推断真实 LLM 的准确率，也不能把正例的 0 个缺陷理解为整个系统已被证明正确。

**想在浏览器查看示例？** 在 PowerShell 运行 `.\scripts\start.ps1 -Demo`，打开 <http://127.0.0.1:8765>。停止服务按 `Ctrl+C`。示例项目默认保存在 `projects/meeting-room/`。

## 检查自己的文档

在已设置上述环境变量的终端运行：

```powershell
# 只在首次创建这个项目时执行 init
python -m consistency_check init projects/my-project
python -m consistency_check serve projects/my-project --port 8765
```

在 Windows 也可以直接运行 `.\scripts\start.ps1`。如果端口已占用，把 `serve` 命令中的 `--port 8765` 改为 `--port 8766`；脚本用 `-Port 8766`。已有项目只需执行 `serve`。

1. 打开 <http://127.0.0.1:8765>，点击 **配置 API 服务**。选择硅基流动或 DeepSeek 官方，填写可用模型与密钥，点击 **验证并启用**。验证发送固定测试内容；正式检查会把相关文本发给所选服务，可能产生费用。
2. 上传或粘贴 UTF-8 的 `.txt` / `.md` 需求原文（总计不超过 100,000 字符），再添加 1–30 份模型，逐份指定图类型。不必集齐五类图。模型支持 `.puml`、`.plantuml` 和本项目的统一模型 `.json`。
3. 如果上传的是草图或局部片段，请不要勾选“上传的图在各自业务场景内是完整版本”。点击 **开始一致性检查**，先核对解析情况，再对照原文确认抽取出的需求与约束。
4. 勾选本次要用的需求，点击 **确认需求并检查**。从报告查看缺陷、待核查项和模型证据，再按需导出。

### 选择检索方式

| 方式 | 需要的服务 | 适用场景 |
| --- | --- | --- |
| 本地候选检索 + LLM 判断 | LLM | 文档与模型措辞接近，先用字词相似度筛选候选 |
| 语义向量检索 + LLM 判断 | LLM + Embedding | 文档与模型用词不同，需要语义向量召回候选 |
| 离线演示 / `check --offline` | 无 | 已有审核过的结构化基准，想复查规则和报告 |

**本地检索仍会调用 LLM。** 若文档不得发送到外部服务，请使用离线示例或自备审核过的结构化基准。离线模式不能从原始自然语言文档自动抽取需求。

网页配置的密钥只在当前服务进程内生效。也可在启动服务前设置[环境变量](.env.example)，程序不会自动加载 `.env`。命令行的 `check` 不加 `--offline` 时需要同时配置 LLM 与 Embedding；只有 LLM 时，请在网页选择本地候选检索。不要把密钥、真实项目快照、缓存或报告提交到仓库。

## 检查原理

正常的网页检查分为以下几步：

1. **解析输入，确认检查依据。** 程序先校验模型文件并解析元素与关系。LLM 从需求原文抽取带出处的条目，用户核对后确定本次检查基准。
2. **拆分检查义务。** 一条需求可能包含几个可单独核对的条件或动作。例如“取消后重新开放时段”既要有取消动作，也要体现时段释放。系统根据图类型的职责及每份图的业务范围，决定具体要检查什么。
3. **定位候选证据。** 对每份相关图，按相似度阈值和 Top-K 上限筛选元素，结合相邻结构判断关联。**候选列表里没找到，不等于图中遗漏。** 判断遗漏还要考虑范围与解析是否完整，必要时扩大核查范围。
4. **判断语义并核验结构。** LLM 判断业务含义是否对应、条件是否满足、是否有矛盾；程序核验引用与元素 ID，并按已解析的结构检查所属关系、多重性、顺序与可达路径等。证据不足时保留待核查项。
5. **归并报告。** 将指向同一修复目标的相关记录归并，保留原始证据与检查结果。修改需求或更新模型后需要重新检查。

| 图类型 | 主要核对内容 | 会议室反例 |
| --- | --- | --- |
| 用例图 `UseCaseDiagram` | 参与者、用例及关系 | [缺少跨部门审批用例](examples/meeting-room/bad/usecase.puml) |
| 领域类图 `ClassDiagram` | 业务实体、属性、关联及端点多重性 | [一次预约可以关联多间会议室](examples/meeting-room/bad/domain.puml) |
| 顺序图 `SequenceDiagram` | 消息参与方、顺序、分支及关键片段 | [写入前没有最终检查](examples/meeting-room/bad/sequence.puml) |
| 活动图 `ActivityDiagram` | 动作、分支、泳道及控制流路径 | [取消后没有释放时段](examples/meeting-room/bad/activity.puml) |
| 状态机图 `StateMachineDiagram` | 状态、转换、触发条件与可达性 | [缺少已批准到已取消的转换](examples/meeting-room/bad/state.puml) |

**可选的需求补全**：在工作台生成业务对象、用例规约（UCS）和测试场景，审查场景以提出候选需求。候选必须经人工确认才能进入正式基准。普通检查无需先完成这条流程。

**边界**：解析器支持 PlantUML 的一部分语法；预览展示解析结构，不执行外部宏，也不等同于完整 PlantUML 渲染。不直接读取图片、PDF、Word 或 XMI。图中画出 `critical` 能表达设计意图，不能证明数据库实现具有事务原子性。

## 报告解读

建议先看报告中的**一致性缺陷**和**待人工核查**，再看追踪与覆盖信息。遇到 `partial`（部分完成）时，先确认哪些步骤未完成，再解读缺陷数量。

- `Missing`：在应覆盖的范围内缺少所需表达；`Conflict`：已有表达与要求冲突。
- `Unsupported`：在具备充分反向核查依据的情况下，模型设计缺少需求支持。
- `Uncertain`：证据尚不足以判定，可能归入待人工核查或追踪与覆盖信息。`Consistent` 仅表示相应检查项通过。

| 导出文件 | 用途 |
| --- | --- |
| `report.html`、`report.md` | 阅读汇总、查看依据、定位模型问题 |
| `checks.csv` | 筛选原始检查记录，按图类型和规则统计 |
| `result.json` | 查看完整状态，含汇总 `result_summary` 与原始记录 `issues` |
| `audit.jsonl` | 查看各阶段的操作与运行记录 |

工作台的版本快照、模型服务缓存和导出内容可能包含原文。分享报告前请核对其内容及可见范围。

## 开发与验证

保留项目版本、重复检查并导出报告：

```powershell
python -m consistency_check init projects/meeting-room-cli --manifest examples/meeting-room/bad/case.json --offline
python -m consistency_check check projects/meeting-room-cli --offline
python -m consistency_check export projects/meeting-room-cli outputs/meeting-room-cli
```

[输入清单](examples/meeting-room/bad/case.json)中的路径相对于清单文件。替换为自己的模型时，请同步调整 `model_type` 与 `scope_complete`。后者是你对业务场景完整性的声明，和解析器是否识别了全部语法是两件事。仅在名称和同义词已经人工约定时，才启用示例里的 `closed_vocabulary`。

在相同的源码环境运行测试：

```powershell
python -m unittest discover -s tests -v
python -m consistency_check --help
```

| 代码入口 | 作用 |
| --- | --- |
| [workflow.py](src/consistency_check/workflow.py) · [requirements.py](src/consistency_check/requirements.py) | 串联审核、基准与检查流程 |
| [obligations.py](src/consistency_check/obligations.py) · [model_scope.py](src/consistency_check/model_scope.py) | 拆分义务、确定图职责和业务范围 |
| [structural_mapping.py](src/consistency_check/structural_mapping.py) · [prompts/](src/consistency_check/prompts/) | 候选检索、关联判定及分阶段提示词 |
| [checks.py](src/consistency_check/checks.py) · [obligation_checks.py](src/consistency_check/obligation_checks.py) · [structure_verdicts.py](src/consistency_check/structure_verdicts.py) | 专项规则、语义核查与结构判定 |
| [findings.py](src/consistency_check/findings.py) · [report.py](src/consistency_check/report.py) | 归并同源问题、生成报告 |
| [cli.py](src/consistency_check/cli.py) · [web.py](src/consistency_check/web.py) · [static/](src/consistency_check/static/) | 命令行和本地工作台 |

[示例说明](examples/meeting-room/README.md) · [测试目录](tests/) · [源码复用说明](THIRD_PARTY.md)
