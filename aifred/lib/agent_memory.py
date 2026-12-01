"""Agent long-term memory using ChromaDB.

Each agent gets its own ChromaDB collection for persistent memory.
Agents can write to their own collection and read from all collections.
Memory is retrieved via semantic search and injected into the agent's context.

Uses the ChromaDB server and the embedding function from embeddings.py
(shared with the document store).
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any, Optional

from .browser_push import notify_changed
from .config import (
    AGENT_MEMORY_COLLECTION_PREFIX,
    AGENT_MEMORY_DISTANCE_THRESHOLD,
    AGENT_MEMORY_QUERY_MAX_CHARS,
    AGENT_MEMORY_RECENT_COUNT,
    AGENT_MEMORY_RESULTS,
    AGENT_MEMORY_SUMMARY_MAX_CHARS,
    DEFAULT_OLLAMA_URL,
    PROJECT_ROOT,
)
from .embeddings import OLLAMA_EMBEDDING_MODEL
from .function_calling import Tool, ToolKit
from .logging_utils import log_message
from .plugin_base import load_tool_description, load_tool_parameters
from .security import TIER_READONLY, TIER_WRITE_DATA
from .user_error import Missing

# The agent memory tools and their tiers — one list for toolkit, agent
# editor and tool pills.
MEMORY_TOOL_TIERS: dict[str, int] = {
    "read_memory": TIER_READONLY,
    "store_memory": TIER_WRITE_DATA,
    "update_memory": TIER_WRITE_DATA,
    "delete_memory": TIER_WRITE_DATA,
}


def summary_fits_index(summary: str) -> bool:
    """Whether a summary can be an entry's line in the memory index.

    The summary is also what gets embedded for search: one line of at most
    AGENT_MEMORY_SUMMARY_MAX_CHARS characters. Shared by the memory tools and
    the memory browser.
    """
    text = summary.strip()
    return "\n" not in text and len(text) <= AGENT_MEMORY_SUMMARY_MAX_CHARS


class AgentMemory:
    """Agent memory backed by ChromaDB collections.

    One collection per agent. Write-own, read-all.
    """

    def __init__(self, host: "str | None" = None, port: "int | None" = None) -> None:
        from .chroma_client import chroma_client
        from .embeddings import OllamaEmbeddingFunction

        # None = config-Werte (CHROMA_HOST/CHROMA_PORT) — Factory-SSOT
        self._client = chroma_client(host, port)
        self._client.heartbeat()
        # Memory ops are single-shot reads/writes (recall + store_memory),
        # never bulk — query mode (CPU, keep_alive=0) is right.
        self._embed_fn = OllamaEmbeddingFunction(
            model_name=OLLAMA_EMBEDDING_MODEL,
            host=DEFAULT_OLLAMA_URL,
            mode="query",
        )
        self._collections: dict[str, Any] = {}
        log_message("AgentMemory connected to ChromaDB")

    def _collection(self, agent_id: str) -> Any:
        """Get or create a collection for an agent (cached)."""
        if agent_id not in self._collections:
            self._collections[agent_id] = self._client.get_or_create_collection(
                name=f"{AGENT_MEMORY_COLLECTION_PREFIX}{agent_id}",
                metadata={"agent": agent_id, "embedding_model": OLLAMA_EMBEDDING_MODEL},
                embedding_function=self._embed_fn,
            )
        return self._collections[agent_id]

    async def store(
        self, agent_id: str, content: str, memory_type: str, summary: str,
        session_id: str = "",
    ) -> str:
        """Store a memory in the agent's collection.

        The summary is used as the document (embedded for search),
        the full content goes into metadata.
        """
        return await asyncio.to_thread(self._store, agent_id, content, memory_type, summary, session_id)

    def _store(self, agent_id: str, content: str, memory_type: str, summary: str, session_id: str) -> str:
        col = self._collection(agent_id)

        doc_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()

        col.add(
            ids=[doc_id],
            documents=[summary],
            metadatas=[{
                "agent_id": agent_id,
                "date": now,
                "type": memory_type,
                "summary": summary,
                "content": content,
                "session_id": session_id,
            }],
        )
        log_message(f"AgentMemory({agent_id}): stored {doc_id[:8]} [{memory_type}] {summary[:60]}")
        notify_changed("memory")
        return f"Memory {doc_id[:8]} stored: [{memory_type}] {summary}"

    def _resolve_id(self, agent_id: str, memory_id: str) -> str:
        """Resolve a full memory ID or unique ID prefix to the stored ID.

        Raises ValueError if the prefix matches zero or multiple entries.
        """
        col = self._collection(agent_id)
        all_ids: list[str] = col.get(include=[])["ids"]
        matches = [i for i in all_ids if i.startswith(memory_id)]
        if len(matches) != 1:
            raise ValueError(
                f"Memory ID '{memory_id}' matches {len(matches)} entries — "
                "use the exact ID shown in your memory context"
            )
        return matches[0]

    def stored_summary(self, agent_id: str, memory_id: str) -> str:
        """Summary of one memory as stored (referenced by ID or unique ID prefix)."""
        col = self._collection(agent_id)
        full_id = self._resolve_id(agent_id, memory_id)
        meta = col.get(ids=[full_id], include=["metadatas"])["metadatas"][0]
        return str(meta.get("summary", ""))

    async def update(
        self, agent_id: str, memory_id: str, content: str, summary: str,
        memory_type: str = "", session_id: str = "",
    ) -> str:
        """Update an existing memory (referenced by ID or unique ID prefix)."""
        return await asyncio.to_thread(self._update, agent_id, memory_id, content, summary, memory_type, session_id)

    def _update(
        self, agent_id: str, memory_id: str, content: str, summary: str, memory_type: str, session_id: str,
    ) -> str:
        col = self._collection(agent_id)
        full_id = self._resolve_id(agent_id, memory_id)

        if not memory_type:
            existing = col.get(ids=[full_id], include=["metadatas"])
            memory_type = existing["metadatas"][0].get("type", "")

        now = datetime.now(UTC).isoformat()
        col.update(
            ids=[full_id],
            documents=[summary],
            metadatas=[{
                "agent_id": agent_id,
                "date": now,
                "type": memory_type,
                "summary": summary,
                "content": content,
                "session_id": session_id,
            }],
        )
        log_message(f"AgentMemory({agent_id}): updated {full_id[:8]} [{memory_type}] {summary[:60]}")
        notify_changed("memory")
        return f"Memory {full_id[:8]} updated: [{memory_type}] {summary}"

    async def read(self, agent_id: str, memory_id: str) -> str:
        """Full text of one memory (referenced by ID or unique ID prefix)."""
        return await asyncio.to_thread(self._read, agent_id, memory_id)

    def _read(self, agent_id: str, memory_id: str) -> str:
        col = self._collection(agent_id)
        full_id = self._resolve_id(agent_id, memory_id)
        meta = col.get(ids=[full_id], include=["metadatas"])["metadatas"][0]
        return (
            f"[{full_id[:8]} | {meta.get('date', '')[:10]}, {meta.get('type', '')}] "
            f"{meta.get('summary', '')}\n\n{meta.get('content', '')}"
        )

    async def delete(self, agent_id: str, memory_id: str) -> str:
        """Delete a memory (referenced by ID or unique ID prefix)."""
        return await asyncio.to_thread(self._delete, agent_id, memory_id)

    def _delete(self, agent_id: str, memory_id: str) -> str:
        col = self._collection(agent_id)
        full_id = self._resolve_id(agent_id, memory_id)

        existing = col.get(ids=[full_id], include=["metadatas"])
        summary = existing["metadatas"][0].get("summary", "")
        col.delete(ids=[full_id])
        log_message(f"AgentMemory({agent_id}): deleted {full_id[:8]} {summary[:60]}")
        notify_changed("memory")
        return f"Memory {full_id[:8]} deleted: {summary}"

    def clear(self, agent_id: str) -> int:
        """Delete every memory of an agent; returns how many were deleted."""
        col = self._collection(agent_id)
        ids = col.get(include=[])["ids"]
        if ids:
            col.delete(ids=ids)
        log_message(f"AgentMemory({agent_id}): cleared {len(ids)} memories")
        notify_changed("memory")
        return len(ids)

    def find_by_session(self, agent_id: str, session_id: str) -> list[str]:
        """Find memory IDs for a given session_id."""
        col = self._collection(agent_id)
        if col.count() == 0:
            return []
        results = col.get(
            where={"session_id": session_id},
            include=[],
        )
        return results["ids"] if results["ids"] else []

    def update_by_session(self, agent_id: str, session_id: str, new_content: str) -> None:
        """Update existing session summary with new content."""
        ids = self.find_by_session(agent_id, session_id)
        if not ids:
            return
        col = self._collection(agent_id)
        now = datetime.now(UTC).isoformat()
        col.update(
            ids=ids,
            documents=[new_content[:120]] * len(ids),
            metadatas=[{
                "agent_id": agent_id,
                "date": now,
                "type": "session_summary",
                "summary": new_content[:120],
                "content": new_content,
                "session_id": session_id,
            }] * len(ids),
        )
        notify_changed("memory")

    async def recall(
        self, agent_id: str, query: str, n_results: int = AGENT_MEMORY_RESULTS,
    ) -> list[dict[str, Any]]:
        """Query an agent's memory by semantic similarity. Only the start of a long query is embedded
        (``AGENT_MEMORY_QUERY_MAX_CHARS``); the request itself is not shortened."""
        return await asyncio.to_thread(self._recall, agent_id, query, n_results)

    def _recall(self, agent_id: str, query: str, n_results: int) -> list[dict[str, Any]]:
        col = self._collection(agent_id)
        if col.count() == 0:
            return []

        if len(query) > AGENT_MEMORY_QUERY_MAX_CHARS:
            log_message(
                f"Agent memory: semantic search uses the first {AGENT_MEMORY_QUERY_MAX_CHARS} "
                f"of {len(query)} characters of the request"
            )
        results = col.query(
            query_texts=[query[:AGENT_MEMORY_QUERY_MAX_CHARS]],
            n_results=min(n_results, col.count()),
            include=["metadatas", "distances"],
        )

        memories = []
        for i, dist in enumerate(results["distances"][0]):
            if dist > AGENT_MEMORY_DISTANCE_THRESHOLD:
                continue
            meta = results["metadatas"][0][i]
            memories.append({
                "id": results["ids"][0][i],
                "summary": meta.get("summary", ""),
                "content": meta.get("content", ""),
                "type": meta.get("type", ""),
                "date": meta.get("date", ""),
                "distance": dist,
            })
        return memories

    def counts(self) -> dict[str, int]:
        """How many memories each agent has, for every agent with a collection (also one deleted since:
        its entries are still there to read, edit or delete)."""
        return {
            collection.name.removeprefix(AGENT_MEMORY_COLLECTION_PREFIX): collection.count()
            for collection in self._client.list_collections()
            if collection.name.startswith(AGENT_MEMORY_COLLECTION_PREFIX)
        }

    def entries(self, agent_id: str) -> list[dict[str, Any]]:
        """Every memory of the agent, newest first."""
        col = self._collection(agent_id)
        if col.count() == 0:
            return []
        all_data = col.get(include=["metadatas"])
        entries = [
            {
                "id": all_data["ids"][i],
                "summary": meta.get("summary", ""),
                "content": meta.get("content", ""),
                "type": meta.get("type", ""),
                "date": meta.get("date", ""),
                "session_id": meta.get("session_id", ""),
            }
            for i, meta in enumerate(all_data["metadatas"])
        ]
        entries.sort(key=lambda e: e["date"], reverse=True)
        return entries

    async def recall_context(
        self, agent_id: str, query: str,
        n_semantic: int = AGENT_MEMORY_RESULTS,
        n_recent: int = AGENT_MEMORY_RECENT_COUNT,
    ) -> list[dict[str, Any]]:
        """The agent's whole memory as an index, newest first.

        Every entry is listed, so the agent sees duplicates and what to
        correct. The ``n_recent`` newest entries and the semantic hits for
        ``query`` are marked ``expanded``: their content goes into the context
        too; for the others the agent calls read_memory.
        """
        entries = await asyncio.to_thread(self.entries, agent_id)
        if not entries:
            return []
        expanded = {e["id"] for e in entries[:n_recent]}
        expanded.update(m["id"] for m in await self.recall(agent_id, query, n_results=n_semantic))
        for entry in entries:
            entry["expanded"] = entry["id"] in expanded
        return entries

    def make_toolkit(self, agent_id: str, session_id: str = "") -> ToolKit:
        """Create a ToolKit with memory tools bound to a specific agent."""

        def check_summary(summary: str) -> None:
            # The summary is the entry's line in the memory index (and what is
            # embedded for search): refuse, never truncate - the model rewrites it.
            if not summary_fits_index(summary):
                raise ValueError(load_tool_description(PROJECT_ROOT, "memory_summary_too_long").format(
                    length=len(summary.strip()), max_chars=AGENT_MEMORY_SUMMARY_MAX_CHARS,
                ))

        def check_content(content: str, summaries: list[str]) -> None:
            # A summary line copied into the content goes stale with the next
            # update (2026-10-04: the psalm list kept "zuletzt Psalm 84" in its
            # content under a summary saying Psalm 122). A content that is
            # nothing but the summary is fine - short facts have no more.
            lines = {line.strip() for line in content.splitlines()}
            for summary in summaries:
                line = summary.strip()
                if line and line in lines and content.strip() != line:
                    raise ValueError(
                        load_tool_description(PROJECT_ROOT, "memory_content_repeats_summary").format(line=line)
                    )

        async def store_memory(content: str, memory_type: str, summary: str) -> str:
            check_summary(summary)
            check_content(content, [summary])
            return await self.store(agent_id, content, memory_type, summary, session_id=session_id)

        async def update_memory(memory_id: str, content: str, summary: str, memory_type: str = "") -> str:
            check_summary(summary)
            check_content(content, [summary, await asyncio.to_thread(self.stored_summary, agent_id, memory_id)])
            return await self.update(
                agent_id, memory_id, content, summary,
                memory_type=memory_type, session_id=session_id,
            )

        async def delete_memory(memory_id: str) -> str:
            return await self.delete(agent_id, memory_id)

        async def read_memory(memory_id: str) -> str:
            return await self.read(agent_id, memory_id)

        # Descriptions and parameter schemas live in prompts/tools/ — same
        # layout and loaders as a plugin's prompts/tools/.
        summary_limit = {"max_chars": AGENT_MEMORY_SUMMARY_MAX_CHARS}
        return ToolKit(tools=[
            Tool(
                name="store_memory",
                tier=MEMORY_TOOL_TIERS["store_memory"],
                owner_gated=True,
                description=load_tool_description(PROJECT_ROOT, "store_memory"),
                parameters=load_tool_parameters(PROJECT_ROOT, "store_memory", values=summary_limit),
                executor=store_memory,
            ),
            Tool(
                name="update_memory",
                tier=MEMORY_TOOL_TIERS["update_memory"],
                owner_gated=True,
                description=load_tool_description(PROJECT_ROOT, "update_memory"),
                parameters=load_tool_parameters(PROJECT_ROOT, "update_memory", values=summary_limit),
                executor=update_memory,
            ),
            # Own-memory delete is WRITE_DATA, not WRITE_SYSTEM: update_memory
            # (tier 2) already replaces content entirely, so a higher delete
            # tier would protect nothing — and the owner should be able to
            # say "forget that" via external channels (owner tier = 2).
            Tool(
                name="delete_memory",
                tier=MEMORY_TOOL_TIERS["delete_memory"],
                owner_gated=True,
                description=load_tool_description(PROJECT_ROOT, "delete_memory"),
                parameters=load_tool_parameters(PROJECT_ROOT, "delete_memory"),
                executor=delete_memory,
            ),
            Tool(
                name="read_memory",
                tier=MEMORY_TOOL_TIERS["read_memory"],
                owner_gated=True,
                description=load_tool_description(PROJECT_ROOT, "read_memory"),
                parameters=load_tool_parameters(PROJECT_ROOT, "read_memory"),
                executor=read_memory,
            ),
        ], _agent_id=agent_id, _session_id=session_id)


def format_memory_context(
    memories: list[dict[str, Any]],
    agent_id: str = "",
    lang: str = "de",
) -> str:
    """Format retrieved memories for injection into the prompt, with the agent's template
    ``prompts/{lang}/{agent_id}/memory_context.txt`` (every agent gets one when it is created,
    from prompts/<lang>/agent-template/; there is no shared one)."""
    if not memories:
        return ""

    # One index line per entry; the expanded ones (newest + semantic hits)
    # carry their full content, the rest is fetched with read_memory. No
    # truncation: a cut entry looks complete to the model, and lists grow at
    # the end, so a cut would hide exactly the newest items.
    lines: list[str] = []
    for mem in memories:
        date_str = mem["date"][:10] if mem["date"] else "?"
        lines.append(f"- [{mem['id'][:8]} | {date_str}, {mem['type']}] {mem['summary']}")
        if mem["expanded"] and mem["content"] and mem["content"] != mem["summary"]:
            # Every content line indented, so a list inside the content
            # cannot pass for further index entries.
            lines.extend(f"    {line}" for line in mem["content"].splitlines() if line.strip())
    memories_text = "\n".join(lines)

    # The agent's own template (no shared one)
    from pathlib import Path
    prompts_dir = Path(__file__).parent.parent.parent / "prompts"
    template_path = prompts_dir / lang / agent_id / "memory_context.txt"

    if not template_path.exists():
        return ""

    template = template_path.read_text(encoding="utf-8").strip()
    return template.replace("{memories}", memories_text)


async def prepare_agent_toolkit(
    agent_id: str,
    user_query: str,
    lang: str = "de",
    memory_enabled: bool = True,
    research_tools_enabled: bool = True,
    session_id: str | None = None,
    llm_history: list | None = None,
    max_tier: int = 4,
    source: str = "browser",
    metadata: dict | None = None,
    trust: str = "external",
) -> tuple[str, Optional["ToolKit"]]:
    """Prepare combined toolkit (memory + research tools) for an agent.

    Args:
        agent_id: Agent identifier
        user_query: User's question (for memory recall)
        lang: Language for memory context
        memory_enabled: Include memory tools (store_memory)
        research_tools_enabled: Include the plugin tools (web_search, web_fetch, …)
        session_id: If set, memories from this session are excluded (already in chat history)
        max_tier: Maximum security tier for tools in this context
        source: Origin of the request (browser/email/discord/cron/webhook)
        trust: Owner verdict of the sender (resolve_trust_label); gates the
            memory context and tools together with source (in_owner_context)

    Returns:
        (memory_context_str, toolkit) — the memories (a message before the question), combined toolkit: only the
        tools the agent's list in agents.json names (none, so no toolkit, for an empty list).

    Raises:
        Missing: the agent has no entry in agents.json
    """
    from .agent_config import get_agent_config

    agent_cfg = get_agent_config(agent_id)
    if agent_cfg is None:   # no entry, no rights: not "every tool"
        raise Missing("unknown_agent", agent=agent_id)
    all_tools: list[Tool] = []
    memory_tools: list[Tool] = []
    memory_ctx = ""

    # Memory tools + context — both only in owner contexts: the index holds
    # personal entries a foreign sender must not see.
    from .security import in_owner_context
    if memory_enabled and in_owner_context(source, trust):
        memory = get_agent_memory()
        if memory:
            memories = await memory.recall_context(agent_id, user_query)
            if memories:
                memory_ctx = format_memory_context(memories, agent_id=agent_id, lang=lang)
            memory_tools = memory.make_toolkit(agent_id, session_id=session_id or "").tools

    # All other tools via plugin system
    if research_tools_enabled:
        from .plugin_base import PluginContext
        from .plugin_registry import collect_plugin_tools

        ctx = PluginContext(
            agent_id=agent_id,
            lang=lang,
            session_id=session_id or "",
            user_query=user_query,
            max_tier=max_tier,
            source=source,
            trust=trust,
            llm_history=llm_history or [],
            metadata=metadata or {},
        )

        # Tool plugins and channel plugin tools (e.g. discord_send)
        for _owner, plugin_tools in collect_plugin_tools(ctx):
            all_tools.extend(plugin_tools)
        # The core's own tools: there with every plugin off
        from .image_describe import describe_image_tools
        all_tools.extend(describe_image_tools(ctx))

        # Document-RAG-Auto-Inject wurde bewusst entfernt: Agenten suchen
        # selbst via search_documents (mit Folder-Filter). Das vermeidet
        # Anchoring-Bias und gibt dem Modell volle Recherche-Hoheit.

    # Security: filter tools by tier before building toolkit
    from .security import (
        DELIVERY_CHANNEL_KEY,
        filter_tools_by_tier,
        filter_tools_for_source,
    )
    all_tools = filter_tools_for_source(
        filter_tools_by_tier(all_tools, max_tier), source, (metadata or {}).get(DELIVERY_CHANNEL_KEY, ""),
    )
    # Memory writes are gated by the owner check above, not by the tier: a
    # scheduler job below the owner's tier is still the owner's.
    all_tools = memory_tools + all_tools

    # The agent's rights (agents.json): only the tools its list names
    allowed = set(agent_cfg.tools)
    all_tools = [t for t in all_tools if t.name in allowed]

    toolkit = ToolKit(
        tools=all_tools,
        _session_id=session_id or "",
        _agent_id=agent_id,
        _source=source,
        _max_tier=max_tier,
    ) if all_tools else None
    return memory_ctx, toolkit


# Singleton
_instance: AgentMemory | None = None


def get_agent_memory() -> AgentMemory | None:
    """Get the global AgentMemory instance. Returns None if ChromaDB unavailable."""
    global _instance
    if _instance is None:
        try:
            _instance = AgentMemory()
        except Exception as e:  # noqa: BLE001 — without ChromaDB the agent works, it just has no memory
            log_message(f"AgentMemory unavailable: {e}")
            return None
    return _instance
