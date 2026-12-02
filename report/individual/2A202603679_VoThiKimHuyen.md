# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- **Họ và tên:** Võ Thị Kim Huyền
- **MSSV:** 2A202603679
- **Link repo và commit code đã chạy:** `https://github.com/copengoknghek/K5-L3A-Track3-Day18-VoThiKimHuyen-2A202603679-MemorySystems4Agent` (commit nền `fab9df1` — cập nhật hash commit cuối sau khi commit/push bài nộp)
- **Môi trường thực tế:** Python 3.13.2, Windows (PowerShell), virtual environment `.venv`
- **Lệnh cài đặt và chạy kiểm tra:**
  ```powershell
  python -m venv .venv
  .\.venv\Scripts\Activate.ps1
  pip install -r lab/config/requirements.txt

  python lab/tools/check_frozen.py
  python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
  python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
  python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
  python lab/tools/test_lab.py -q
  ```

## Thiết kế CP1–CP3

Hệ thống tách rõ 3 lớp bộ nhớ để so sánh đối chứng giữa `BaselineAgent` và `AdvancedAgent`:

1. **Short-term memory (trong phiên):**
   - `BaselineAgent` (`lab/src/agent_baseline.py`) chỉ giữ `SessionState` trong RAM theo `thread_id`, không dùng `user_id` để chia sẻ lịch sử giữa các thread và không tạo file `User.md`.
   - Trong cùng thread, `_generate_offline_text` trích fact từ các tin nhắn trước đó của chính thread hiện tại; khi sang thread mới, agent quên hoàn toàn.
2. **Persistent memory (`User.md` bền vững theo từng user):**
   - `UserProfileStore` (`lab/src/memory_store.py`) ánh xạ mỗi `user_id` tới một file riêng `<root_dir>/<slug>/User.md`.
   - Bảo vệ đường dẫn bằng `_safe_slug` và `path_for`: từ chối `user_id` rỗng hoặc chứa `..`, `/`, `\`, `:` bằng `ValueError`, gắn hậu tố hash ngắn nếu có ký tự đặc biệt để tránh trùng file giữa hai user khác nhau, và kiểm tra `candidate.is_relative_to(base)`.
   - Các thao tác `read_text`, `write_text` (ghi UTF-8 với `newline="\n"` để kích thước byte nhất quán giữa Windows/Linux), `edit_text` (thay đúng 1 lần xuất hiện và trả `bool`), `file_size`, `facts`, `upsert_fact` cho phép đọc/ghi/cập nhật từng bullet `- <Nhãn>: <giá trị>`.
3. **Compact memory (nén lịch sử cho thread dài):**
   - `CompactMemoryManager` (`lab/src/memory_store.py`) lưu trạng thái riêng từng thread gồm `messages`, `summary`, `compactions`.
   - Khi tổng ước lượng token của `summary` + `messages` vượt `threshold_tokens` và số tin nhắn lớn hơn `keep_messages`, `append()` tách phần cũ (`older`), tóm tắt bằng `summarize_messages()`, nối kế thừa vào `summary` trước đó, chỉ giữ lại `keep_messages` tin nhắn gần nhất và tăng `compactions` thêm 1.
   - Trong `AdvancedAgent` (`lab/src/agent_advanced.py`), mỗi thread trong `compact_memory` được tách theo `_scoped_thread_id(user_id, thread_id) = f"{user_id}::{thread_id}"` để hai user khác nhau dùng chung tên thread không bao giờ lẫn ngữ cảnh.
4. **Token estimator & trích xuất fact (correction / nhiễu):**
   - `estimate_tokens(text)` dùng chung cho cả hai agent: chuẩn hóa khoảng trắng, trả `0` cho chuỗi rỗng/chỉ có khoảng trắng, trả `max(1, (len(cleaned) + 3) // 4)` cho văn bản có nội dung.
   - `extract_profile_updates(message)` dùng `normalize_text`, `split_sentences`, `find_known_locations` từ `lab/src/vi_text.py`, lọc bỏ câu hỏi (`_is_question`, kể cả câu yêu cầu nhắc lại không có dấu `?`), tách câu theo mệnh đề (`_split_clauses`) để loại riêng mệnh đề nhiễu/phủ định (`_has_noise_or_retraction`: đi họp, công tác, câu đùa, `không còn`, `không phải`, `đừng nói`, `thông tin cũ`) mà vẫn giữ được fact đính chính mới (`chuyển sang`, `đổi sang`, `vẫn là`), và làm sạch giá trị bằng `_clean_extracted_value`.
   - `AdvancedAgent._reply_offline` thực hiện đúng luồng: trích fact → `upsert_fact` vào `User.md` → `compact_memory.append` (user) → `_estimate_prompt_context_tokens` (gồm `User.md` + `summary` + `recent messages`) → `_offline_response` → `compact_memory.append` (assistant) → cập nhật `thread_tokens` và `thread_prompt_tokens`.

## Hai bảng benchmark CP4

Kết quả chạy thật từ `python lab/src/benchmark.py` (lưu nguyên văn tại `lab/results/benchmark.txt`):

### Standard Benchmark (10 conversations, 101 lượt, 14 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 3457 | 17635 | 0.00 | 1.50 | 0 | 0 |
| Advanced | 3599 | 26410 | 0.93 | 4.79 | 407 | 0 |

### Long-Context Stress Benchmark (1 conversation, 16 lượt, 3 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2725 | 23236 | 0.00 | 1.50 | 0 | 0 |
| Advanced | 2806 | 11983 | 0.67 | 4.00 | 288 | 23 |

### Định nghĩa phép đo và giao thức benchmark

- **Chuẩn hóa recall (`recall_points`):** chuẩn hóa Unicode NFC và `casefold()` cho cả câu trả lời lẫn từng chuỗi trong `expected_contains`. Đủ mọi chuỗi kỳ vọng = `1.0`, khớp một phần = `0.5`, không khớp hoặc `expected` rỗng = `0.0`. Agent không bao giờ được nhận `expected_contains`.
- **Công thức `heuristic_quality(answer, expected)` (thang 0–5):**
  - Chuỗi rỗng/khoảng trắng: `0.0`.
  - Độ phủ thông tin kỳ vọng: `+3.0 * recall_points(answer, expected)` (0–3.0 điểm).
  - Độ dài tối thiểu có nghĩa: `+1.0` nếu `len(cleaned) >= 10`, `+0.5` nếu `3 <= len(cleaned) < 10`.
  - Tính rõ ràng, gọn và không né tránh (không chứa `"chưa có thông tin"`, `"không biết"`, `"chưa nhớ"`, `"không có thông tin"` và `len(cleaned) <= 400`): `+1.0`; nếu chỉ gọn (`<= 400`) nhưng né tránh: `+0.5`.
  - Chặn trong `[0.0, 5.0]` và làm tròn 2 chữ số thập phân.
  - **Giới hạn:** đây chỉ là heuristic ngoại tuyến dựa trên so khớp chuỗi và độ dài, không phải đánh giá ngữ nghĩa của mô hình LLM thật.
- **Phạm vi cộng chỉ số & state sạch:**
  - `run_agent_benchmark` nạp lần lượt các lượt huấn luyện của từng conversation trên training thread riêng, sau đó hỏi ngay từng câu recall trên **một thread mới riêng biệt** (`{conv_id}-recall-{q_idx}`).
  - `Agent tokens only`, `Prompt tokens processed` và `Compactions` cộng trên toàn bộ training threads và recall threads. `Memory growth (bytes)` là tổng kích thước `User.md` của mọi user trong suite sau trừ trước.
  - Mỗi suite chạy trong một `tempfile.TemporaryDirectory` mới kết hợp `dataclasses.replace(config, state_dir=...)`, tự dọn sau khi xong. Chạy `python lab/src/benchmark.py` hai lần liên tiếp cho kết quả hoàn toàn trùng khớp từng con số.

## Phân tích và test CP5

### Phân tích hành vi và đánh đổi (trade-off)

- **Recall qua phiên và qua instance mới:** Baseline đạt `0.00` ở cả hai suite vì mỗi câu recall chạy trên thread mới không còn lịch sử. Advanced đọc lại từ `User.md` nên giữ được fact ngay cả khi khởi tạo lại instance, đạt `0.93` ở Standard và `0.67` ở Stress.
- **Tại sao Advanced tốn `Prompt tokens processed` hơn ở hội thoại ngắn (Standard):** Ở Standard, mỗi conversation chỉ dài ~10 lượt ngắn nên chưa chạm ngưỡng `compact_threshold_tokens = 600` (`Compactions = 0`). Advanced vẫn mang đầy đủ lịch sử ngắn đó **cộng thêm** nội dung `User.md` ở mỗi lượt, khiến `Prompt tokens processed` tăng từ `17635` lên `26410` (+49.8%). Đây là chi phí cố định của persistent profile khi hội thoại ngắn.
- **Hiệu quả của compact ở thread dài (Stress):** Ở Stress (16 lượt rất dài), Baseline phải nạp lại toàn bộ lịch sử phình to theo bậc hai (`23236` prompt tokens). Advanced kích hoạt `23` lần compact, chỉ giữ `keep_messages = 4` tin nhắn gần nhất cộng `summary` đã rút gọn và `User.md`, kéo `Prompt tokens processed` xuống còn `11983` (**giảm 48.4%** so với Baseline).
- **Memory growth, fact sai và giới hạn:**
  - `User.md` tăng nhẹ (`407` bytes ở Standard, `288` bytes ở Stress) vì chỉ lưu các field có cấu trúc và ghi đè tại chỗ khi đính chính (`upsert_fact`) thay vì append vô hạn.
  - Rủi ro còn tồn tại: heuristic regex có thể bỏ sót các cách diễn đạt tự nhiên mới (ví dụ ở Stress, một câu style dài có thể bị ghi đè bởi mô tả style ngắn hơn ở lượt sau, làm recall ở Stress đạt `0.67` thay vì `1.00`), summary cắt ngắn theo độ dài ký tự có thể làm rơi chi tiết phụ nếu thread cực dài, và phép chấm `expected_contains` dạng so khớp chuỗi không phát hiện được câu trả lời dài dòng hoặc lặp cả thông tin cũ lẫn mới nếu không có test phủ định đi kèm.

### Kiểm thử cá nhân và lỗi đã phát hiện

- **4 test cốt lõi + 1 test ngoài dataset** trong `lab/tests/student/test_agents.py`:
  1. `test_user_markdown_read_write_edit`: kiểm tra đọc rỗng, ghi, đọc lại, `edit_text` thay đúng 1 lần, `file_size`, cách ly user và chặn path traversal `../../escape`.
  2. `test_compact_trigger`: kiểm tra kích hoạt compact nhiều lần, bảo toàn fact sớm (`Minh Thư`) trong `summary`, giữ đúng `keep_messages = 2` tin nhắn gần nhất và tách biệt thread.
  3. `test_cross_session_recall`: kiểm tra đối chứng Baseline (nhớ cùng thread, quên thread mới, `memory_file_size == 0`) với Advanced sau khi tạo lại instance mới.
  4. `test_compact_reduces_prompt_load_on_long_thread`: chạy 20 lượt dài trên cả hai agent và xác nhận `advanced.prompt_token_usage < baseline.prompt_token_usage` cùng `compaction_count > 0`.
  5. `test_correction_noise_and_user_isolation_outside_dataset`: kiểm tra dữ liệu hoàn toàn ngoài dataset (Minh Thư: Quy Nhơn → Cần Thơ, data analyst → AI engineer; lọc nhiễu công tác Hải Phòng, câu đùa, câu hỏi; tách biệt với user Hoàng Nam ở Vũng Tàu).
- **Bằng chứng log:** `lab/results/pytest-core.txt` (`27 passed`), `lab/results/pytest-student.txt` (`5 passed`), `lab/results/benchmark.txt`, và `python lab/tools/check_frozen.py` (`FROZEN OK: 39/39 protected files match.`).
- **Lỗi thực tế đã phát hiện và khắc phục:**
  1. *Lỗi câu hỏi recall không có dấu `?` ghi đè `User.md`:* khi chạy benchmark lần đầu, câu `"Nhắc lại style trả lời mình thích và đồ uống yêu thích của mình."` kết thúc bằng dấu `.` nên không bị `_is_question` lọc bỏ, khiến `extract_profile_updates` ghi đè `response_style` thành `"và đồ uống yêu thích của mình"`. Sau khi mở rộng `_is_question` và bộ lọc giá trị trong `_clean_extracted_value`, Standard recall tăng từ `0.79` lên `0.93`.
  2. *Lỗi lệch byte CRLF trên Windows:* test cá nhân `test_user_markdown_read_write_edit` phát hiện `file_size` trả về `70` thay vì `68` byte do `Path.write_text` trên Windows chuyển `\n` thành `\r\n`. Đã sửa bằng `newline="\n"` trong `UserProfileStore.write_text`, test pass `5/5`.

## Bonus và tự đánh giá

- **Bonus (B1–B3):** Không thực hiện (0/10).
- **Tự đánh giá phần bắt buộc (C1–C10):**
  - C1 (5/5), C2 (10/10), C3 (15/15): hoàn thiện `memory_store.py`, pass 11/11 test `cp1`.
  - C4 (10/10): hoàn thiện `agent_baseline.py`, pass 2/2 test `cp2`.
  - C5 (15/15), C6 (10/10): hoàn thiện `agent_advanced.py`, pass 6/6 test `cp3`.
  - C7 (10/10), C8 (10/10): hoàn thiện `benchmark.py`, pass 8/8 test `cp4` và lặp lại ổn định 2 lần chạy.
  - C9 (5/5): 4 test cốt lõi + 1 test ngoài dataset trong `lab/tests/student/test_agents.py`, pass 5/5.
  - C10 (10/10): đầy đủ báo cáo đúng tên file và đủ 3 log thật trong `lab/results/`.
  - **Tổng tự đánh giá:** 100/100 điểm bắt buộc, 0/10 điểm bonus.
- **Phần còn hạn chế:** recall ở Stress đạt `0.67` (còn 1/3 câu chưa trích đủ cụm `"3 bullet"` khi có nhiều câu cập nhật style xen kẽ); chưa triển khai live mode/LLM judge.

## AI, tài liệu tham khảo và khó khăn

- **Công cụ AI sử dụng:** Antigravity (hỗ trợ rà soát lỗi CP1, triển khai CP2–CP5, viết ca kiểm thử biên và kiểm tra định dạng báo cáo).
- **Nguồn tham khảo:** tài liệu hướng dẫn trong thư mục `docs/` của đề bài (`CHECKPOINTS.md`, `contracts.md`, `RUBRIC.md`, `SUBMISSION.md`) và các helper có sẵn trong `lab/src/vi_text.py`, `lab/src/config.py`.
- **Cách tự kiểm chứng:** trực tiếp chạy `check_frozen.py`, `test_lab.py` cho cả autograder và student tests, chạy lặp lại `benchmark.py` hai lần và đọc đối chiếu từng câu trả lời bị thiếu điểm recall.
- **Khó khăn và quyết định thiết kế:** Khó khăn lớn nhất là xử lý tiếng Việt có câu vừa phủ định thông tin cũ vừa khẳng định thông tin mới trong cùng một câu (như `"không còn ở Đà Nẵng, giờ chuyển sang sống ở Huế"`). Quyết định tách câu theo mệnh đề (`_split_clauses`) có điều kiện trước khi lọc nhiễu giúp giữ được fact đính chính mà không làm vỡ các danh sách liệt kê chứa dấu phẩy và từ `"và"`.
