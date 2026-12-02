from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, estimate_tokens, extract_profile_updates
from model_provider import build_chat_model, input_tokens_from_usage, message_text
from vi_text import normalize_text


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """TODO CP2: implement Agent A.

    Requirements:
    - Within-session memory only
    - No persistent `User.md`
    - Should forget long-term facts across new threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = (
            self._maybe_build_langchain_agent()
            if (not force_offline and self.config.live_mode)
            else None
        )

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: return the agent response and token accounting.

        Pseudocode:
        - If a live agent exists, call the live path.
        - Otherwise use a deterministic offline path.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """
        _ = user_id  # Baseline does not share memory across threads via user_id.
        if self.langchain_agent is not None and not self.force_offline:
            return self._reply_live(thread_id, message)
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        # TODO CP2: return cumulative agent token count for one thread.
        session = self.sessions.get(thread_id)
        return session.token_usage if session is not None else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        # TODO CP2: estimate how much prompt context this baseline kept processing.
        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session is not None else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _extract_thread_facts(self, messages: list[dict[str, str]]) -> dict[str, str]:
        facts: dict[str, str] = {}
        for msg in messages:
            if msg.get("role") == "user":
                updates = extract_profile_updates(msg.get("content", ""))
                facts.update(updates)
        return facts

    def _generate_offline_text(self, session: SessionState, message: str) -> str:
        normalized = normalize_text(message)
        lowered = normalized.casefold()
        is_query = (
            normalized.endswith("?")
            or any(
                kw in lowered
                for kw in (
                    "tên gì",
                    "là ai",
                    "là gì",
                    "ở đâu",
                    "làm nghề gì",
                    "làm gì",
                    "nuôi con gì",
                    "như thế nào",
                    "nhắc lại",
                    "cho mình biết",
                    "cho tôi biết",
                    "tóm tắt",
                    "nhớ gì",
                    "đặc điểm",
                    "thông tin của mình",
                    "sở thích của mình",
                )
            )
        )

        if not is_query:
            return "Mình đã ghi nhận thông tin trong phiên hội thoại hiện tại."

        facts = self._extract_thread_facts(session.messages)
        if not facts:
            return "Mình chưa có thông tin đó trong phiên hội thoại hiện tại."

        field_keywords: dict[str, tuple[str, ...]] = {
            "name": ("tên", "là ai"),
            "location": ("ở đâu", "nơi ở", "sống"),
            "profession": ("nghề", "làm gì", "công việc"),
            "response_style": ("style", "kiểu trả lời", "trả lời"),
            "interests": ("quan tâm", "sở thích", "thích gì"),
            "favorite_drink": ("đồ uống", "uống"),
            "favorite_food": ("món ăn", "ăn"),
            "pet": ("thú cưng", "nuôi"),
        }

        matched_parts: list[str] = []
        for key, kws in field_keywords.items():
            if any(kw in lowered for kw in kws) and key in facts:
                label = PROFILE_FIELDS.get(key, key)
                matched_parts.append(f"{label}: {facts[key]}")

        if matched_parts:
            return "Trong phiên này, mình nhớ: " + "; ".join(matched_parts) + "."

        general_query_cues = (
            "đặc điểm",
            "thông tin của mình",
            "tóm tắt",
            "nhớ gì",
            "nhắc lại",
            "cho mình biết",
            "cho tôi biết",
            "mình là ai",
        )
        if any(cue in lowered for cue in general_query_cues):
            all_parts = [f"{PROFILE_FIELDS.get(k, k)}: {v}" for k, v in facts.items()]
            return "Trong phiên này, mình nhớ: " + "; ".join(all_parts) + "."

        return "Mình chưa có thông tin đó trong phiên hội thoại hiện tại."

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: implement a simple offline behavior.

        Suggested behavior:
        - Store the new user message in the session
        - Generate a short deterministic reply
        - Update token counts
        - Never remember facts across different thread ids
        """
        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        prompt_tokens = sum(
            estimate_tokens(f"{m['role']}: {m['content']}") for m in session.messages
        )
        reply_text = self._generate_offline_text(session, message)

        session.messages.append({"role": "assistant", "content": reply_text})

        turn_tokens = estimate_tokens(message) + estimate_tokens(reply_text)
        session.token_usage += turn_tokens
        session.prompt_tokens_processed += prompt_tokens

        return {
            "response": reply_text,
            "prompt_tokens": prompt_tokens,
            "turn_tokens": turn_tokens,
            "mode": "offline",
        }

    def _reply_live(self, thread_id: str, message: str) -> dict[str, Any]:
        """Bonus B3: live path using LangChain chat model with within-thread memory only."""
        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})

        lc_messages = [
            ("system", "Bạn là trợ lý AI ngắn gọn. Chỉ dùng thông tin có trong phiên hội thoại hiện tại."),
            *[(m["role"], m["content"]) for m in session.messages],
        ]
        ai_msg = self.langchain_agent.invoke(lc_messages)
        reply_text = message_text(ai_msg).strip() or "Mình đã ghi nhận."
        session.messages.append({"role": "assistant", "content": reply_text})

        provider_input_tokens = input_tokens_from_usage([ai_msg])
        prompt_tokens = (
            provider_input_tokens
            if provider_input_tokens is not None
            else sum(estimate_tokens(f"{m['role']}: {m['content']}") for m in session.messages[:-1])
        )
        turn_tokens = estimate_tokens(message) + estimate_tokens(reply_text)
        session.token_usage += turn_tokens
        session.prompt_tokens_processed += prompt_tokens

        return {
            "response": reply_text,
            "prompt_tokens": prompt_tokens,
            "turn_tokens": turn_tokens,
            "mode": "live",
        }

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """
        return build_chat_model(self.config.model)
