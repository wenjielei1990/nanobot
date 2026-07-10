# Agent 主动检索 Knowledge 与 Memory：V1 策略

状态：草案  
日期：2026-07-10  
相关文档：[Knowledge Store vs Memstore：分工与 Memory 重新定位](knowledge-vs-memory-boundary.md)

---

## 1. 目标

让 Agent 在**确实需要用户专属、跨 session 信息**时，自己决定调用
`search_knowledge`、`search_memory`，或两者依次调用；不把所有个人化场景继续堆成
preflight / intent hard-code。

V1 只调整 Agent 的检索提示、tool description 和 trace 观测；不增加额外 LLM router，
不强制每轮检索。

---

## 2. 信息来源的职责

| 来源 | 回答什么 | 示例 |
|---|---|---|
| **Knowledge** | 当前、稳定、结构化的用户事实 | 家人、地址、联系人、关系、默认偏好 |
| **Memory** | 曾经发生过什么、为什么这样决定、尚未结构化的上下文 | “上次讨论过什么？”、“为什么先做 A？” |
| **近期 chat history** | 当前对话的局部连续性 | 用户刚刚给出的条件、当前任务的中间状态 |
| **实时工具** | 当前外部世界 | 天气、交通、日历当前状态 |

近期 history 不能作为跨 session 的权威事实来源。它可能被截断、过期，或与当前
Knowledge 冲突。

---

## 3. Agent 决策规则

```text
当前消息和近期上下文已经给足答案？
  是 → 不检索
  否 → 需要的是稳定事实，还是过去经历？

稳定事实 / 实体 / 关系 / 默认偏好
  → search_knowledge

过去事件 / 曾经讨论 / 决策原因 / 软性上下文
  → search_memory

两者都可能需要
  → 先 search_knowledge；只有仍需要历史、原因或时间线时再 search_memory

当前外部状态
  → 调实时工具；若实时工具需要用户默认地点或偏好，先查 Knowledge 获取输入
```

### 必须检索的条件

当回答依赖用户专属信息、该信息不在当前消息中、且 Agent 无法从可靠的当前上下文确认时，
**必须检索而不是猜测**。

### 不应检索的条件

- 用户当前消息已明确提供所有必要参数。
- 问题是公共知识或纯计算。
- 只需要实时工具，且不需要用户个性化输入。
- 已在同一 turn 中拿到足够、无歧义的工具结果。

---

## 4. 写入 System Prompt 的最小策略

V1 在 base prompt 保留一段短规则；具体参数和结果形状仍放在各 tool description 中。

```text
For user-specific information that is not reliably present in the current
message or current context, retrieve before answering instead of guessing.

- Use search_knowledge for current structured facts about people, places,
  contacts, relationships, and durable preferences.
- Use search_memory for prior events, decisions, discussion history, and
  nuanced context that is not a current structured fact.
- If both may help, search Knowledge first, then search Memory only when
  historical context or reasoning is still needed.
- Treat Knowledge as authoritative for current structured facts. Do not infer
  a current fact solely from old chat history or memory.
- Do not retrieve by default when the current message already supplies what
  is needed.
```

这不是硬性 intent 列表，而是给 Agent 一个可泛化的判断框架。

---

## 5. 例子

| 用户问题 | 策略 |
|---|---|
| “Huddy 的儿医是谁？” | `search_knowledge` |
| “我家地址是什么？” | `search_knowledge` |
| “上次为什么没有买鱼？” | `search_memory` |
| “我们之前怎么决定 daily briefing 的范围？” | `search_memory`，必要时再读相关文档/skill |
| “帮我预约 Huddy 的儿医。” | 先 `search_knowledge`；之后调用日历/联系工具 |
| “今天去公司要多久？” | 先查 Knowledge 获取 office/home（若当前上下文没有），再调路线工具 |
| “把 72F 换成摄氏度。” | 不检索 |

---

## 6. Guardrails

1. 不要因为出现人名就机械搜索；当前消息足够时直接处理。
2. `search_memory` 命中的旧叙事不能覆盖 Knowledge 的当前事实。
3. 搜索无结果或结果歧义时，说明不知道并提出一个简短澄清；不要编造。
4. 一个 search 结果不足时，可以换 query、去掉 predicate 限制，或查询另一个 store。
5. 私密值的展示和工具返回仍由 backend sensitivity policy 控制；该策略不放宽权限。

---

## 7. V1 观测

每个 turn trace 记录：

- 是否调用 Knowledge / Memory search；
- 查询参数、命中数、耗时；
- 最终回答前是否发生了检索；
- 用户是否在后续 turn 纠正了答案。

目的是区分两类问题：Agent **没有想到查**，还是 **查了但 search/ranking 没找到**。

---

## 8. 实施范围

1. 更新 base prompt 的最小检索策略。
2. 收紧 `search_knowledge` / `search_memory` 的 description：说明各自适用问题、失败后的下一步。
3. 在 trace / Web UI 中补充 retrieval 观测。

暂不做：额外 router、小模型分类、强制 preflight 检索、把所有 Knowledge 自动注入 prompt。
