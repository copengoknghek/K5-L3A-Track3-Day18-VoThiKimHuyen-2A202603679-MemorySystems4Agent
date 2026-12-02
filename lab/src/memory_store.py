from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import re

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

_NOISE_PATTERNS = [
    r"\bchỉ là câu đùa\b",
    r"\bnói đùa\b",
    r"\bđùa thôi\b",
    r"\bchỉ là nơi đi họp\b",
    r"\bđịa điểm đi họp\b",
    r"\bnơi họp\b",
    r"\bđi họp ở\b",
    r"\bcông tác ở\b",
    r"\bđi công tác\b",
]

_RETRACTION_PATTERNS = [
    r"\bkhông còn\b",
    r"\bkhông phải\b",
    r"\bkhông sống\b",
    r"\bkhông ở\b",
    r"\bhết thích\b",
    r"\bđã nghỉ\b",
    r"\bđừng nói\b",
    r"\bđừng lấy\b",
    r"\bthông tin cũ\b",
]

_LOW_CONFIDENCE_PATTERNS = [
    r"\bcó lẽ\b",
    r"\bhình như\b",
    r"\bchắc là\b",
    r"\bnghe nói\b",
    r"\bchưa chắc\b",
    r"\bkhông chắc\b",
    r"\bcó thể sẽ\b",
    r"\bđang cân nhắc\b",
    r"\bdự định\b",
    r"\btạm thời\b",
]

_HIGH_CONFIDENCE_PATTERNS = [
    r"\bchắc chắn\b",
    r"\bhiện tại\b",
    r"\bchính thức\b",
    r"\bđính chính\b",
    r"\bvẫn là\b",
    r"\bchuyển sang\b",
    r"\bđổi sang\b",
]


def _estimate_clause_confidence(clause: str) -> float:
    """Bonus B1: estimate confidence in [0.0, 1.0] for an extracted fact clause."""
    lowered = clause.lower()
    if any(re.search(pat, lowered) for pat in _LOW_CONFIDENCE_PATTERNS):
        return 0.45
    if any(re.search(pat, lowered) for pat in _HIGH_CONFIDENCE_PATTERNS):
        return 0.95
    return 0.85


def _normalize_whitespace(text: str) -> str:
    return normalize_text(text)


def _split_clauses(sentence: str) -> list[str]:
    parts = re.split(
        r"(?:[;:]|\s+chứ\s+|\s+nhưng\s+|,\s*(?=(?:mình|tôi|giờ|hiện tại|nghề|còn|chưa|đừng|vì|nếu|công việc|đang|vẫn|bạn|tên|nơi|style|món|đồ uống|thú cưng|chuyển|đổi)\b)|\s+và\s+(?=(?:mình|tôi|đang|hiện tại|giờ|vẫn|thích|sống|ở|làm|nuôi|uống|ăn|chuyển|đổi)\b))",
        sentence,
        flags=re.IGNORECASE,
    )
    return [_normalize_whitespace(p) for p in parts if p and p.strip()]


def _clean_extracted_value(field_name: str, raw_value: str) -> str:
    val = _normalize_whitespace(raw_value)
    if not val:
        return ""
    if field_name in {"name", "location", "profession", "favorite_drink", "favorite_food", "pet"}:
        val = re.split(
            r"\b(?:và đang|và mình|và tôi|nhưng|chứ|để|mỗi ngày|như cũ|cho|nữa|nhé|nha|vì|khi|nếu)\b",
            val,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
    else:
        val = re.split(
            r"\b(?:nhưng|chứ|vì|khi nói|như mình từng nhắc|nếu có thể)\b",
            val,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
    val = val.strip(" .!?,:;")
    lowered = val.casefold()
    if not val or lowered in {"gì", "con gì", "ở đâu", "ai", "mình thích", "của mình"} or lowered.startswith("và "):
        return ""
    return val


def _is_question(sentence: str) -> bool:
    s = sentence.strip()
    if s.endswith("?"):
        return True
    lowered = s.lower()
    question_starters = (
        "ai ",
        "gì ",
        "sao ",
        "tại sao ",
        "vì sao ",
        "khi nào ",
        "ở đâu ",
        "bao nhiêu ",
        "thế nào ",
        "như thế nào ",
        "có phải ",
        "bạn có biết ",
        "bạn có thể nhắc",
        "bạn thử nhớ",
        "nhắc lại",
        "hãy nhắc",
        "tóm tắt",
        "cho mình biết",
        "cho tôi biết",
    )
    question_phrases = (
        " là gì",
        " tên gì",
        " con gì",
        " ở đâu",
        " làm nghề gì",
        " như thế nào",
        " phải không",
        " đúng không",
        " nhắc lại ",
        " hỏi lại ",
        " hỏi tiếp ",
    )
    question_endings = (" hả", " nhỉ", " chứ", " là gì", " ở đâu", " tên gì", " con gì")
    return (
        lowered.startswith(question_starters)
        or any(phrase in lowered for phrase in question_phrases)
        or lowered.endswith(question_endings)
    )


def _has_noise_or_retraction(text: str) -> bool:
    lowered = text.lower()
    if any(re.search(pat, lowered) for pat in _NOISE_PATTERNS):
        return True
    if any(re.search(pat, lowered) for pat in _RETRACTION_PATTERNS):
        return True
    return False

def estimate_tokens(text: str) -> int:
    """TODO CP1: implement a simple token estimator.

    Example idea:
    - Strip whitespace
    - Return 0 for empty text
    - Approximate tokens from character count, e.g. len(text) / 4
    """

    if not text:
        return 0
    cleaned = _normalize_whitespace(text)
    if not cleaned:
        return 0
    return max(1, (len(cleaned) + 3) // 4)

@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`.

    TODO CP1:
    - Map each user id to one markdown file
    - Support read / write / edit operations
    - Optionally expose helpers like `facts()` or `upsert_fact()`
    """

    root_dir: Path

    def _safe_slug(self, user_id: str) -> str:
        raw = (user_id or "").strip()
        if not raw or ".." in raw or "/" in raw or "\\" in raw or ":" in raw:
            raise ValueError(f"Invalid user_id: {user_id!r}")
        if re.fullmatch(r"[A-Za-z0-9_-]+", raw):
            return raw
        base_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_") or "user"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        return f"{base_slug}_{digest}"

    def path_for(self, user_id: str) -> Path:
        # TODO CP1: slugify or sanitize the user id before building the file path.
        base = self.root_dir.resolve()
        slug = self._safe_slug(user_id)
        candidate = (base / slug / "User.md").resolve()
        if not candidate.is_relative_to(base):
            raise ValueError(f"Invalid user_id path traversal attempt: {user_id!r}")
        return candidate
    
    def read_text(self, user_id: str) -> str:
        # TODO CP1: return file content or an empty default markdown profile.
        path = self.path_for(user_id)
        if not path.exists() or not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        # TODO CP1: write markdown to disk and return the file path.
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        # TODO CP1: replace one occurrence inside User.md and return whether it changed.
        if not search_text:
            return False
        current = self.read_text(user_id)
        if search_text not in current:
            return False
        updated = current.replace(search_text, replacement, 1)
        self.write_text(user_id, updated)
        return True

    def file_size(self, user_id: str) -> int:
        # TODO CP1: return the current file size in bytes.
        path = self.path_for(user_id)
        if not path.exists() or not path.is_file():
            return 0
        return path.stat().st_size

    def facts(self, user_id: str) -> dict[str, str]:
        """Trích các dòng dạng `- Field: value` từ hồ sơ nếu có."""
        result: dict[str, str] = {}
        for line in self.read_text(user_id).splitlines():
            match = re.match(r"^\s*-\s*([^:]+):\s*(.+?)\s*$", line)
            if match:
                result[match.group(1).strip()] = match.group(2).strip()
        return result

    def upsert_fact(self, user_id: str, field_key: str, value: str) -> str:
        """Cập nhật hoặc thêm một fact dạng bullet vào hồ sơ."""
        label = PROFILE_FIELDS.get(field_key, field_key)
        entry = f"- {label}: {value.strip()}"
        current = self.read_text(user_id)
        lines = current.splitlines() if current else ["# User Profile"]
        prefix = f"- {label}:"
        replaced = False
        for idx, line in enumerate(lines):
            if line.startswith(prefix):
                lines[idx] = entry
                replaced = True
                break
        if not replaced:
            lines.append(entry)
        new_content = "\n".join(lines).strip() + "\n"
        self.write_text(user_id, new_content)
        return new_content

    def remove_fact(self, user_id: str, field_key: str) -> bool:
        """Xóa một fact dạng bullet khỏi hồ sơ; trả True nếu có xóa."""
        current = self.read_text(user_id)
        if not current:
            return False
        label = PROFILE_FIELDS.get(field_key, field_key)
        prefix = f"- {label}:"
        lines = current.splitlines()
        kept = [line for line in lines if not line.startswith(prefix)]
        if len(kept) == len(lines):
            return False
        new_content = "\n".join(kept).strip()
        self.write_text(user_id, (new_content + "\n") if new_content else "")
        return True


def extract_profile_updates_with_confidence(message: str) -> dict[str, tuple[str, float]]:
    """Bonus B1: extract stable profile facts along with a heuristic confidence score in [0, 1]."""
    cleaned_message = _normalize_whitespace(message)
    if not cleaned_message:
        return {}

    updates: dict[str, tuple[str, float]] = {}

    field_patterns: dict[str, list[str]] = {
        "name": [
            r"(?:tên (?:tôi|mình) là|(?:mình|tôi) tên là|gọi (?:mình|tôi) là)\s+([A-ZÀ-Ỹa-zà-ỹ0-9_-]+(?:\s+[A-ZÀ-Ỹa-zà-ỹ0-9_-]+){0,4})",
        ],
        "location": [
            r"(?:(?:chuyển|đổi)\s+(?:sang|về|tới|đến)(?:\s+sống)?\s+ở|sống ở|đang ở|vẫn ở|ở tại|quê ở|sống tại|(?:mình|tôi) ở)\s+([A-ZÀ-Ỹa-zà-ỹ0-9.-]+(?:\s+[A-ZÀ-Ỹa-zà-ỹ0-9.-]+){0,3})",
        ],
        "profession": [
            r"(?:(?:chuyển|đổi)\s+(?:sang|thành)(?!\s+(?:sống|ở)\b)(?:\s+làm)?|làm nghề|nghề(?: nghiệp)?(?: hiện tại| của mình)?(?: vẫn)? là|đang làm|(?:mình|tôi) làm|^làm|là một)\s+([A-ZÀ-Ỹa-zà-ỹ0-9/ -]{2,50})",
        ],
        "response_style": [
            r"(?:thích (?:kiểu )?trả lời|style trả lời(?: mình thích)?(?: là)?|trả lời theo kiểu|muốn(?: bạn)? trả lời|hãy trả lời|giữ câu trả lời)\s+([A-ZÀ-Ỹa-zà-ỹ0-9, -]{2,60})",
        ],
        "interests": [
            r"(?:quan tâm(?: nhiều)? (?:tới|đến)|thích tìm hiểu về|(?:mình|tôi) (?:vẫn )?thích (?!trả lời|uống|ăn|kiểu))\s*([A-ZÀ-Ỹa-zà-ỹ0-9, -]{2,60})",
        ],
        "favorite_drink": [
            r"(?:thích uống|đồ uống yêu thích(?: của mình)? là|mê uống|vẫn uống)\s+([A-ZÀ-Ỹa-zà-ỹ0-9, -]{2,40})",
        ],
        "favorite_food": [
            r"(?:thích ăn|món ăn yêu thích(?: của mình)? là|mê ăn)\s+([A-ZÀ-Ỹa-zà-ỹ0-9, -]{2,40})",
        ],
        "pet": [
            r"(?:nuôi(?: một)?|có một con|thú cưng(?: của mình)? là)\s+([A-ZÀ-Ỹa-zà-ỹ0-9, -]{2,40})",
        ],
    }

    location_cues = re.compile(
        r"\b(?:sống|đang ở|vẫn ở|ở tại|quê ở|(?:chuyển|đổi)\s+(?:sang|về|tới|đến)(?:\s+sống)?\s+ở|(?:mình|tôi)\s+ở)\b",
        flags=re.IGNORECASE,
    )

    for raw_sentence in split_sentences(cleaned_message):
        sentence = _normalize_whitespace(raw_sentence)
        if not sentence or _is_question(sentence):
            continue

        for clause in _split_clauses(sentence):
            if not clause or _is_question(clause) or _has_noise_or_retraction(clause):
                continue

            confidence = _estimate_clause_confidence(clause)

            # Prefer canonical known location right after the location cue in this clause.
            clause_has_known_location = False
            cue_match = location_cues.search(clause)
            if cue_match:
                found_locations = find_known_locations(clause)
                after_cue = [(loc, pos) for loc, pos in found_locations if pos >= cue_match.end() - 1]
                if after_cue:
                    updates["location"] = (after_cue[0][0], confidence)
                    clause_has_known_location = True
                elif found_locations:
                    updates["location"] = (found_locations[-1][0], confidence)
                    clause_has_known_location = True

            for field_name, patterns in field_patterns.items():
                if field_name == "location" and clause_has_known_location:
                    continue
                for pat in patterns:
                    m = re.search(pat, clause, flags=re.IGNORECASE)
                    if m:
                        val = _clean_extracted_value(field_name, m.group(1))
                        if val and not _has_noise_or_retraction(val):
                            updates[field_name] = (val, confidence)
                            break

    return updates


def extract_profile_updates(message: str, min_confidence: float = 0.0) -> dict[str, str]:
    """TODO CP1: convert raw user text into stable profile facts.

    Field cần nhớ: xem `PROFILE_FIELDS` ở đầu file.

    Không cần viết regex cho mọi cách nói. Hai hướng đều hợp lệ:
    - đơn giản: giữ các câu khẳng định ổn định (bỏ câu hỏi) làm "ghi chú", recall bằng từ khoá
    - có cấu trúc (bonus): tách thành field theo `PROFILE_FIELDS`

    Có thể dùng helper cho sẵn trong `vi_text.py`: `normalize_text()`, `split_sentences()`,
    `find_known_locations()`.

    Pseudocode:
    1. Tách câu, bỏ câu hỏi.
    2. Lấy fact từ câu khẳng định; cẩn thận với đính chính ("không còn...", "giờ chuyển sang...")
       và nhiễu ("chỉ là câu đùa", "chỉ là nơi đi họp").
    3. Return only the facts that are confidently present in the message.
    """
    scored = extract_profile_updates_with_confidence(message)
    return {
        field_key: value
        for field_key, (value, confidence) in scored.items()
        if confidence >= min_confidence
    }


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """TODO CP1: create a compact summary of older messages.

    This can be heuristic text concatenation first.
    Later, you can replace it with an LLM-based summary if desired.
    """

    if not messages or max_items <= 0:
        return ""

    selected = messages[-max_items:]
    items: list[str] = []
    for msg in selected:
        role = _normalize_whitespace(msg.get("role", "user"))
        content = _normalize_whitespace(msg.get("content", ""))
        if not content:
            continue
        if len(content) > 120:
            content = content[:117].rstrip() + "..."
        items.append(f"[{role}] {content}")

    return "|".join(items)


@dataclass
class CompactMemoryManager:
    """TODO CP1: implement compact memory for long threads.

    Goal:
    - Keep recent messages in full
    - When the thread grows too large, move older content into a summary
    - Track how many compactions happened for benchmarking
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _ensure_thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {
                "messages": [],
                "summary": "",
                "compactions": 0,
            }
        return self.state[thread_id]

    def _thread_tokens(self, thread_state: dict[str, object]) -> int:
        summary = str(thread_state.get("summary", ""))
        messages: list[dict[str, str]] = list(thread_state.get("messages", []))  # type: ignore[arg-type]
        total = estimate_tokens(summary)
        for msg in messages:
            total += estimate_tokens(f"{msg.get('role', '')}: {msg.get('content', '')}")
        return total

    def append(self, thread_id: str, role: str, content: str) -> None:
        # TODO CP1:
        # 1. create thread state if missing
        # 2. append the new message
        # 3. trigger compaction if needed
        thread = self._ensure_thread(thread_id)
        messages: list[dict[str, str]] = list(thread["messages"])  # type: ignore[assignment]
        messages.append({"role": role, "content": content})
        thread["messages"] = messages

        if self._thread_tokens(thread) > self.threshold_tokens and len(messages) > max(0, self.keep_messages):
            keep_n = max(0, self.keep_messages)
            older = messages[: len(messages) - keep_n] if keep_n > 0 else messages
            recent = messages[len(messages) - keep_n:] if keep_n > 0 else []

            new_chunk_summary = summarize_messages(older)
            prev_summary = str(thread.get("summary", ""))

            if prev_summary and new_chunk_summary:
                merged_summary = f"{prev_summary} || {new_chunk_summary}"
            else:
                merged_summary = new_chunk_summary or prev_summary

            thread["summary"] = merged_summary
            thread["messages"] = recent
            thread["compactions"] = int(thread.get("compactions", 0)) + 1

    def context(self, thread_id: str) -> dict[str, object]:
        # TODO CP1: return per-thread state with keys like messages, summary, compactions.
        thread = self._ensure_thread(thread_id)
        messages: list[dict[str, str]] = list(thread.get("messages", []))  # type: ignore[arg-type]
        return {
            "messages": [dict(m) for m in messages],
            "summary": str(thread.get("summary", "")),
            "compactions": int(thread.get("compactions", 0)),
        }

    def compaction_count(self, thread_id: str) -> int:
        # TODO CP1: return number of compactions for this thread.
        thread = self._ensure_thread(thread_id)
        return int(thread.get("compactions", 0))


@dataclass
class FactDecayEntry:
    last_seen_turn: int
    access_count: int = 1


@dataclass
class MemoryDecayTracker:
    """Bonus B2: deterministic turn-based memory decay tracker for persistent facts."""

    decay_rate: float = 0.08
    reinforcement_bonus: float = 0.05
    entries: dict[str, dict[str, FactDecayEntry]] = field(default_factory=dict)

    def record(self, user_id: str, field_key: str, turn_index: int) -> None:
        user_entries = self.entries.setdefault(user_id, {})
        existing = user_entries.get(field_key)
        if existing is None:
            user_entries[field_key] = FactDecayEntry(last_seen_turn=turn_index, access_count=1)
        else:
            existing.last_seen_turn = max(existing.last_seen_turn, turn_index)
            existing.access_count += 1

    def strength(self, user_id: str, field_key: str, current_turn: int) -> float:
        entry = self.entries.get(user_id, {}).get(field_key)
        if entry is None:
            return 0.0
        stale_turns = max(0, current_turn - entry.last_seen_turn)
        base = max(0.0, 1.0 - self.decay_rate * stale_turns)
        boost = self.reinforcement_bonus * min(entry.access_count - 1, 4)
        return round(min(1.0, base + boost), 4)

    def expired_fields(
        self,
        user_id: str,
        current_turn: int,
        max_stale_turns: int,
        min_strength: float = 0.4,
    ) -> list[str]:
        user_entries = self.entries.get(user_id, {})
        expired: list[str] = []
        for field_key, entry in list(user_entries.items()):
            stale_turns = max(0, current_turn - entry.last_seen_turn)
            if stale_turns > max_stale_turns or self.strength(user_id, field_key, current_turn) < min_strength:
                expired.append(field_key)
        return expired

    def prune_store(
        self,
        store: UserProfileStore,
        user_id: str,
        current_turn: int,
        max_stale_turns: int,
        min_strength: float = 0.4,
    ) -> list[str]:
        removed: list[str] = []
        for field_key in self.expired_fields(user_id, current_turn, max_stale_turns, min_strength):
            if store.remove_fact(user_id, field_key):
                removed.append(field_key)
            self.entries.get(user_id, {}).pop(field_key, None)
        return removed
