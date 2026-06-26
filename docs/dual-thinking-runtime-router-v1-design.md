# 双思维运行时路由器 V1 设计

状态：草案  
主题：用于快/慢执行路径的确定性运行时路由器  
范围：在不改变语音守护进程语义的前提下，为本地/云端混合模型调用打基础。

## 1. 目的

本文档把更宽泛的「双思维」想法落成一个具体的 V1 运行时设计。

直接的产品动机来自语音延迟：

1. 像「现在几点钟？」这类简单语音问题，目前仍然要付完整的 agent provider（agent 模型调用）延迟。
2. 这一轮实测的 agent 阶段约 `1.38s`（见 §12 及语音延迟优化文档）。
3. 对确定性的本地事实，这段延迟是可以避免的。

长期动机更宽：

1. nanobot 最终应支持本地确定性逻辑、本地/小模型、云端/大模型之间的混合执行。
2. 路由决策应当可观测、可测试、保守。
3. 路由器应成为一个稳定的运行时子系统，而不是一堆语音专用的捷径。

## 2. 相关文档

1. [双思维模式设计](./dual-thinking-mode-design.md)
   - 定义高层的快/慢模型方向。
2. [Reference Search Policy V1 设计](./memory/reference-search-policy-design.md)
   - 澄清快/慢思维不应直接等同于小/大模型。
   - 建议在唤醒较慢路径前先用一个轻量监控器。
3. [Agent Core 能力路线图](./agent-core-capability-roadmap.md)
   - 把双思维路由排在上下文治理和可观测性之后。
4. [语音延迟优化](./voice/voice-latency-optimization.md)
   - 跟踪实测延迟和语音相关的优化候选项。

## 3. 核心决策

有两种可能的设计：

1. 路由器优先（Router-first）：
   - 一个确定性路由器对这一轮做分类。
   - 路由器在直连本地、快速模型、慢速 agent 之间选择。
2. 小模型优先（Small-model-first）：
   - 用一个小/本地模型在**同一次调用**里同时完成两件事：判断这句是否在自己能力范围内（相当于一个路由器），以及——如果能——直接给出回答。
   - 如果它判断答不了，就直接返回，让后面的大/云端模型来答。

   注意这比「先答、答不了再升级」更精确：路由判断这一步本来就要花，顺带把答案出了，所以在小模型能答的情况下边际成本不高。这部分化解了「慢路径 = 小模型延迟 + 大模型延迟」的朴素批评。

V1 应采用路由器优先。

即便是上面这个更精确的单次调用版本，小模型优先仍不适合 V1，原因有三：

1. **幻觉（最致命）。** 把「判断能不能答」和「答」耦合在一次调用里，风险全集中在这。小模型的自我认知（知道自己不知道）本就弱，它「以为能答」然后自信答错，比确定性路由器差得多——确定性路由器永远不会去答它不该答的东西。尤其对时效性、记忆、动作类问题，小模型无从判断「日历变没变」「记忆里有没有相关上下文」，可能拿过期信息就答了。
2. **稳定性。** 同一句话两次调用可能路由不同，直接和「决策要确定、可追踪、可逐规则测试」的目标冲突。
3. **提示词膨胀其实是个信号。** 若要覆盖很多情况而把大量案例硬编码进小模型提示词，说明在用模型做正则该做的事；这既丢了模型的泛化长处，又把延迟吃回去。模型的正确用法是短提示词 + 泛化（输出标签），而不是枚举说法。

小模型真正的长处是处理自然语言（高召回），这恰好能补确定性白名单召回低的短板。但最佳用法是把它当作**高召回的分类器**（只输出标签），把「出答案」这步解耦给确定性代码或大模型，而不是让它又判断又回答。这条路属于 `FAST_MODEL` 阶段（见 §6.2），且应先用影子评估测出质量/幻觉率，而不是 V1 的时间/日期窄路径——对那几个窄意图，确定性方案在延迟（0.12ms vs 小模型 100-500ms）和安全上都严格更优。

在路由器优先方案里，小/本地模型仍然有用，但只是路由器选中的一个执行器。

```text
路由器
  -> DIRECT_LOCAL
  -> FAST_MODEL
  -> SLOW_AGENT
```

架构直觉上，`DIRECT_LOCAL` 类似搜索产品里的 query understanding + instant answer：短查询先做很薄的归一化、意图识别和安全闸门；只有意图明确、结果可确定时才直接给答案卡片。长查询、复合查询、上下文依赖查询则正常回退到通用路径。

对应到 nanobot：短、确定、可控的问题走 `DIRECT_LOCAL`；其他问题走 `SLOW_AGENT`。这里的回退不是失败，而是产品语义的一部分。

## 4. 目标

1. 降低简单、低风险、确定性轮次的延迟。
2. 为未来的本地/小模型执行打一个干净的基础。
3. 让所有路由决策可追踪。
4. 避免语音守护进程专用的 assistant 行为。
5. 不确定时偏向慢路径。
6. 对复杂和高风险轮次保留现有 AgentLoop/工具行为。

## 5. 非目标

1. V1 不引入本地 LLM。
2. V1 不实现快速工具路径。
3. V1 不把天气、日历、邮件、文件写入或其他动作/工具任务路由到简陋的快速路径。
4. 不绕过安全或确认策略。
5. 不让语音守护进程负责 assistant 意图路由。
6. V1 的路由器不依赖 LLM。

## 6. V1 路由分类

### 6.1 `DIRECT_LOCAL`

确定性的本地回答。无 LLM、无工具调用、无检索。

初始候选：

1. 当前本地时间
2. 当前日期
3. 星期几

示例：

```text
现在几点钟？
今天几号？
今天星期几？
What time is it?
What's the date?
```

该路径在可用时应使用 `RuntimeRequest.timestamp`、`client_timezone` 和 `client_location`。

回答渲染规则：

1. **语言跟随用户话语。** 中文问句给中文回答（`现在是下午5点43分`），英文问句给英文回答（`It's 5:43 PM`）。路由器已经知道命中的是哪条白名单规则，所以用命中规则的语言作为回答语言。
2. **格式跟随 `client_output_mode`。** `audio` 输出简洁口语形式（只给钟点，除非用户问否则不带日期/时区）；`text` 给一个简短字符串即可。（V1 实现中两者相同，见 §13 阶段 2。）
3. **时间/日期回答必须有时区。** 如果 `client_timezone` 缺失，不要猜、也不要悄悄用服务器时间——把这一轮降级为 `SLOW_AGENT`。错误的本地时间是用户可见的错误，为了无时区这种罕见情况省那点延迟不值得。

### 6.2 `FAST_MODEL`

用本地或更便宜的模型给出的低风险回答。

V1 不启用，但路由在设计里保留，以便系统未来成长。

未来潜在示例：

1. 简单改写
2. 总结一段用户提供的短文本
3. 不需要时效性的低风险通用知识

未来采用时，优先用**分类解耦 + 确定性渲染**的形态，而不是让小模型「又判断又回答」（见 §3 对小模型优先的分析）：

- 小模型只输出结构化的路由标签（必要时加一个 abstain/不确定标记），不输出自由文本答案。
- 对能用确定性逻辑出值的意图（如 time/date），值由代码渲染，模型从不开口报具体值——这样保住了自然语言的高召回，又不可能在值上产生幻觉。

`FAST_MODEL` 真正的价值区间是**中等难度**：正则覆盖不了、但不需要大模型也能答的问题。这个区间应先用影子评估把质量和幻觉率测出来，再考虑对用户可见。

### 6.3 `SLOW_AGENT`

现有的完整 agent 路径：

1. 预检
2. 组装好的上下文
3. LLM provider（模型提供方）
4. 工具循环
5. 持久化

这仍然是默认路径。

### 6.4 暂缓：`FAST_TOOL`

`FAST_TOOL` 指确定性解析加上一个窄范围的工具调用，完全不经过模型。

未来可能包含的示例：

1. 计算器
2. 单位换算
3. 给定明确时长的简单计时器

该路径有意暂缓。对 nanobot 当前的产品形态，早期价值有限：

1. 大多数有用的 assistant 工具都需要自然语言解读。
2. 许多重要工具会改变外部状态。
3. 日历、邮件、文件写入、web/时效性查询都应留在 `SLOW_AGENT`。
4. 过早做快速工具路径，会在需求还不够之前就引入安全边界。

因此 V1 只应实现：

```text
DIRECT_LOCAL
FAST_MODEL（影子/未来）
SLOW_AGENT
```

## 7. 确定性路由器设计

V1 路由器应是一个纯确定性分类器，不调用 LLM。

实现选择：

1. 用一个小型、手写、带类型的规则引擎。
2. V1 不用通用 AST 解析器。
3. V1 不用 SpaCy 或其他本地 NLP 库。
4. 用 Python 原生 `re` 模块做匹配。
5. V1 不实现自定义 FSM 或 Aho-Corasick 匹配器。

路由器的职责不是宽泛的语言理解，而是为极少数安全意图把守一个保守的低延迟闸门。手写规则引擎让行为透明、依赖轻、在追踪记录里好检查。

V1 的路由规则量很小。匹配速度不是瓶颈；规则清晰度、可测试性、追踪记录可解释性才是。对单用户的短话语，Python `re` 足够快，而且让每条规则都易于命名、测试、记录。只有当 nanobot 长到几百条关键词规则或高吞吐批量路由时，FSM 或 Aho-Corasick 才变得有吸引力。

输入：

1. `RuntimeRequest`
2. 归一化后的用户文本
3. 可选的 `PreparedQueryTurn`（当路由器在预检之后跑、用于影子模式或分析时）
4. 可选的路由配置

输出：

```python
RouteDecision(
    path="direct_local" | "fast_model" | "slow_agent",
    intents=("current_time",),
    reasons=[...],
    shadow=True | False,
)
```

V1 不输出连续型 `confidence`。确定性路由器不应伪造概率感；它只输出：

1. 最终 `path`
2. 候选/执行意图列表 `intents`
3. 命中的 `matched_rules`
4. 阻断原因 `blocked_reasons`
5. 人类可读的 `reasons`

这让追踪记录和测试都回到可解释的规则证据，而不是一个看似精确但没有统计含义的分数。

`intents` 使用列表/tuple，而不是单个 `intent` 字段。这样未来可以表达复合输入中的多个候选意图，例如「今天几号，天气怎么样」可以记录 `["current_date", "weather"]`，即使最终必须走 `SLOW_AGENT`。

执行约束：

1. `DIRECT_LOCAL` 必须满足 `len(intents) == 1`。
2. `DIRECT_LOCAL` 的唯一意图必须来自启用的直连本地白名单。
3. 如果匹配到多个意图，或者一个直连本地意图旁边还有任何其他任务/外部/记忆意图，必须走 `SLOW_AGENT`。
4. `SLOW_AGENT` 可以携带多个 `intents` 作为诊断信息，但这些意图不直接驱动执行。

推荐的内部流水线：

```text
归一化(text)
  -> 硬性慢路径匹配器
  -> 直连本地白名单匹配器
  -> 路由决策 + 命中规则 + 原因
```

### 7.1 归一化（Normalization）

`normalize(text)` 是路由器正确性的基础：硬性慢路径闸门和白名单都对它的输出做匹配，而 §7.3 要求白名单匹配**完整的归一化话语**。它的行为必须被显式定义并有测试覆盖，因为来自 STT 的标点和全/半角不一致，正是那种会悄悄破坏匹配的东西。

V1 `normalize` 应当：

1. 去掉首尾空白。
2. ASCII 转小写（用于英文匹配器）。
3. 全角转半角（`？` -> `?`，`１` -> `1`）。
4. 去掉边界处的句末标点和口语语气词（`?` `？` `。` `.` `!` `！` `，` `,`）。
5. 把内部连续空白折叠成单个空格。

V1 `normalize` **不应当**：

1. 删除会改变语义的内部标点（分隔从句的逗号是「这句是复合句」的信号——把它留给检测多从句的硬性慢路径闸门）。
2. 做词干化、同义词扩展或分词。

示例：

```text
"现在几点钟？"        -> "现在几点钟"
"  What time is it?  " -> "what time is it"
"现在几点钟，顺便提醒我" -> "现在几点钟，顺便提醒我"   （保留内部逗号）
```

最后一个例子必须仍然走到 `SLOW_AGENT`：归一化保留了内部逗号，好让复合请求硬性慢路径闸门（§7.2）能触发；而且白名单的完整匹配要求（§7.3）本来也会失败。

### 7.2 硬性慢路径闸门（Hard Slow Gates）

这些应当最先求值。任何命中都强制走 `SLOW_AGENT`。

1. 动作或变更：
   - create, set, delete, update, send, cancel, schedule, buy
   - 创建, 设置, 删除, 修改, 发送, 取消, 安排
2. 外部时效性：
   - weather, news, price, stock, exchange rate, latest version
   - 天气, 新闻, 价格, 股票, 汇率, 最新版本
3. 记忆/引用依赖：
   - last time, earlier, that one, what did I say
   - 上次, 之前, 刚才, 那个, 我们说过
4. 高风险领域：
   - 医疗、法律、理财建议、安全关键操作
5. 含糊或复合请求：
   - 多从句、多个问号、过长话语、任务与问题混合
6. 用户明确要求深入：
   - explain in detail, compare, analyze, think carefully

规则是：

```text
any uncertainty -> SLOW_AGENT
```

优先级规则：

```text
硬性慢路径闸门永远先于直连本地白名单运行
```

这有意偏向「在慢路径上多误报」。例如：

```text
我昨天设置的闹钟是几点？
```

这句包含一个看起来像直连本地的短语「几点」，但它也引用了过去状态和一个先前配置的闹钟。路由器必须把它分类为 `SLOW_AGENT`，而不是 `DIRECT_LOCAL current_time`。

硬性慢路径闸门不应实现成无结构的子串检查。避免这种代码：

```python
if "取消" in text:
    ...
```

应改用对归一化文本的具名正则规则。规则在有用处应编码短语边界或上下文，尤其对英文单词和中英混合输入。这能避免可预防的子串陷阱，同时保留 V1 偏向慢路径的基调。

### 7.3 直连本地白名单

只有在硬性慢路径闸门全部通过后，才检查直连本地模式。

当前时间：

```text
现在几点钟
现在几点
几点了
当前时间
what time is it
```

当前日期：

```text
今天几号
今天日期
what date is it
what's the date
```

星期几：

```text
今天星期几
今天周几
what day is it
```

模式必须匹配完整的归一化话语。如果出现额外意图，就走慢路径。

阶段 1 的召回会有意偏低，这是可以接受的。完整匹配的白名单会把很多本该直连本地的用户话语路由到慢路径——礼貌用语、语气词，或白名单没枚举到的说法（`请问现在几点了`、`诶现在几点`、`现在几点呀`）。V1 优先保证精确率而非召回率：漏掉一个直连本地轮次只是付正常延迟，而一个错误的直连本地回答是用户可见的错误。正确的顺序是先上影子模式，对线上真实语音轮次测出真实的 `shadow_direct_local_rate`，然后再决定是否放宽 `normalize`（例如剥离开头的礼貌词）或新增白名单模式。在有影子数据之前，不要预先为召回率调参。

示例：

```text
现在几点钟？
-> DIRECT_LOCAL current_time

现在几点钟，顺便帮我设置一个四点的提醒
-> SLOW_AGENT action_request

明天下午四点去 Costco，帮我建 calendar event
-> SLOW_AGENT action_request

现在天气怎么样？
-> SLOW_AGENT external_freshness

上次我们说的那个餐厅现在几点关门？
-> SLOW_AGENT memory_reference + external_freshness
```

### 7.4 规则注册表（Rule Registry）

路由器应使用一个轻量的声明式注册表，而不是一长串 `if`/`elif`。

建议形状：

```python
@dataclass(frozen=True)
class IntentRule:
    rule_id: str
    kind: Literal["hard_gate", "allowlist"]
    intent: str | None
    reason: str
    priority: int
    patterns: tuple[Pattern[str], ...]
    examples: tuple[str, ...] = ()
```

每条规则最多声明一个 `intent`。路由器负责把多条命中规则聚合成 `RouteDecision.intents`，并按上面的执行约束决定是否允许直连本地短路。

执行模型：

```text
for rule in hard_gate_rules sorted by priority:
    if rule matches:
        return SLOW_AGENT with matched rule

for rule in allowlist_rules sorted by priority:
    if rule exactly matches:
        return DIRECT_LOCAL with matched rule

return SLOW_AGENT
```

这让规则可以独立测试。每条规则都应有正反样例，追踪输出应包含命中或拦截某条路由的 `rule_id`。

V1 里注册表保持纯 Python 即可。在非工程人员需要编辑路由策略之前，没必要单独搞一个 YAML/JSON 规则文件。

## 8. 与查询预检的关系

现有代码里已经有 `QuerySketch.reasoning_hint` 和 `routing_confidence`。

但当前的 sketch 把「现在」这类线索当作外部精确/当前信息，常常映射为 `SLOW_REQUIRED`。这对很多时效性事实是对的，但对确定性的本地事实太宽了。

因此运行时路由器应是一个两级漏斗。

第 0 阶段在重量级预检之前运行：

```text
RuntimeRequest
  -> RuntimeRouter.decide_stage0(...)
  -> 若白名单精确命中则返回 DIRECT_LOCAL 回答
  -> 否则继续走 QueryPreflightPipeline.prepare(...)
```

第 0 阶段只使用请求文本和客户端上下文。它绝不能触碰记忆、引用搜索、工具、向量检索、SQLite 或 provider 调用（模型调用）。这是唯一能保住 `DIRECT_LOCAL` 核心延迟收益的位置。

如果第 0 阶段没产出一个被启用的直连本地回答，就走正常预检流水线。之后的一个预检后路由 pass 可能对影子分析、追踪增强或未来 `FAST_MODEL` 决策有用：

1. 确定性硬性慢路径闸门
2. 直连本地白名单
3. query sketch 字段
4. 客户端上下文，例如输入/输出模式、时区、位置

这让系统继续用 `QuerySketch` 做宽泛的推理提示，同时让预检前路由器只对极窄的安全意图（例如当前本地时间）做短路。

最近的 `preflight.memory_search = "auto"` 改动与这个方向兼容：它减少了仍进入慢路径的语音轮次的检索量。`DIRECT_LOCAL` 应当更便宜：启用时应完全跳过预检。

## 9. 整合点

推荐位置：

```text
RuntimeRequest
  -> RuntimeRouter.decide_stage0(request)
  -> if DIRECT_LOCAL and enabled: local response
  -> else QueryPreflightPipeline.prepare(...)
  -> existing AgentLoop
```

第 0 阶段必须运行在 **`AgentRunner` 的单 session 锁之内**，就在正常轮次被分派的同一处、`QueryPreflightPipeline.prepare` 之前。这不是可选的：DIRECT_LOCAL 轮次仍然是一个真实的对话轮次，所以它必须与同一 session 上的其他轮次串行化，并遵守同一条取消路径。把路由器放在锁外，会让两个快速的语音轮次交错并在 session 持久化上竞争。

V1 影子模式下：

```text
RuntimeRouter.decide_stage0(...)
记录路由决策到追踪记录
始终继续走现有 AgentLoop
```

启用模式下：

```text
if decision.path == DIRECT_LOCAL:
    generate local response
    persist completed turn        # 见下方持久化说明
    emit assistant.final
else:
    run existing AgentLoop
```

**持久化不可跳过。** 「persist completed turn」意味着 DIRECT_LOCAL 路径要写入与正常轮次相同的 session 产物：用户消息和 assistant 回答都必须追加到 session store 和 JSONL transcript，这样才能：

1. 让下一轮组装的上下文看到这次交互（否则模型会丢失「用户刚问了时间并已被回答」这一事实），以及
2. 让基于 transcript 的恢复在重启时重建这一轮。

DIRECT_LOCAL 跳过的只是昂贵的中间部分：预检、记忆检索、引用搜索、provider 调用（模型调用）和工具循环。它**不**跳过 session history 或 transcript 持久化。内部路由元数据（命中的规则、原因）进追踪记录，不进 session history（见 §15 Q3）。

语音守护进程不应知道这一切。它应继续把转写后的文本发给服务器。

### 9.1 直连本地回答器

路由器只负责分类，不负责生成最终回答。启用 `DIRECT_LOCAL` 时，应由一个独立的小组件把路由决策渲染成 assistant 文本：

```python
class DirectLocalResponder(Protocol):
    def render(
        self,
        decision: RouteDecision,
        request: RuntimeRequest,
    ) -> str | None:
        ...
```

职责边界：

1. `RuntimeRouter` 判断「这是不是 `current_time`」。
2. `DirectLocalResponder` 根据 `RuntimeRequest.timestamp`、`client_timezone`、`client_output_mode` 和命中规则语言渲染回答。
3. 如果回答器缺少必要上下文（例如没有 `client_timezone`），返回 `None`，调用方降级到 `SLOW_AGENT`。
4. 回答器不读取记忆、不调用工具、不调用 provider。

这样可以把「分类正确性」和「回答格式正确性」分开测试，也避免路由器里混入时间格式化逻辑。

## 10. 配置设计

命名约定：Python 侧字段一律 snake_case（`dual_thinking`、`direct_local`、`fast_model`、`memory_search`），config schema 沿用项目现有的 `alias_generator=to_camel`（见 `nanobot/config/schema.py`），所以 config.json 里序列化出来的 key 是 camelCase（`dualThinking`、`directLocal`、`fastModel`）。下面的 JSON 展示的是 config.json 的实际形态。

建议的配置形状：

```json
{
  "agents": {
    "dualThinking": {
      "enabled": false,
      "mode": "shadow",
      "policy": "conservative",
      "directLocal": {
        "enabled": true,
        "intents": ["current_time", "current_date", "weekday"]
      },
      "fastModel": {
        "enabled": false,
        "model": ""
      }
    }
  }
}
```

模式含义：

1. `shadow`
   - 只记录路由决策
   - 绝不改变执行
2. `enabled`
   - 允许选定的 fast 路径
3. `disabled`
   - 不运行路由器

策略含义：

1. `conservative`
   - 只有精确白名单路由能避开慢路径
2. `balanced`
   - 未来模式；启用选定的 `FAST_MODEL`
3. `aggressive`
   - 未来模式；在评估覆盖足够强之前不推荐

默认值建议：

1. `mode = "shadow"`
   - 阶段 1 默认只记录，不改变执行。
2. `directLocal.enabled = true`
   - 表示影子阶段会评估直连本地白名单。
   - 只有当 `mode = "enabled"` 时才真正短路执行。
3. `fastModel.enabled = false`
   - V1 不启用快速模型。
4. `policy = "conservative"`
   - V1 只接受完整匹配白名单。
5. 如果 `client_timezone` 缺失，`DIRECT_LOCAL` 必须降级为 `SLOW_AGENT`。
   - 这不是配置项，而是安全默认行为。

兼容性要求：

1. 缺失 `agents.dualThinking` 配置时，行为必须等价于 `mode = "disabled"` 或 `mode = "shadow"` 且不改变执行。
2. onboard 生成的新配置可以包含该配置组，但不能让现有用户在升级后突然启用直连本地短路。

## 11. 追踪设计

给每轮追踪记录加一个路由决策段：

```json
{
  "routing": {
    "turn_id": "turn_20260625_001",
    "route_id": "route_20260625_abc123",
    "mode": "shadow",
    "stage": "pre_preflight",
    "path": "direct_local",
    "intents": ["current_time"],
    "normalized_text": "现在几点钟",
    "reasons": ["direct_local_allowlist", "voice_audio"],
    "matched_rules": ["direct_local.current_time.zh.now_what_time"],
    "blocked_reasons": [],
    "executed": false,
    "latency_ms": 0.12,
    "rule_engine_version": 1
  }
}
```

对于强制慢路径：

```json
{
  "routing": {
    "turn_id": "turn_20260625_002",
    "route_id": "route_20260625_def456",
    "mode": "shadow",
    "stage": "pre_preflight",
    "path": "slow_agent",
    "intents": ["reminder_create", "current_time"],
    "reasons": ["action_request"],
    "blocked_reasons": ["contains_create_or_set"],
    "executed": false
  }
}
```

`turn_id` 标识这次路由决策属于哪一轮对话。`route_id` 标识某一次具体路由决策实例。两者都应写入追踪记录，但不进入 session history。

两者分开是有意义的：未来同一个 turn 里可能先有第 0 阶段路由，后面又有一个预检后的影子路由或快速模型路由评估。它们应共享同一个 `turn_id`，但拥有不同的 `route_id`。

阶段 1 里，`route_id` 主要用于调试；阶段 3+ 可用于把语音守护进程上报的语音打断/纠正事件关联回具体的快速路由。

需要的聚合指标：

1. `shadow_direct_local_rate`
2. `shadow_fast_model_rate`
3. `slow_gate_rate_by_reason`
4. `would_save_provider_latency_ms`
5. `actual_saved_latency_ms`（离线指标，非内联 trace 字段）——direct-local 跳过了慢路径，无法内联测出反事实耗时；应离线用同类 query 的 enabled 轮次对比历史 shadow 轮次的 `would_save_provider_latency_ms` 得到。
6. 按路由统计的用户纠正率

### 11.1 路由质量反馈（推迟到阶段 2 之后）

本小节**不属于 V1 的影子/直连本地范围**。阶段 1（影子模式）不产生可被打断的 DIRECT_LOCAL 语音回答，阶段 2 也可以在没有语音打断管线的情况下上线启用的时间/日期路径。下面的客户端状态快照、route-id 关联和单调时钟计时应当与 `FAST_MODEL` 工作（阶段 3+）一起落地，那时才有值得收集反馈的用户可见快速回答。这里写出来只是让追踪 schema 能向它生长，而不是让 V1 去实现它。

路由反馈应能从显式和隐式用户信号中观测到。

显式反馈示例：

1. 「不对」
2. 「我不是这个意思」
3. 「重新来」
4. 「不是问时间」

隐式反馈示例：

1. 在 `DIRECT_LOCAL` 语音回答期间的语音打断（barge-in）
2. 在 `DIRECT_LOCAL` 回答后不久的语音打断
3. 立即纠正所解读意图的追加发言

对语音来说，语音打断尤其有价值，因为它常意味着 assistant 答得太早或路由太窄。一个在短时间窗内被打断的直连本地回答，应被记为负向路由反馈，而不是自动当成唤醒词或 TTS 问题。

服务器不应从服务端时间戳推断精确的 TTS 播放状态。语音守护进程离麦克风、扬声器和本地播放时间线最近，所以它应在发送下一个用户轮次或打断事件时，附上一份客户端状态快照。

**时间差由语音守护进程计算，不由服务器算。** `time.monotonic()` 跨进程不保证可比，所以语音守护进程不应发送两个绝对单调时钟时间戳让服务器相减。相反，它在本地计算 `barge_in_after_tts_ms`（两次读时钟都发生在语音守护进程内），然后发送这一个时间差。

建议的客户端元数据：

```json
{
  "client_state": {
    "output_state": "playing_tts",
    "interrupted_route_id": "route_20260625_abc123",
    "barge_in_after_tts_ms": 2243
  }
}
```

服务器把这份快照存进追踪记录、与 `route_id` 关联，并直接把 `barge_in_after_tts_ms` 当作 `window_ms`。它绝不能把网络到达时间当成计时的真实来源。

建议的追踪形状：

```json
{
  "routing_feedback": {
    "turn_id": "turn_20260625_003",
    "route_id": "route_20260625_abc123",
    "signal": "barge_in",
    "polarity": "negative",
    "window_ms": 3000,
    "during_tts": true,
    "user_text": "不对，我是问去超市的时间"
  }
}
```

在扩展白名单或启用 `FAST_MODEL` 之前，这些反馈应喂给未来的评估和回放测试。

## 12. 延迟估算

下面的数字来自 [语音延迟优化](./voice/voice-latency-optimization.md) 中实测的「现在几点钟」轮次；权威的拆解以该文档为准。本文档不维护自己的延迟数字——当语音文档更新时，以这里的引用为准即可。

延迟应分两种口径看：

1. **端到端墙钟时间**：从唤醒词命中/开始录命令，到 assistant 首段音频出来。这个口径包含用户自己说话的时间。
2. **用户说完后的等待时间**：从用户停止说话，到 assistant 首段音频出来。这个口径更接近用户感知的「系统反应慢不慢」。

STT 总耗时本身还应继续拆开：

```text
STT 总耗时 = 说话时长 + 端点等待 + STT 请求
```

其中：

1. `speech_span`：用户实际说话时间，不应算作系统等待延迟。
2. `endpoint_silence` / `trailing_silence`：用户说完后，daemon 为了确认句子结束而等待的静音时间；这属于用户感知等待。
3. `stt_request`：打包/上传音频、STT 服务转写、返回文本；这也属于用户感知等待。

实测的「现在几点钟」语音基线按端到端墙钟口径大致是：

```text
STT 总耗时          ~3.18s   (采集 ~2.48s, 请求 ~0.70s)
agent provider（模型调用） ~1.38s
TTS 首段音频        ~1.39s
到首段音频总耗时     ~6.02s
```

但对用户感知等待，更有用的口径是：

```text
用户说完后的等待
  = 端点等待
  + STT 请求
  + agent provider / 本地回答
  + TTS 首段音频
```

启用 `DIRECT_LOCAL current_time` 后，被移除的是 `agent provider` 这一段：

```text
端点等待            不变
STT 请求            不变
本地回答            ~0.0s
TTS 首段音频        不变
用户说完后的等待     约减少 ~1.0s-1.4s
```

预期节省：

```text
对符合条件的确定性语音轮次，约 ~1.0s-1.4s
```

这并不解决 STT/TTS 延迟。DIRECT_LOCAL 只是为窄意图移除了完整的 agent provider（模型调用）。如果要继续压低用户感知等待，下一层应关注端点等待、STT 请求、TTS 首段音频；如果要隐藏长语音的等待，则需要实时/流式 STT，让系统在用户还没说完时就开始做部分语义理解。

对「现在几点钟」这种极短固定回答，TTS 首段音频仍然可能显得很贵。一个务实的补充优化是 **cached audio**：对 `DIRECT_LOCAL current_time` 的常见播报文本，使用同一个 OpenAI voice 预生成或按需生成后缓存到本地。命中缓存时，语音守护进程直接播放本地音频，绕过 OpenAI TTS 的首包延迟；未命中时仍回退到 OpenAI streaming TTS，并可把结果写入缓存。

这个优化只影响语音输出层，不改变路由语义：router 仍然只决定是否可以走 `DIRECT_LOCAL current_time`，cached audio 只负责让这个确定性答案更快被播出来。缓存 key、适用条件、答案空间边界等 rollout 细节见 §13 阶段 2。

## 13. 推出计划

### 阶段 0：设计

写本文档并就路由分类达成一致。

### 阶段 1：影子路由器

1. 加入确定性路由器。
2. 加入配置组。
3. 在重量级预检之前运行第 0 阶段。
4. 把路由决策记入追踪记录。
5. 保持硬性慢路径闸门先于白名单匹配。
6. 不改变执行。

成功标准：

1. 追踪记录清楚显示「本来会发生什么」。
2. 运行时行为零变化。
3. 近期语音轮次显示 `DIRECT_LOCAL` 会有多大比例适用。
4. 测试用例证明含糊/动作/引用类例子在白名单匹配之前就被路由到 `SLOW_AGENT`。

阶段 1 最小测试矩阵：

| 输入 | 归一化结果 | 硬性慢路径闸门 | 白名单 | 预期路由 | 备注 |
| --- | --- | --- | --- | --- | --- |
| `现在几点钟？` | `现在几点钟` | 无 | `current_time.zh.now_what_time` | `DIRECT_LOCAL current_time` | 精确命中 |
| `几点了？` | `几点了` | 无 | `current_time.zh.what_time_now` | `DIRECT_LOCAL current_time` | 精确命中 |
| `今天星期几？` | `今天星期几` | 无 | `weekday.zh.today_weekday` | `DIRECT_LOCAL weekday` | 精确命中 |
| `What time is it?` | `what time is it` | 无 | `current_time.en.what_time_is_it` | `DIRECT_LOCAL current_time` | 英文精确命中 |
| `请问现在几点了？` | `请问现在几点了` | 无 | 无 | `SLOW_AGENT` | V1 接受低召回 |
| `现在几点呀？` | `现在几点呀` | 无 | 无 | `SLOW_AGENT` | V1 接受低召回 |
| `现在几点钟，顺便提醒我四点开会` | `现在几点钟，顺便提醒我四点开会` | `compound_request` / `action_request` | 跳过 | `SLOW_AGENT` | 硬性慢路径闸门先于白名单 |
| `我昨天设置的闹钟是几点？` | `我昨天设置的闹钟是几点` | `memory_reference` / `action_reference` | 跳过 | `SLOW_AGENT` | 不是当前本地时间 |
| `现在天气怎么样？` | `现在天气怎么样` | `external_freshness` | 跳过 | `SLOW_AGENT` | 天气留给慢路径 |
| `取消文化的英文怎么说？` | `取消文化的英文怎么说` | 无或 `depth/general_question` | 无 | `SLOW_AGENT` | 避免裸子串动作闸门 |
| `今天几号，天气怎么样？` | `今天几号，天气怎么样` | `compound_request` / `external_freshness` | 跳过 | `SLOW_AGENT` | 复合请求 |

阶段 1 实现拆解（文件级，状态：已实现）：

1. **新建 `nanobot/agent/runtime_router.py`。** 内含：
   - `RouteDecision`（dataclass：`path` / `intents` / `matched_rules` / `blocked_reasons` / `reasons` / `shadow`，无 `confidence`）。
   - `IntentRule`（见 §7.4，每条规则最多一个 `intent`）。
   - 规则注册表（纯 Python：硬性慢路径闸门规则 + 直连本地白名单规则，各带 `priority`）。
   - `normalize(text)`（见 §7.1）。
   - `RuntimeRouter.decide_stage0(request, config) -> RouteDecision`，纯函数式、无 IO，绝不触碰记忆/检索/工具/provider。
2. **接入点（B 方）。** 在 `loop.py` 的 `_process_message` 开头、`query_preflight_pipeline.prepare(...)`（当前 `loop.py:341`）之前调用 `decide_stage0`。该处已在 `AgentRunner` 的 per-session lock 内（`runner.py` 的 `_invoke_loop_under_session_lock` 包住 `_process_message`），并能直接复用 loop 已有的 `request` / `session` / `trace_collector` / `on_progress`。阶段 1 **只记录决策、永远继续走 `prepare` + `_run_agent_loop`**，不分支执行。
3. **配置 schema。** 在 `nanobot/config/schema.py` 新增 `agents.dualThinking` 对应的 Pydantic model（见 §10 形状），默认 `enabled=false` / `mode="shadow"`；缺省时行为等价 disabled（见 §10 兼容性要求）。
4. **Trace。** 在 turn trace 里加 §11 的 `routing` 段（含 `turn_id` / `route_id`）。决策只写进 trace；§11 的聚合指标（`shadow_direct_local_rate` 等）阶段 1 先靠**离线扫 trace** 产出，不引入运行时计数器。
5. **测试 `tests/test_runtime_router.py`。**
   - `normalize()` 单测（标点、全/半角、首尾语气词、内部逗号保留）。
   - 每条 `IntentRule` 的正反样例。
   - 把上面的「阶段 1 最小测试矩阵」逐行转成断言，重点验证硬性慢路径闸门先于白名单、复合/动作/引用句走 `SLOW_AGENT`。

### 阶段 2：启用直连本地时间/日期

只启用：

1. 当前时间
2. 当前日期
3. 星期几

其余一切保留在 `SLOW_AGENT`。

成功标准：

1. 符合条件的轮次，「用户说完后的等待」（见 §12 口径）减少约 `1.0s-1.4s`；对应的墙钟指标 `totalToAudio` 也下降同样量级。
2. 日历/天气/记忆/动作类请求无回归。
3. 用户可见的回答格式与语音提示词策略保持一致。
4. 启用的直连本地轮次跳过完整预检、记忆检索、引用搜索、provider 调用（模型调用）和工具。

阶段 2 实现拆解（文件级，状态：已实现）：

1. **执行分支。** 在阶段 1 的接入点（`loop.py` `_process_message` 内、`prepare` 之前）把 shadow 改成可执行：当 `mode == "enabled"` 且 `decision.path == DIRECT_LOCAL` 且该意图已启用时，走 direct-local 分支并 `return`，**不再进入 `prepare` 和 `_run_agent_loop`**；否则按原路继续。实现为 `AgentLoop._try_direct_local()`：返回 `assistant.final` 事件表示已执行，返回 `None` 表示落回慢路径。
2. **答案渲染。** 新增 `nanobot/agent/direct_local.py` 的 `render_direct_local_answer(decision, request)`，按意图把 `RuntimeRequest.timestamp` + `client_timezone` 渲染成文本，遵守 §6.1 的三条规则（语言跟随话语、格式跟随 `client_output_mode`、`client_timezone` 缺失或无法解析则返回 `None` → 回到原路而非 direct-local 分支）。
   - **V1 简化：audio 与 text 输出格式相同。** 当前 time/date/weekday 的简洁形式对两种 `client_output_mode` 都合适，所以 V1 不分叉渲染。代码已按语言/意图分支，未来要为 `audio` 做更口语化的措辞时再分。
3. **持久化（复用现有管线，不可跳过）。** direct-local 分支构造 `all_runtime_messages = [system, user, assistant]`（`history_count=0`），调用 loop 已有的 `self.turn_persistence_pipeline.persist_completed_turn(...)`（`AgentLoop._persist_direct_local_turn()`）。history 由 `memory_backend.get_turn_history()` 读、`ingest_turn()` 写，是同一个 backend，所以下一轮上下文和恢复都不丢这一轮（见 §9）。
4. **emit。** 返回 `assistant.final` `RuntimeEvent`，与正常路径同一套机制由 runner 发布；路由元数据只进 trace，不进 session history。
5. **trace。** 把 §11 `routing` 段的 `executed` 置为 `true`。
   - **未实现 `actual_saved_latency_ms`，且有意为之。** 它需要「慢路径本来要花多久」的反事实，而 direct-local 恰恰跳过了慢路径，无法内联测出。不伪造一个数。真实节省应离线对比同类 query 的 enabled 轮次与历史 shadow 轮次（用 `would_save_provider_latency_ms` 作基准）。
6. **测试。** `tests/test_direct_local.py`（渲染：语言/意图/缺时区/无法解析时区/naive timestamp）与 `tests/test_loop_direct_local.py`（enabled 直连本地确实持久化 + 发 `assistant.final` + 跳过 `prepare`；shadow / slow / 缺时区均不执行不持久化）。

可选但推荐的语音优化：

1. 为 `DIRECT_LOCAL current_time` 增加 cached audio。
2. 缓存 key 应包含：intent、语言、时区、播报文本、TTS provider、model、voice、instructions/version。
3. 命中缓存时直接播放本地音频。
4. 未命中时使用 OpenAI streaming TTS，并把音频写入缓存。
5. 复杂回答仍使用 OpenAI streaming TTS，以保持语音质量和表达灵活性。

`current_time` 缓存的前提是**措辞固定、分钟粒度、不带秒**：

1. 缓存的过期安全性来自「先用当前时间生成播报文本、再按文本查缓存」——key 含播报文本，所以绝不会在错误的分钟播出过期时间。
2. 在固定措辞（如 `下午5点43分`）下，答案空间上界为一天 1440 个分钟串，预热后命中率很高。
3. 一旦措辞带秒、或同一时间存在多种说法（`17点43分` / `5点43分`），答案空间会爆炸，预生成不再划算；此时应退回纯按需缓存，或走未来的数字/片段拼接方案（见阶段 4）。

cached audio 的适用条件：

1. 答案短。
2. 回答模板固定。
3. 答案空间有限。
4. 不依赖复杂上下文。
5. 需要与 OpenAI TTS 保持一致音色。

V1 只先做 `current_time`。后续可以考虑：

1. `weekday`
   - 例如「今天星期四」。
   - 答案空间只有 7 个。
2. `current_date`
   - 例如「今天是六月二十五日」。
   - 一年 366 个候选，空间仍然很小。
3. 通用短反馈
   - 例如「好的」「已经完成」「我来处理」「没有找到」「请再说一遍」。
   - 更像语音系统反馈音效库，不属于 direct-local 路由本身。
4. 固定错误/降级短句
   - 例如「我现在无法连接服务」「这个我需要再确认一下」。
5. 窄范围单位换算回答
   - 例如「华氏 72 度是多少摄氏度」。
   - 结果由确定性公式计算，回答通常很短。
   - 这类答案空间比时间/星期大，不适合全量预生成；更适合按需缓存完整回答音频，或未来做数字/单位片段缓存。

暂不适合 cached audio 的场景：

1. 天气
   - 结果时效性强，答案空间大，措辞变化多。
2. 日历/邮件/文件等动作类任务
   - 涉及外部状态和任务细节。
3. 复杂 agent 回答
   - 不可枚举，继续使用 OpenAI streaming TTS。
4. 包含大量用户姓名、地点、事项的个性化回答
   - 缓存命中率低，也更容易带来隐私和过期问题。

### 阶段 3：快速模型影子评估

只在影子模式引入 `FAST_MODEL`。

1. 选定本地/小模型。
2. 仅用于离线对比或抽样影子评估。
3. 把回答质量与慢路径对比。

在评估显示质量可接受之前，不要为用户可见回答启用它。

### 阶段 4：重新考虑确定性快速工具

只有在直连本地和快速模型路由有了有用的追踪数据后，才重新审视一条独立的确定性工具路径。

候选示例刻意很窄：

1. 计算器
2. 单位换算
3. 给定明确时长的简单计时器

单位换算可以先从低风险、纯公式、无外部状态的集合开始：

1. 温度：华氏/摄氏互转。
2. 长度：英里/公里、英尺/米。
3. 重量：磅/公斤。

要求：

1. 输入必须包含明确数字和明确单位。
2. 单位必须来自白名单。
3. 公式必须确定，且不依赖网络、记忆或上下文。
4. 如果出现多个数值、多单位组合、上下文省略或复合任务，必须回退 `SLOW_AGENT`。
5. 语音输出可复用 cached audio，但优先按需缓存完整回答，而不是预生成所有数值组合。

非候选仍然是：

1. 日历创建/更新
2. 邮件/消息发送
3. 文件写入/删除
4. 没有明确工具可靠性的外部 web/新闻/天气

## 14. 安全与正确性规则

1. 路由器允许不完整。
2. 路由器不允许乐观。
3. 任何非平凡的含糊都走 `SLOW_AGENT`。
4. `FAST_MODEL` 不能直接执行非幂等工具。
5. `DIRECT_LOCAL` 不应依赖记忆、web 或 provider 输出（模型输出）。
6. V1 没有无模型的工具执行路径。
7. 任何改变外部状态的路由都需要走正常的 agent/action 策略。

## 15. 开放问题

1. 直连本地路由应在完整预检之后跑，还是在记忆/引用规划之前？
   - 答：在记忆/引用规划之前。
   - 理由：`DIRECT_LOCAL` 只有在避开重量级预检、检索和 provider 工作（模型工作）时才有回报。
   - 安全性靠把第 0 阶段白名单保持很窄、并先求值硬性慢路径闸门来保证。
2. 直连本地应支持文本/web 通道，还是只支持语音？
   - 路由器应与通道无关。
   - 回答风格可以取决于 `client_output_mode`。
3. 路由决策应存进 session history 吗？
   - 追踪记录应当存。
   - session history 大概不应包含内部路由元数据。
4. 用户纠正应如何被捕捉为路由质量反馈？
   - 答：把显式纠正和隐式语音打断信号记入追踪记录。
   - 未来的评估/回放系统应从这些反馈标注路由错误。
5. V1 应用手写规则还是本地 NLP 库？
   - 答：手写、带类型的规则。
   - 理由：V1 路由面有意很窄，依赖沉重的 NLP 会增加复杂度而收益不够。
6. V1 应用 `re`、自定义 FSM 还是 Aho-Corasick？
   - 答：Python `re` 加一个声明式规则注册表。
   - 理由：规则数和吞吐都很小；可解释性和逐规则测试比匹配器微优化更重要。
7. 谁来上报语音打断计时？
   - 答：语音守护进程应上报客户端侧的播放/打断状态。
   - 理由：服务端计时会被网络和进程调度抖动扭曲。

## 16. 建议

V1 实现为：

```text
确定性路由器
先上影子模式
只做 DIRECT_LOCAL 白名单
不做小模型优先
不做语音守护进程捷径
```

这给 nanobot 一个干净的混合路由基础，同时把现有 agent loop 保留为安全默认。

## Appendix A：Implementation Plan

本附录不是新设计，只是把落地顺序拆成可执行清单。

### A.1 Phase 1：Shadow Router

目标：只记录路由器会怎么判，不短路、不回答、不改变现有 agent 行为。

建议改动：

1. 新增 `RuntimeRouter`
   - 建议文件：`nanobot/agent/runtime_router.py`
   - 包含 `normalize(text)`、`IntentRule`、`RouteDecision`、规则注册表。
   - 先只支持 `current_time`、`current_date`、`weekday`。
   - 硬性慢路径闸门必须先于白名单。
2. 新增配置
   - 在 `nanobot/config/schema.py` 增加 `agents.dualThinking`。
   - 支持 `mode = "disabled" | "shadow" | "enabled"`。
   - 默认必须不改变行为；缺失配置时等价于 disabled 或 shadow no-op。
3. 接入追踪
   - turn trace 增加 `routing` 字段。
   - 包含 `turn_id`、`route_id`、`stage`、`path`、`intents`、`matched_rules`、`blocked_reasons`、`latency_ms`、`rule_engine_version`。
4. 接入执行链路
   - 放在 `QueryPreflightPipeline.prepare(...)` 之前。
   - 必须仍在 `AgentRunner` 的单 session 锁内。
   - shadow 模式下永远继续原有 agent path。
5. 测试
   - `normalize` 单测。
   - 规则注册表单测。
   - 硬性慢路径闸门优先级测试。
   - 白名单完整匹配测试。
   - shadow 模式行为不变测试。
   - trace 包含 `routing` 字段测试。

验收标准：

1. 所有现有 agent 行为不变。
2. trace 能看到每轮 Stage 0 路由决策。
3. 阶段 1 最小测试矩阵全部通过。
4. 含糊/动作/引用类 query 不会被误判为 `DIRECT_LOCAL`。

建议提交粒度：

1. router 数据结构 + 单测。
2. config schema。
3. trace schema / collector。
4. runtime wiring + 行为不变测试。

### A.2 Phase 2：Enable Direct Local

目标：在配置启用时，允许极窄的 direct-local intent 短路完整 agent path。

建议改动：

1. 新增 `DirectLocalResponder`
   - 只负责渲染 `current_time`、`current_date`、`weekday`。
   - 使用 `RuntimeRequest.timestamp`、`client_timezone`、`client_output_mode` 和命中规则语言。
   - 如果缺少 `client_timezone`，返回 `None`，调用方降级 `SLOW_AGENT`。
2. 启用短路
   - 只有 `mode = "enabled"` 才可短路。
   - 只有 `path == "direct_local"` 且 `len(intents) == 1` 才可短路。
   - 唯一 intent 必须来自启用的 direct-local 白名单。
3. 保持持久化
   - direct-local turn 仍要写 session store。
   - 用户消息和 assistant 回答都要写 JSONL transcript。
   - 路由元数据只进 trace，不进 session history。
4. 测试
   - direct-local responder 格式测试。
   - 缺失 timezone 回退测试。
   - enabled 模式短路测试。
   - session/transcript 持久化测试。
   - recovery 能看到 direct-local turn 的测试。

验收标准：

1. `current_time` 在 enabled 模式下不进入 preflight/provider/tool loop。
2. 日历、天气、记忆、动作类 query 仍走 `SLOW_AGENT`。
3. direct-local 回答短、稳定、符合语音输出规则。
4. 关闭配置后行为恢复原路径。

### A.3 Phase 3：Cached Audio for `current_time`

目标：在 `DIRECT_LOCAL current_time` 已稳定后，减少 OpenAI TTS 首包延迟。

建议改动：

1. 新增 cached audio 层
   - 缓存 key 包含 intent、语言、时区、播报文本、TTS provider、model、voice、instructions/version。
   - 缓存目录放在 nanobot 本地 workspace 或 voice cache 目录下。
2. 播放策略
   - cache hit：直接播放本地音频。
   - cache miss：使用 OpenAI streaming TTS，并把完整音频写入缓存。
3. 范围控制
   - V1 只做 `current_time`。
   - `weekday` / `current_date` 后续再加。
   - 复杂 agent 回答继续用 OpenAI streaming TTS。
4. 测试
   - cache key 稳定性测试。
   - cache hit 不调用 OpenAI TTS 测试。
   - cache miss 回退 OpenAI TTS 测试。
   - voice/model/instructions 变化后不会误用旧缓存测试。

验收标准：

1. cache hit 时 TTS 首段音频等待基本消失。
2. cache miss 行为与当前 OpenAI streaming TTS 一致。
3. 音色与普通 OpenAI TTS 保持一致。
4. 缓存不会跨 voice/model/instructions 错用。

### A.4 后续方向

1. 本地短命令识别
   - 参见 [本地 STT 与短命令识别延迟优化设计](./voice/local-stt-and-phrase-match-latency-design.md)。
   - 先 shadow `current_time`，再考虑启用。
2. 单位换算 / 计算器 / 简单计时器
   - 作为阶段 4 的确定性快速工具候选。
   - 必须有严格白名单和测试矩阵。
3. `FAST_MODEL`
   - 只做 shadow eval。
   - 不在 V1 直接启用用户可见回答。
