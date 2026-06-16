"""Lightweight query sketching helpers for preflight routing."""

from __future__ import annotations

import re

from nanobot.core.contracts import QuerySketch


class DefaultQuerySketcher:
    """Cheap heuristic sketcher for preflight routing and reasoning hints."""

    _INTERNAL_CUES = (
        "remember",
        "recall",
        "what did i say",
        "did we discuss",
        "last time",
        "earlier",
        "before",
        "history",
        "our conversation",
        "上次",
        "上周",
        "上个月",
        "前几天",
        "昨天",
        "之前",
        "以前",
        "说过",
        "提过",
        "聊过",
        "讨论过",
        "我们",
        "刚才",
    )
    _EXTERNAL_EXACT_CUES = (
        "today",
        "latest",
        "current",
        "now",
        "price",
        "weather",
        "forecast",
        "exchange rate",
        "version",
        "release",
        "announcement",
        "law",
        "regulation",
        "today's",
        "最新",
        "当前",
        "今天",
        "现在",
        "价格",
        "天气",
        "汇率",
        "版本",
        "公告",
        "法规",
    )
    _EXACT_CUES = (
        "exact",
        "quote",
        "verbatim",
        "source",
        "citation",
        "link",
        "path",
        "config",
        "parameter",
        "flag",
        "version",
        "commit",
        "date",
        "time",
        "who",
        "when",
        "which",
        "原话",
        "原文",
        "出处",
        "链接",
        "路径",
        "配置",
        "参数",
        "版本",
        "日期",
        "时间",
        "谁",
        "哪个",
        "哪条",
        "哪一个",
        "准确",
        "具体",
    )
    _RECENT_CUES = (
        "recently",
        "these days",
        "lately",
        "recent",
        "最近",
        "前几天",
        "这几天",
        "最近一段时间",
    )
    _HISTORICAL_CUES = (
        "last month",
        "last year",
        "months ago",
        "years ago",
        "before",
        "previously",
        "earlier",
        "上个月",
        "去年",
        "以前",
        "之前",
    )
    _REFERENTIAL_CUES = (
        "the one",
        "that place",
        "that restaurant",
        "that file",
        "that framework",
        "that api",
        "that paper",
        "那个",
        "那家",
        "那个文件",
        "那个框架",
        "那个接口",
        "那篇论文",
    )
    _ENTITY_KIND_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("restaurant", ("restaurant", "restaurants", "餐厅", "饭店")),
        ("framework", ("framework", "框架")),
        ("file", ("file", "files", "文件")),
        ("api", ("api", "接口")),
        ("command", ("command", "commands", "命令")),
        ("config", ("config", "configuration", "配置")),
        ("paper", ("paper", "论文")),
    )
    _EXTERNAL_FACT_KIND_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("closing_time", ("close", "closing time", "hours", "几点关门", "营业时间")),
        ("latest_version", ("latest version", "stable version", "版本", "最新版")),
        ("price", ("price", "cost", "价格")),
        ("source", ("source", "citation", "出处", "引用")),
        ("link", ("link", "url", "官网", "链接")),
        ("weather", ("weather", "forecast", "天气", "预报")),
    )
    _SELECTOR_KIND_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("last_mentioned", ("last time", "last mentioned", "上次", "刚才")),
        (
            "previous_discussed",
            ("previously discussed", "before", "之前讨论", "之前说的"),
        ),
        ("explicit_name", ("called", "named", "叫做", "名为")),
    )

    @staticmethod
    def _normalize(text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())

    @staticmethod
    def _contains_any(text: str, cues: tuple[str, ...]) -> bool:
        return any(cue in text for cue in cues)

    @classmethod
    def _match_label(
        cls,
        text: str,
        mapping: tuple[tuple[str, tuple[str, ...]], ...],
    ) -> str | None:
        for label, cues in mapping:
            if cls._contains_any(text, cues):
                return label
        return None

    def sketch(
        self, *, user_text: str, l1_history: list[dict[str, object]]
    ) -> QuerySketch:
        del l1_history
        normalized = self._normalize(user_text)

        has_internal = self._contains_any(normalized, self._INTERNAL_CUES)
        has_external_exact = self._contains_any(normalized, self._EXTERNAL_EXACT_CUES)
        has_exact = self._contains_any(normalized, self._EXACT_CUES)
        has_recent = self._contains_any(normalized, self._RECENT_CUES)
        has_historical = self._contains_any(normalized, self._HISTORICAL_CUES)
        has_referential = self._contains_any(normalized, self._REFERENTIAL_CUES)

        if has_internal and has_external_exact:
            knowledge_scope = "mixed"
        elif has_internal:
            knowledge_scope = "internal"
        else:
            knowledge_scope = "external"

        evidence_mode = (
            "exact" if (has_exact or has_external_exact or has_internal) else "abstract"
        )

        view_hint = "current"
        temporal_scope = None
        if has_historical:
            view_hint = "historical"
            temporal_scope = "historical"
        elif has_recent:
            view_hint = "recent_episodic"
            temporal_scope = "recent"

        entity_kind = self._match_label(normalized, self._ENTITY_KIND_CUES)
        external_fact_kind = self._match_label(
            normalized, self._EXTERNAL_FACT_KIND_CUES
        )
        selector_kind = self._match_label(normalized, self._SELECTOR_KIND_CUES)

        internal_resolution_required = knowledge_scope == "mixed" or (
            knowledge_scope == "internal" and has_referential
        )

        if (
            knowledge_scope == "mixed"
            or view_hint == "historical"
            or has_external_exact
        ):
            reasoning_hint = "SLOW_REQUIRED"
            routing_confidence = 0.85
            parser_confidence = 0.82
        elif (
            knowledge_scope == "internal"
            or view_hint == "recent_episodic"
            or evidence_mode == "exact"
        ):
            reasoning_hint = "FAST_THEN_ESCALATE"
            routing_confidence = 0.72
            parser_confidence = 0.7
        else:
            reasoning_hint = "FAST_OK"
            routing_confidence = 0.88
            parser_confidence = 0.86

        cues: list[str] = []
        if has_internal:
            cues.append("internal")
        if has_external_exact:
            cues.append("external_exact")
        if has_exact:
            cues.append("exact")
        if has_recent:
            cues.append("recent")
        if has_historical:
            cues.append("historical")
        if has_referential:
            cues.append("referential")

        return QuerySketch(
            knowledge_scope=knowledge_scope,
            evidence_mode=evidence_mode,
            view_hint=view_hint,
            reasoning_hint=reasoning_hint,
            entity_kind=entity_kind,
            selector_kind=selector_kind,
            external_fact_kind=external_fact_kind,
            temporal_scope=temporal_scope,
            internal_resolution_required=internal_resolution_required,
            parser_confidence=parser_confidence,
            routing_confidence=routing_confidence,
            metadata={"cues": cues},
        )
