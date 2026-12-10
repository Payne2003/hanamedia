# Skill Quality Benchmark Report (200-Prompt Internal Benchmark)

> **Tuyên bố minh bạch:** Mọi con số dưới đây là kết quả đo chạy thật trực tiếp bằng [`runner/skillcenter/v3/benchmark.py`](../../runner/skillcenter/v3/benchmark.py) (`run_skill_benchmark(20)`). Điểm số được chấm theo bộ tiêu chí 100 điểm nội bộ (`PromptEvaluator`), **không phải** xác suất tạo video thành công của model đám mây. Đối chứng mù (blind comparison) với prompt mẫu ChatGPT do người dùng cung cấp và đánh giá kết quả render video trên model đám mây (Veo/Muse/Seedance/Kling/Hailuo) hiện ở trạng thái **`UNVERIFIED`** (cần tài khoản/quota model thực tế và human review của người dùng).

## 1. Tổng hợp kết quả (200 prompt — 10 nhóm × 20 prompt)

| Chỉ số | HanaMedia Legacy Prompt | HanaMedia Skill V3.0 / Prompt V4.0 | Chênh lệch |
|---|---|---|---|
| **Điểm trung bình (thang 100)** | `64.07` | **`95.73`** | **`+31.66`** |
| **Tổng số lỗi phát hiện (issues)** | `406` | **`5`** | **`-98.8%` (-401 lỗi)** |
| **Số prompt cải thiện** | — | **`200 / 200` (100%)** | — |
| **Số prompt suy giảm (regression)** | — | **`0 / 200` (0%)** | — |
| **Token ước lượng trung bình (V4.0)** | — | `80.5 tokens` | Ngắn gọn, không nhồi từ khóa |
| **Thời gian chạy toàn bộ 200 prompt** | — | `322.0 ms` | ~1.6 ms / prompt |

## 2. Kết quả chi tiết theo 10 danh mục (20 prompt / danh mục)

| Danh mục | Số prompt | Legacy Avg | V4.0 Avg | Delta | Legacy Issues | V4.0 Issues |
|---|---:|---:|---:|---:|---:|---:|
| `wildlife` | 20 | 64.25 | **95.80** | +31.55 | 45 | 0 |
| `engineering_documentary` | 20 | 65.60 | **93.40** | +27.80 | 29 | 3 |
| `cinematic_storytelling` | 20 | 61.45 | **96.25** | +34.80 | 50 | 0 |
| `human_character` | 20 | 60.25 | **95.35** | +35.10 | 47 | 0 |
| `mechanical_movement` | 20 | 63.30 | **93.80** | +30.50 | 31 | 1 |
| `multi_shot` | 20 | 65.75 | **96.10** | +30.35 | 28 | 0 |
| `image_to_video` | 20 | 61.50 | **98.05** | +36.55 | 56 | 0 |
| `continuity` | 20 | 63.45 | **96.40** | +32.95 | 45 | 0 |
| `camera_movement` | 20 | 68.85 | **96.70** | +27.85 | 32 | 0 |
| `complex_action` | 20 | 66.30 | **95.45** | +29.15 | 43 | 1 |
| **Tổng / Trung bình** | **200** | **64.07** | **95.73** | **+31.66** | **406** | **5** |

## 3. Kiểm chứng bảo vệ Prompt người dùng & Chống suy giảm
- Prompt có `locked=True` hoặc `source="chatgpt"`: giữ nguyên 100% nội dung gốc (`revisions=0`, đã kiểm thử tự động trong `tests/test_skill_engine_v3.py`).
- Giới hạn chỉnh sửa tự động: tối đa **2 vòng** (`revisions <= 2`).
- Bộ kiểm thử nội tại 17 Skill V3 (`SkillRegistryV3.run_tests()`): **17 / 17 PASS** (điểm trung bình **100.0/100**).
