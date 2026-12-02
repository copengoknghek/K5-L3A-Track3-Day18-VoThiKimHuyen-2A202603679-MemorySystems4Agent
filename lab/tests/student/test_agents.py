from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unicodedata

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def make_config(tmp_path: Path):
    """TODO CP5: build an isolated config for tests."""

    # Hint:
    # - point `state_dir` into tmp_path
    # - reduce compact threshold so compaction happens quickly in tests
    base_dir = Path(__file__).resolve().parents[3]
    base_config = load_config(base_dir)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return replace(
        base_config,
        state_dir=state_dir,
        compact_threshold_tokens=120,
        compact_keep_messages=2,
        live_mode=False,
    )


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """TODO CP5: verify `User.md` can be created, updated, and edited."""
    store = UserProfileStore(tmp_path / "profiles")

    assert store.read_text("alice") == ""
    assert store.file_size("alice") == 0

    initial = "# User Profile\n- Nơi ở hiện tại: Đà Nẵng và Đà Nẵng\n"
    written_path = store.write_text("alice", initial)
    assert written_path.exists()
    assert written_path == store.path_for("alice")
    assert store.read_text("alice") == initial
    assert store.file_size("alice") == len(initial.encode("utf-8"))

    # edit_text replaces only the first occurrence and returns True.
    assert store.edit_text("alice", "Đà Nẵng", "Huế") is True
    assert store.read_text("alice") == "# User Profile\n- Nơi ở hiện tại: Huế và Đà Nẵng\n"
    assert store.edit_text("alice", "không tồn tại", "Hà Nội") is False

    # User isolation and path containment.
    store.write_text("bob", "# User Profile\n- Nơi ở hiện tại: Cần Thơ\n")
    assert "Cần Thơ" not in store.read_text("alice")
    with pytest.raises(ValueError):
        store.path_for("../../escape")


def test_compact_trigger(tmp_path: Path) -> None:
    """TODO CP5: verify long threads trigger compaction."""
    _ = tmp_path
    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("thread_a", "user", "Mình tên là Minh Thư.")
    assert manager.compaction_count("thread_a") == 0

    for idx in range(8):
        manager.append(
            "thread_a",
            "user",
            f"Đoạn ngữ cảnh kỹ thuật dài dùng để kích hoạt nén lịch sử hội thoại số {idx}. " * 4,
        )

    ctx = manager.context("thread_a")
    assert manager.compaction_count("thread_a") >= 2
    assert ctx["compactions"] == manager.compaction_count("thread_a")
    assert isinstance(ctx["summary"], str) and ctx["summary"].strip()
    assert "minh thư" in _norm(str(ctx["summary"]))
    assert len(ctx["messages"]) == 2

    # Unrelated thread stays isolated with 0 compactions.
    manager.append("thread_b", "user", "Xin chào.")
    assert manager.compaction_count("thread_b") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """TODO CP5: verify advanced remembers across sessions and baseline does not."""
    cfg = make_config(tmp_path)
    baseline = BaselineAgent(cfg, force_offline=True)
    advanced = AdvancedAgent(cfg, force_offline=True)

    intro = "Mình tên là Bảo Ngọc. Mình đang sống ở Quy Nhơn và làm data engineer."
    baseline.reply("ngoc", "train", intro)
    advanced.reply("ngoc", "train", intro)

    # Baseline remembers inside the same thread, forgets in a fresh thread.
    same_thread_base = _norm(baseline.reply("ngoc", "train", "Mình tên gì và ở đâu?")["response"])
    fresh_thread_base = _norm(baseline.reply("ngoc", "fresh", "Mình tên gì và ở đâu?")["response"])
    assert "bảo ngọc" in same_thread_base and "quy nhơn" in same_thread_base
    assert "bảo ngọc" not in fresh_thread_base and "quy nhơn" not in fresh_thread_base
    assert baseline.memory_file_size("ngoc") == 0

    # Advanced remembers across a fresh thread AND after recreating the instance.
    restarted = AdvancedAgent(cfg, force_offline=True)
    fresh_thread_adv = _norm(restarted.reply("ngoc", "fresh", "Mình tên gì, ở đâu và làm nghề gì?")["response"])
    assert "bảo ngọc" in fresh_thread_adv
    assert "quy nhơn" in fresh_thread_adv
    assert "data engineer" in fresh_thread_adv
    assert restarted.memory_file_size("ngoc") > 0


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """TODO CP5: compare prompt load of baseline vs advanced on a long thread."""
    cfg = make_config(tmp_path)
    baseline = BaselineAgent(cfg, force_offline=True)
    advanced = AdvancedAgent(cfg, force_offline=True)

    for idx in range(20):
        turn = ("Phân tích kiến trúc hệ thống phân tán và tối ưu bộ nhớ hội thoại dài. " * 6) + str(idx)
        baseline.reply("reader", "long_thread", turn)
        advanced.reply("reader", "long_thread", turn)

    assert advanced.compaction_count("long_thread") > 0
    assert baseline.compaction_count("long_thread") == 0
    assert 0 < advanced.prompt_token_usage("long_thread") < baseline.prompt_token_usage("long_thread")


def test_correction_noise_and_user_isolation_outside_dataset(tmp_path: Path) -> None:
    """Extra out-of-dataset verification for correction, noise filtering, and multi-user isolation."""
    cfg = make_config(tmp_path)
    agent = AdvancedAgent(cfg, force_offline=True)

    agent.reply("u1", "s1", "Mình tên là Minh Thư. Mình sống ở Quy Nhơn và làm data analyst.")
    agent.reply("u1", "s1", "Mình không còn ở Quy Nhơn, giờ mình chuyển sang sống ở Cần Thơ.")
    agent.reply("u1", "s1", "Mình không còn làm data analyst, giờ đổi sang làm AI engineer.")
    agent.reply("u1", "s1", "Hải Phòng chỉ là nơi đi công tác, mình không sống ở đó.")
    agent.reply("u1", "s1", "Thiết kế đồ họa chỉ là câu đùa thôi.")
    agent.reply("u1", "s2", "Mình có đang ở Quy Nhơn không?")

    agent.reply("u2", "s1", "Mình tên là Hoàng Nam. Mình sống ở Vũng Tàu.")

    ans_u1 = _norm(agent.reply("u1", "s3", "Hiện tại mình ở đâu và làm nghề gì?")["response"])
    assert "cần thơ" in ans_u1 and "ai engineer" in ans_u1
    assert "quy nhơn" not in ans_u1
    assert "hải phòng" not in ans_u1
    assert "data analyst" not in ans_u1
    assert "vũng tàu" not in ans_u1 and "hoàng nam" not in ans_u1

    ans_u2 = _norm(agent.reply("u2", "s3", "Mình tên gì và ở đâu?")["response"])
    assert "hoàng nam" in ans_u2 and "vũng tàu" in ans_u2
    assert "minh thư" not in ans_u2 and "cần thơ" not in ans_u2


def test_bonus_confidence_threshold_filters_uncertain_facts(tmp_path: Path) -> None:
    """Bonus B1: compare strict (0.7) vs permissive (0.3) confidence threshold."""
    strict_cfg = replace(make_config(tmp_path / "strict"), confidence_threshold=0.7)
    permissive_cfg = replace(make_config(tmp_path / "permissive"), confidence_threshold=0.3)

    strict_agent = AdvancedAgent(strict_cfg, force_offline=True)
    permissive_agent = AdvancedAgent(permissive_cfg, force_offline=True)

    for agent in (strict_agent, permissive_agent):
        agent.reply("user_conf", "t1", "Mình đang sống ở Huế.")
        agent.reply("user_conf", "t1", "Có lẽ mình sẽ sống ở Đà Lạt.")

    strict_ans = _norm(strict_agent.reply("user_conf", "t2", "Hiện tại mình ở đâu?")["response"])
    permissive_ans = _norm(permissive_agent.reply("user_conf", "t2", "Hiện tại mình ở đâu?")["response"])

    assert "huế" in strict_ans and "đà lạt" not in strict_ans
    assert "đà lạt" in permissive_ans


def test_bonus_memory_decay_prunes_stale_facts_deterministically(tmp_path: Path) -> None:
    """Bonus B2: verify deterministic turn-based memory decay prunes stale facts and keeps reinforced facts."""
    cfg = make_config(tmp_path)
    agent = AdvancedAgent(cfg, force_offline=True)

    agent.reply("user_decay", "t1", "Mình tên là Bảo Ngọc. Mình đang sống ở Huế. Đồ uống yêu thích là trà đào.")
    size_before = agent.memory_file_size("user_decay")
    assert size_before > 0

    # Simulate later turns where only location is reinforced.
    for _ in range(6):
        agent.reply("user_decay", "t1", "Hôm nay mình tiếp tục làm bài lab.")
    agent.reply("user_decay", "t1", "Mình vẫn ở Huế.")

    # At turn 10 with max_stale_turns=5, location (last seen turn 8) survives; name & favorite_drink (turn 1) decay.
    removed = agent.prune_decayed_facts("user_decay", max_stale_turns=5, current_turn=10)
    assert "name" in removed and "favorite_drink" in removed
    assert "location" not in removed

    size_after = agent.memory_file_size("user_decay")
    assert size_after < size_before

    ans = _norm(agent.reply("user_decay", "t2", "Mình ở đâu và đồ uống yêu thích là gì?")["response"])
    assert "huế" in ans
    assert "trà đào" not in ans
