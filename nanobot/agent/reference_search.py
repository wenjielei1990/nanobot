"""Reference search planning helpers for the agent runtime."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nanobot.core.contracts import (
    MemoryItem,
    MemoryRetrievalPlan,
    QuerySketch,
    ReferenceSearchPlan,
    ReferenceSnippet,
)

if TYPE_CHECKING:
    from memstore.protocol import MemStoreProtocol

    from nanobot.core.contracts import TranscriptStore


class _ReferenceSearchHeuristics:
    _TERM_PATTERN = re.compile(r"[a-z0-9_./:-]{3,}|[\u4e00-\u9fff]{2,}")
    _FILE_PATH_PATTERN = re.compile(
        r"(?P<path>[\w./-]+\.(?:py|md|txt|json|toml|ya?ml|ini|cfg|sh|js|ts|tsx|jsx|rs|go|java|c|cpp|h|hpp|html|css))",
        re.IGNORECASE,
    )

    _INTERNAL_CUES = (
        "remember",
        "recall",
        "what did i say",
        "what was",
        "did we discuss",
        "have we talked",
        "i mentioned",
        "you mentioned",
        "we talked",
        "we discussed",
        "last time",
        "earlier",
        "previously",
        "before",
        "history",
        "our conversation",
        "my conversation",
        "上次",
        "上周",
        "上个月",
        "前天",
        "昨天",
        "之前",
        "以前",
        "说过",
        "提过",
        "聊过",
        "讨论过",
        "我们",
        "我上次",
        "你刚才",
        "这个项目",
        "这个仓库",
        "这个 workspace",
    )
    _EXTERNAL_EXACT_CUES = (
        "today",
        "latest",
        "current",
        "now",
        "recent",
        "price",
        "weather",
        "forecast",
        "exchange rate",
        "version",
        "release",
        "announcement",
        "law",
        "regulation",
        "最新",
        "当前",
        "今天",
        "最近",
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
        "commit",
        "日期",
        "时间",
        "谁",
        "哪个",
        "哪条",
        "哪一个",
        "准确",
        "具体",
    )
    _SOFT_INTERNAL_CUES = (
        "summarize that",
        "summarize it again",
        "do you remember",
        "still remember",
        "remind me",
        "还记得",
        "记得",
        "再总结一下",
        "再说一下",
    )
    _QUOTE_CUES = (
        "quote",
        "quoted",
        "verbatim",
        "exact words",
        "原话",
        "原文",
        "逐字",
    )
    _WORKSPACE_CUES = (
        "file",
        "files",
        "path",
        "config",
        "parameter",
        "flag",
        "function",
        "class",
        "module",
        "api",
        "workspace",
        "repo",
        "repository",
        "code",
        "commit",
        "文件",
        "路径",
        "配置",
        "参数",
        "函数",
        "类",
        "模块",
        "接口",
        "代码",
        "仓库",
        "工作区",
    )
    _MODEL_FIRST_CANCEL_CUES = _EXTERNAL_EXACT_CUES + _EXACT_CUES + _INTERNAL_CUES
    _STOP_TERMS = {
        "what",
        "which",
        "when",
        "where",
        "who",
        "that",
        "this",
        "with",
        "from",
        "about",
        "have",
        "talked",
        "discussed",
        "mentioned",
        "remember",
        "recall",
        "history",
        "latest",
        "current",
        "today",
        "recent",
        "price",
        "weather",
        "version",
        "quote",
        "source",
        "exact",
        "path",
        "config",
        "parameter",
        "commit",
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
        "之前",
        "上次",
        "我们",
        "这个项目",
    }

    @classmethod
    def _normalize(cls, text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())

    @classmethod
    def _contains_any(cls, text: str, cues: tuple[str, ...]) -> bool:
        return any(cue in text for cue in cues)

    @classmethod
    def _content_to_text(cls, content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    parts.append(item["content"])
            return " ".join(parts)
        return ""

    @classmethod
    def _extract_terms(cls, text: str) -> list[str]:
        normalized = cls._normalize(text)
        seen: set[str] = set()
        terms: list[str] = []
        for term in cls._TERM_PATTERN.findall(normalized):
            candidates = [term]
            if re.fullmatch(r"[\u4e00-\u9fff]{4,}", term):
                candidates.extend(
                    term[index : index + 2] for index in range(len(term) - 1)
                )
            for candidate in candidates:
                if candidate in cls._STOP_TERMS or candidate in seen:
                    continue
                seen.add(candidate)
                terms.append(candidate)
        return terms

    @classmethod
    def _recent_history_text(
        cls, l1_history: list[dict[str, object]], *, limit: int = 8
    ) -> str:
        recent = l1_history[-limit:]
        return cls._normalize(
            " ".join(cls._content_to_text(item.get("content")) for item in recent)
        )

    @classmethod
    def _has_explicit_path(cls, text: str) -> bool:
        return bool(cls._FILE_PATH_PATTERN.search(text))


class DefaultReferenceSearchPlanner(_ReferenceSearchHeuristics):
    """Rule-based planner for exact-reference search."""

    def plan(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        query_sketch: QuerySketch | None = None,
    ) -> ReferenceSearchPlan:
        del session_key
        normalized = self._normalize(user_text)
        history_text = self._recent_history_text(l1_history)
        overlap_terms = set(self._extract_terms(user_text)) & set(
            self._extract_terms(history_text)
        )

        has_internal = self._contains_any(normalized, self._INTERNAL_CUES)
        has_external_exact = self._contains_any(normalized, self._EXTERNAL_EXACT_CUES)
        has_exact = self._contains_any(normalized, self._EXACT_CUES)
        has_soft_internal = self._contains_any(normalized, self._SOFT_INTERNAL_CUES)
        has_workspace = self._contains_any(
            normalized, self._WORKSPACE_CUES
        ) or self._has_explicit_path(user_text)
        has_quote = self._contains_any(normalized, self._QUOTE_CUES)

        if query_sketch is not None:
            knowledge_scope = query_sketch.knowledge_scope
        elif has_internal and has_external_exact:
            knowledge_scope = "mixed"
        elif has_internal:
            knowledge_scope = "internal"
        else:
            knowledge_scope = "external"

        route_kind = "model-first"
        if knowledge_scope == "internal":
            route_kind = "internal-only"
        elif knowledge_scope == "mixed":
            route_kind = "hybrid"
        elif self._contains_any(normalized, self._MODEL_FIRST_CANCEL_CUES):
            route_kind = "external-first"

        source_types: list[str] = []
        if knowledge_scope in {"internal", "mixed"}:
            if has_internal or not has_workspace:
                source_types.append("transcript")
            if has_workspace:
                source_types.append("workspace")

        level = "none"
        reason = "no_reference_needed"
        if knowledge_scope == "internal":
            if has_quote or has_exact or not overlap_terms:
                level = "hard"
                reason = "internal_exact_lookup"
            elif has_soft_internal:
                level = "soft"
                reason = "internal_recall_followup"
        elif knowledge_scope == "mixed":
            if source_types:
                level = "hard" if has_quote or has_exact else "soft"
                reason = "mixed_internal_resolution"

        if not source_types:
            level = "none"

        query_mode = "fact"
        if has_quote:
            query_mode = "quote"
        elif has_workspace:
            query_mode = "workspace"
        elif knowledge_scope == "mixed":
            query_mode = "resolve"

        metadata: dict[str, Any] = {
            "route_kind": route_kind,
            "evidence_mode": "exact" if level != "none" else "abstract",
            "l1_overlap_terms": sorted(overlap_terms),
            "query_sketch_present": query_sketch is not None,
        }
        if query_sketch is not None:
            metadata["query_sketch"] = {
                "knowledge_scope": query_sketch.knowledge_scope,
                "evidence_mode": query_sketch.evidence_mode,
                "view_hint": query_sketch.view_hint,
                "reasoning_hint": query_sketch.reasoning_hint,
                "entity_kind": query_sketch.entity_kind,
                "selector_kind": query_sketch.selector_kind,
                "external_fact_kind": query_sketch.external_fact_kind,
                "temporal_scope": query_sketch.temporal_scope,
                "internal_resolution_required": query_sketch.internal_resolution_required,
            }
        if knowledge_scope == "external" and route_kind == "external-first":
            metadata["unsupported_source_types"] = ["web"]

        return ReferenceSearchPlan(
            level=level,
            knowledge_scope=knowledge_scope,
            source_types=source_types,
            query_text=user_text.strip() or None,
            query_mode=query_mode,
            reason=reason,
            metadata=metadata,
        )


def enrich_reference_search_plan_from_memory(
    plan: ReferenceSearchPlan,
    *,
    memory_retrieval_plan: MemoryRetrievalPlan | None = None,
    external_memory: list[MemoryItem] | None = None,
) -> ReferenceSearchPlan:
    """Attach memory-derived hints to a reference plan without hard type coupling."""
    metadata = dict(plan.metadata)
    metadata["memory_plan_mode"] = (
        memory_retrieval_plan.mode if memory_retrieval_plan else None
    )
    metadata["abstract_memory_present"] = bool(external_memory)
    if external_memory:
        metadata["memory_hint_sources"] = sorted(
            {
                item.source
                for item in external_memory
                if isinstance(item.source, str) and item.source.strip()
            }
        )
    return ReferenceSearchPlan(
        level=plan.level,
        knowledge_scope=plan.knowledge_scope,
        source_types=list(plan.source_types),
        query_text=plan.query_text,
        query_mode=plan.query_mode,
        reason=plan.reason,
        metadata=metadata,
    )


class DefaultReferenceSearcher(_ReferenceSearchHeuristics):
    """Transcript/workspace-backed reference searcher with conservative defaults."""

    _WORKSPACE_SKIP_DIRS = {
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        "dist",
        "build",
        "transcripts",
        "memory",
        "cron",
    }
    _WORKSPACE_ALLOWED_SUFFIXES = {
        ".py",
        ".md",
        ".txt",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".sh",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".rs",
        ".go",
        ".java",
        ".c",
        ".cpp",
        ".h",
        ".hpp",
        ".html",
        ".css",
    }

    def __init__(
        self,
        *,
        transcript_store: "TranscriptStore | None" = None,
        workspace: Path | None = None,
        transcript_target_count: int = 80,
        max_snippets: int = 4,
        max_workspace_files: int = 400,
        max_file_bytes: int = 256_000,
        memstore: "MemStoreProtocol | None" = None,
        memstore_user_id: str = "local",
    ) -> None:
        self.transcript_store = transcript_store
        self.workspace = workspace
        self.transcript_target_count = transcript_target_count
        self.max_snippets = max_snippets
        self.max_workspace_files = max_workspace_files
        self.max_file_bytes = max_file_bytes
        self._memstore = memstore
        self._memstore_user_id = memstore_user_id

    def search(
        self,
        *,
        session_key: str,
        user_text: str,
        l1_history: list[dict[str, object]],
        plan: ReferenceSearchPlan,
    ) -> list[ReferenceSnippet]:
        del l1_history
        if plan.level == "none":
            return []

        snippets: list[ReferenceSnippet] = []
        if "transcript" in plan.source_types:
            snippets.extend(
                self._search_transcript(
                    session_key=session_key, user_text=user_text, plan=plan
                )
            )
        if "workspace" in plan.source_types:
            snippets.extend(self._search_workspace(user_text=user_text, plan=plan))

        deduped: list[ReferenceSnippet] = []
        seen: set[tuple[str, str]] = set()
        for item in snippets:
            key = (item.source_type, item.source_ref)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
            if len(deduped) >= self.max_snippets:
                break
        return deduped

    def _load_transcript_entries(self, session_key: str) -> list[dict[str, object]]:
        if self._memstore is not None:
            items = self._memstore.list_source_items(
                user_id=self._memstore_user_id,
                session_id=session_key,
                limit=self.transcript_target_count,
                order="asc",
            )
            entries: list[dict[str, object]] = []
            for item in items:
                if isinstance(item.content, list):
                    entries.extend(item.content)
            return entries
        if self.transcript_store is not None:
            return self.transcript_store.read_recent_entries(
                session_key,
                target_count=self.transcript_target_count,
            )
        return []

    def _search_transcript(
        self,
        *,
        session_key: str,
        user_text: str,
        plan: ReferenceSearchPlan,
    ) -> list[ReferenceSnippet]:
        query_text = plan.query_text or user_text
        query_terms = self._extract_terms(query_text)
        query_norm = self._normalize(query_text)
        entries = self._load_transcript_entries(session_key)
        if not entries:
            return []

        ranked: list[tuple[float, ReferenceSnippet]] = []
        total = len(entries) or 1
        for index, entry in enumerate(entries):
            text = self._content_to_text(entry.get("content")).strip()
            if not text:
                continue
            text_norm = self._normalize(text)
            score = 0.0
            matched_terms = [term for term in query_terms if term in text_norm]
            if query_norm and query_norm in text_norm:
                score += 6.0
            score += len(matched_terms) * 2.0
            if plan.query_mode == "quote" and entry.get("role") in {
                "user",
                "assistant",
            }:
                score += 0.5
            if score <= 0:
                continue

            score += index / total
            source_ref = str(
                entry.get("message_id") or f"{session_key}#entry-{index + 1}"
            )
            ranked.append(
                (
                    score,
                    ReferenceSnippet(
                        text=self._trim_text(text),
                        source_type="transcript",
                        source_ref=source_ref,
                        title=str(entry.get("role") or "transcript"),
                        timestamp=str(entry.get("timestamp"))
                        if entry.get("timestamp")
                        else None,
                        metadata={
                            "score": round(score, 3),
                            "matched_terms": matched_terms,
                        },
                    ),
                )
            )

        ranked.sort(key=lambda item: item[0], reverse=True)
        return [snippet for _, snippet in ranked[: self.max_snippets]]

    def _search_workspace(
        self,
        *,
        user_text: str,
        plan: ReferenceSearchPlan,
    ) -> list[ReferenceSnippet]:
        if self.workspace is None or not self.workspace.exists():
            return []

        query_text = plan.query_text or user_text
        query_terms = self._extract_terms(query_text)
        query_norm = self._normalize(query_text)
        explicit_paths = self._extract_explicit_paths(user_text)

        ranked: list[tuple[float, ReferenceSnippet]] = []
        for path in self._iter_workspace_files(explicit_paths):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if not text.strip():
                continue

            text_norm = self._normalize(text)
            rel_path = str(path.relative_to(self.workspace))
            filename_norm = self._normalize(rel_path)
            matched_terms = [
                term
                for term in query_terms
                if term in text_norm or term in filename_norm
            ]
            score = 0.0
            if query_norm and query_norm in text_norm:
                score += 6.0
            score += len(matched_terms)
            if any(term in filename_norm for term in query_terms):
                score += 2.0
            if explicit_paths and rel_path in explicit_paths:
                score += 4.0
            if score <= 0:
                continue

            snippet_text = self._extract_workspace_snippet(text, query_terms)
            ranked.append(
                (
                    score,
                    ReferenceSnippet(
                        text=snippet_text,
                        source_type="workspace",
                        source_ref=rel_path,
                        title=path.name,
                        metadata={
                            "score": round(score, 3),
                            "matched_terms": matched_terms,
                        },
                    ),
                )
            )

        ranked.sort(key=lambda item: item[0], reverse=True)
        return [snippet for _, snippet in ranked[: self.max_snippets]]

    def _extract_explicit_paths(self, text: str) -> set[str]:
        if self.workspace is None:
            return set()
        paths: set[str] = set()
        for match in self._FILE_PATH_PATTERN.finditer(text):
            raw = match.group("path")
            candidate = (self.workspace / raw).resolve()
            try:
                relative = candidate.relative_to(self.workspace.resolve())
            except ValueError:
                continue
            if candidate.is_file():
                paths.add(str(relative))
        return paths

    def _iter_workspace_files(self, explicit_paths: set[str]) -> list[Path]:
        if self.workspace is None:
            return []

        if explicit_paths:
            explicit_files = [
                self.workspace / rel_path for rel_path in sorted(explicit_paths)
            ]
            return [path for path in explicit_files if path.is_file()]

        files: list[Path] = []
        for path in self.workspace.rglob("*"):
            if len(files) >= self.max_workspace_files:
                break
            if not path.is_file():
                continue
            if any(part in self._WORKSPACE_SKIP_DIRS for part in path.parts):
                continue
            if path.suffix.lower() not in self._WORKSPACE_ALLOWED_SUFFIXES:
                continue
            try:
                if path.stat().st_size > self.max_file_bytes:
                    continue
            except OSError:
                continue
            files.append(path)
        return files

    @staticmethod
    def _trim_text(text: str, *, limit: int = 500) -> str:
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "..."

    def _extract_workspace_snippet(self, text: str, query_terms: list[str]) -> str:
        lines = text.splitlines()
        if not lines:
            return ""

        match_index = 0
        lowered_terms = [term.lower() for term in query_terms]
        for index, line in enumerate(lines):
            lowered = line.lower()
            if any(term in lowered for term in lowered_terms):
                match_index = index
                break

        start = max(0, match_index - 2)
        end = min(len(lines), match_index + 3)
        snippet = "\n".join(lines[start:end]).strip()
        return self._trim_text(snippet)
