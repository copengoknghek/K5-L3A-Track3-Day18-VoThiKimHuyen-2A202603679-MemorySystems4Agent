from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    PROFILE_FIELDS,
    CompactMemoryManager,
    MemoryDecayTracker,
    UserProfileStore,
    estimate_tokens,
    extract_profile_updates,
)
from model_provider import build_chat_model, input_tokens_from_usage, message_text, turn_messages
from vi_text import normalize_text


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """TODO CP3: implement Agent B / Advanced Agent.

    Required memory layers:
    1. within-session memory
    2. persistent `User.md`
    3. compact memory for long threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        self._scoped_threads_by_id: dict[str, set[str]] = {}
        self.decay_tracker = MemoryDecayTracker()
        self._user_turn_counters: dict[str, int] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = (
            self._maybe_build_langchain_agent()
            if (not force_offline and self.config.live_mode)
            else None
        )

    def _scoped_thread_id(self, user_id: str, thread_id: str) -> str:
        scoped = f"{user_id}::{thread_id}"
        self._scoped_threads_by_id.setdefault(thread_id, set()).add(scoped)
        return scoped

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: route between offline mode and live mode.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """
        if self.langchain_agent is not None and not self.force_offline:
            return self._reply_live(user_id, thread_id, message)
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        scoped_ids = self._scoped_threads_by_id.get(thread_id)
        if not scoped_ids:
            return 0
        return sum(self.compact_memory.compaction_count(sid) for sid in scoped_ids)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: implement the deterministic advanced path.

        Pseudocode:
        1. Extract stable profile facts from the incoming message.
        2. Persist those facts into `User.md`.
        3. Append the message into compact memory.
        4. Estimate prompt-context load from `User.md` + summary + recent messages.
        5. Generate a response that can answer long-term recall questions.
        6. Append the assistant reply and update token counters.
        """
        turn_index = self._user_turn_counters.get(user_id, 0) + 1
        self._user_turn_counters[user_id] = turn_index

        updates = extract_profile_updates(message, min_confidence=self.config.confidence_threshold)
        for field_key, value in updates.items():
            self.profile_store.upsert_fact(user_id, field_key, value)
            self.decay_tracker.record(user_id, field_key, turn_index)

        scoped_thread = self._scoped_thread_id(user_id, thread_id)
        self.compact_memory.append(scoped_thread, "user", message)

        prompt_tokens = self._estimate_prompt_context_tokens(user_id, scoped_thread)
        reply_text = self._offline_response(user_id, scoped_thread, message)

        self.compact_memory.append(scoped_thread, "assistant", reply_text)

        turn_tokens = estimate_tokens(message) + estimate_tokens(reply_text)
        self.thread_tokens[thread_id] = self.thread_tokens.get(thread_id, 0) + turn_tokens
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens

        return {
            "response": reply_text,
            "prompt_tokens": prompt_tokens,
            "turn_tokens": turn_tokens,
            "mode": "offline",
        }

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """TODO CP3: estimate the context carried into one turn.

        Hint:
        - Include `User.md`
        - Include compact summary text
        - Include recent kept messages
        """
        profile_text = self.profile_store.read_text(user_id)
        ctx = self.compact_memory.context(thread_id)
        summary = str(ctx.get("summary", ""))
        messages: list[dict[str, str]] = list(ctx.get("messages", []))  # type: ignore[arg-type]

        total = estimate_tokens(profile_text) + estimate_tokens(summary)
        for msg in messages:
            total += estimate_tokens(f"{msg.get('role', '')}: {msg.get('content', '')}")
        return total

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """TODO CP3: return a deterministic answer using persisted memory.

        Make sure the advanced agent can answer questions like:
        - "Mình tên gì?"
        - "Hiện tại mình làm nghề gì?"
        - "Nhắc lại style trả lời mình thích"
        - questions in the long stress dataset
        """
        normalized = normalize_text(message)
        lowered = normalized.casefold()
        is_query = (
            normalized.endswith("?")
            or any(
                kw in lowered
                for kw in (
                    "tên gì",
                    "là ai",
                    "ở đâu",
                    "làm nghề gì",
                    "làm gì",
                    "nghề hiện tại",
                    "nghề nghiệp",
                    "nơi ở",
                    "style",
                    "kiểu trả lời",
                    "đồ uống",
                    "món ăn",
                    "thú cưng",
                    "nuôi con gì",
                    "quan tâm",
                    "nhắc lại",
                    "tóm tắt về mình",
                    "tóm tắt ngắn về mình",
                    "tóm tắt mình",
                    "tóm tắt hồ sơ",
                    "còn ở",
                )
            )
        )

        if not is_query:
            return "Mình đã cập nhật và ghi nhớ thông tin ổn định của bạn."

        raw_facts = self.profile_store.facts(user_id)
        label_to_key = {label: key for key, label in PROFILE_FIELDS.items()}
        facts_by_key: dict[str, str] = {}
        for label, value in raw_facts.items():
            key = label_to_key.get(label, label)
            facts_by_key[key] = value

        # Fallback: also extract facts from compact summary / recent messages in this thread if missing in profile.
        ctx = self.compact_memory.context(thread_id)
        summary_text = str(ctx.get("summary", ""))
        if summary_text:
            for k, v in extract_profile_updates(summary_text).items():
                facts_by_key.setdefault(k, v)

        if not facts_by_key:
            return "Mình chưa có thông tin hồ sơ phù hợp để trả lời câu hỏi này."

        field_keywords: dict[str, tuple[str, ...]] = {
            "name": ("tên", "là ai", "tóm tắt về mình", "tóm tắt ngắn về mình", "tóm tắt mình", "tóm tắt hồ sơ"),
            "location": ("ở đâu", "nơi ở", "sống", "còn ở"),
            "profession": ("nghề", "làm gì", "công việc", "tóm tắt về mình", "tóm tắt ngắn về mình", "tóm tắt mình", "tóm tắt hồ sơ"),
            "response_style": ("style", "kiểu trả lời", "trả lời"),
            "interests": ("quan tâm", "sở thích", "tóm tắt về mình", "tóm tắt ngắn về mình", "tóm tắt mình", "tóm tắt hồ sơ", "là ai"),
            "favorite_drink": ("đồ uống", "uống"),
            "favorite_food": ("món ăn", "ăn"),
            "pet": ("thú cưng", "nuôi"),
        }

        matched_parts: list[str] = []
        for key, kws in field_keywords.items():
            if any(kw in lowered for kw in kws) and key in facts_by_key:
                label = PROFILE_FIELDS.get(key, key)
                matched_parts.append(f"{label}: {facts_by_key[key]}")

        if matched_parts:
            return "Theo hồ sơ mình nhớ: " + "; ".join(matched_parts) + "."

        all_parts = [
            f"{PROFILE_FIELDS.get(k, k)}: {v}"
            for k, v in facts_by_key.items()
        ]
        return "Theo hồ sơ mình nhớ: " + "; ".join(all_parts) + "."

    def prune_decayed_facts(
        self,
        user_id: str,
        max_stale_turns: int,
        current_turn: int | None = None,
        min_strength: float = 0.4,
    ) -> list[str]:
        """Bonus B2: deterministically prune stale facts from User.md."""
        turn = self._user_turn_counters.get(user_id, 0) if current_turn is None else current_turn
        return self.decay_tracker.prune_store(
            self.profile_store,
            user_id=user_id,
            current_turn=turn,
            max_stale_turns=max_stale_turns,
            min_strength=min_strength,
        )

    def _reply_live(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Bonus B3: live path using LangChain chat model + persistent User.md + compact memory."""
        turn_index = self._user_turn_counters.get(user_id, 0) + 1
        self._user_turn_counters[user_id] = turn_index

        updates = extract_profile_updates(message, min_confidence=self.config.confidence_threshold)
        for field_key, value in updates.items():
            self.profile_store.upsert_fact(user_id, field_key, value)
            self.decay_tracker.record(user_id, field_key, turn_index)

        scoped_thread = self._scoped_thread_id(user_id, thread_id)
        self.compact_memory.append(scoped_thread, "user", message)

        profile_text = self.profile_store.read_text(user_id)
        ctx = self.compact_memory.context(scoped_thread)
        summary = str(ctx.get("summary", ""))
        recent_messages: list[dict[str, str]] = list(ctx.get("messages", []))  # type: ignore[arg-type]

        system_prompt = (
            "Bạn là trợ lý AI có bộ nhớ dài hạn. Trả lời ngắn gọn, chính xác bằng tiếng Việt "
            "dựa trên hồ sơ người dùng (User.md) và ngữ cảnh hội thoại.\n\n"
            f"=== USER PROFILE ===\n{profile_text or '(trống)'}\n\n"
            f"=== COMPACT SUMMARY ===\n{summary or '(trống)'}"
        )
        lc_messages = [("system", system_prompt)] + [
            (m["role"], m["content"]) for m in recent_messages
        ]

        ai_msg = self.langchain_agent.invoke(lc_messages)
        reply_text = message_text(ai_msg).strip() or "Mình đã ghi nhận."
        self.compact_memory.append(scoped_thread, "assistant", reply_text)

        provider_input_tokens = input_tokens_from_usage([ai_msg])
        prompt_tokens = (
            provider_input_tokens
            if provider_input_tokens is not None
            else self._estimate_prompt_context_tokens(user_id, scoped_thread)
        )
        turn_tokens = estimate_tokens(message) + estimate_tokens(reply_text)
        self.thread_tokens[thread_id] = self.thread_tokens.get(thread_id, 0) + turn_tokens
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens

        return {
            "response": reply_text,
            "prompt_tokens": prompt_tokens,
            "turn_tokens": turn_tokens,
            "mode": "live",
        }

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """
        return build_chat_model(self.config.model)
