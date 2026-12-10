# Prompt Engineering Engine V4.0

## 1. Mục tiêu & Nguyên tắc thiết kế

Prompt Engineering Engine V4.0 (`runner/skillcenter/v3/prompt_engine.py`, skill `prompt-engineering-v4`) hướng tới việc tạo prompt video tự nhiên, cụ thể, đúng vật lý, đúng ngôn ngữ điện ảnh và tương thích từng model AI — thay thế hoàn toàn kiểu ghép từ khóa rỗng (`cinematic`, `4K`, `ultra realistic`, `masterpiece`).

### Quy tắc bảo vệ Prompt người dùng
- **Prompt đã khóa (`locked=True`)** hoặc **Prompt nhập từ ChatGPT (`source="chatgpt"`)** được giữ nguyên 100% (`preserved_verbatim=True`, `revisions_applied=0`), không bao giờ bị tự động viết lại.
- Số lần tự động chỉnh sửa tối đa bị giới hạn ở **2 vòng** (`MAX_AUTO_REVISIONS = 2`) nhằm kiểm soát chi phí và ngăn suy giảm chất lượng.
- Không yêu cầu model tiết lộ chain-of-thought riêng tư; chỉ xuất kế hoạch, rubric và thay đổi có thể kiểm chứng.

## 2. 26 Thành phần Prompt (Chọn lọc có chủ đích)

Engine hỗ trợ chọn lọc linh hoạt từ 26 thành phần (`PROMPT_DIMENSIONS`) tùy theo cảnh quay (không nhồi cả 26 thành phần vào mọi prompt để tránh loãng trọng tâm):
1. Scene Objective · 2. Scene Context · 3. Subject Description · 4. Character Identity · 5. Physical Appearance · 6. Initial Position · 7. Action Sequence · 8. Subject Movement · 9. Object Interaction · 10. Physical Reaction · 11. Environment · 12. Environment Dynamics · 13. Camera Angle · 14. Shot Size · 15. Camera Movement · 16. Composition · 17. Lens Characteristics · 18. Lighting · 19. Color Tone · 20. Atmosphere · 21. Temporal Progression · 22. Spatial Continuity · 23. Audio Instructions · 24. Visual Constraints · 25. Negative Constraints · 26. Output Requirements.

## 3. Pipeline 10 giai đoạn (`PromptEngineeringEngine.PIPELINE_STAGES`)

```text
Scene Understanding → Action Planning → Camera Planning → Environment Planning
→ Prompt Composition → Model Adaptation → Continuity Validation
→ Quality Evaluation → Prompt Revision (≤2) → Final Output
```

## 4. Thang điểm Rubric 100 điểm (`PromptEvaluator`)

| Tiêu chí | Điểm tối đa |
|---|---|
| Scene Accuracy | 15 |
| Action Clarity | 15 |
| Cinematography | 15 |
| Character Consistency | 10 |
| Environment Consistency | 10 |
| Temporal Continuity | 10 |
| Model Compatibility | 10 |
| Visual Realism | 5 |
| Instruction Clarity | 5 |
| Constraint Compliance | 5 |
| **Tổng** | **100** |

Phân loại: **90–100** Excellent · **80–89** Good · **70–79** Needs Improvement · **<70** Requires Revision.
> **Lưu ý trung thực:** Điểm số là kết quả đánh giá theo rubric văn bản, **không phải** xác suất tạo video thành công của model đám mây.

## 5. Chuyên biệt theo 7 Model & 3 Mode

- **Models:** Google Veo (`model-veo`), Google Flow (`model-flow`), Muse (`model-muse`), Seedance (`model-seedance`), Kling (`model-kling`), HailuoAI (`model-hailuo`), Image Generation (`model-image-gen`).
- **Modes:** Text-to-Video (`mode-text-to-video`), Image-to-Video (`mode-image-to-video` — giữ nguyên chủ thể từ ảnh nguồn, tập trung mô tả chuyển động mới), Reference-to-Video (`mode-reference-to-video` — chỉ kích hoạt khi model hỗ trợ ảnh tham chiếu).
- **Continuity Bible (`GlobalProductionBible`)**: 11 phần (Character, Environment, Object, Vehicle, Visual Style, Camera Style, Lighting, Color Palette, Narrative State, Spatial State, Temporal State) tích hợp trực tiếp với dữ liệu `Store.characters`.
