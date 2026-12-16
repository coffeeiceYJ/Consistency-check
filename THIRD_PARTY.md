# 复用来源

本目录不修改旧项目。从本仓库 `../consistency-check/src` 复制并做包内导入适配：

- `usecase_check/model_client.py` → `vendor/model_client.py`：通用 HTTPS JSON 客户端。
- `usecase_check/sources.py` → `vendor/sources.py`：旧解析器引用的逐行证据工具。
- `usecase_check/parser.py` → `vendor/usecase_parser.py`：用例图保守解析器。
- `domain_check/parser.py` → `vendor/domain_parser.py`：领域类图解析器。
- `domain_check/quantity.py` → `vendor/quantity.py`：关联端多重性解析与比较。

新增统一适配器、其余三类图解析器、基准/候选/UCS 流程、Embedding 检索、专项检查、版本化和工作台。没有复制 references 中 LiSSA、MCeT、pumllint 等第三方项目源码，没有宣称复现参考论文完整实验。

原项目的本地未提交修改保持原样；本次所有新文件位于 `Consistency/ConsistencyCheck`。
