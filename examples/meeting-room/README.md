# 会议室预约正反测试输入

`requirements.md` 前九条来自项目任务书。第十、十一条补充预约选房规则和处理状态查询。验收时分别检查每次预约只能选一间会议室、同一间会议室可分时接受预约，以及申请人能查询预约的当前状态。

`baseline.json` 是离线回归使用的人工结构化基准。它按本套模型的表达方式，把第十条落实为关联多重性，把第十一条落实为可表达当前处理状态的信息。离线类图用 `Reservation.status` 表达该信息。在线测试只上传 `requirements.md` 和相应目录下的五份 UML 文件，由系统从业务原文抽取需求。可以用名称不同或结构等价的方式表达处理状态。

`good/` 是相对于这些局部检查合同的正例，不等于对整个预约系统完整正确性的证明。`bad/` 在同一输入上植入九类缺陷：

| 缺陷 | 对应 expectation ID |
|---|---|
| 缺少跨部门审批用例 | UC-5 |
| 预约对应的会议室多重性错误 | CLASS-ROOM-COUNT |
| 类图缺少能表达预约当前处理状态的信息 | CLASS-STATUS |
| 写入前缺少最终可用性检查（仍保留 preliminary 检查） | SEQ-FINAL-CHECK |
| 拒绝后缺少释放交互 | SEQ-REJECT-RELEASE |
| 取消后缺少释放活动 | ACT-CANCEL-RELEASE |
| 审批缺少拒绝分支 | ACT-REJECT-BRANCH |
| Approved → Cancelled 转换缺失 | STATE-CANCEL |
| Rejected → Available 转换缺失 | STATE-REOPEN |

一个根缺陷可能触发多条规则，例如最终检查缺失也会使顺序与原子性要求无法满足，不能把命中的规则数量称为独立缺陷数量。

`expected-labels.json` 仅由测试／评价代码读取；`workflow.load_manifest` 不会读取它，也不把目录名和预期标签送给 LLM。原始模型文件和结构化输出均保持独立。

运行 `python scripts/build_examples.py` 会读取业务需求原文，并重建本目录的离线基准、模型夹具和预期标签。
