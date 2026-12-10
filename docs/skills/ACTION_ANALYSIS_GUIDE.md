# Action Analysis Skill V3.0 Guide

Tài liệu chuẩn hóa phân tích hành động và chuyển động theo timeline trong skill `action-analysis-v3` và `video-analysis-v3` (`runner/skillcenter/v3/skills_catalog.py`).

## 1. Cấu trúc 15 trường cho mỗi hành động

Mỗi sự kiện hành động trên **Action Timeline** được mô tả bằng 15 trường rõ ràng (cấm dùng các cụm sáo rỗng như `"dramatic movement"` hoặc `"cinematic action"`):
1. `Actor` · 2. `Target` · 3. `Initial State` · 4. `Trigger` · 5. `Action` · 6. `Movement Direction` · 7. `Movement Speed` · 8. `Body Part Involved` · 9. `Contact Point` · 10. `Physical Reaction` · 11. `Secondary Reaction` · 12. `Environmental Reaction` · 13. `Final State` · 14. `Action Duration` · 15. `Continuity`.

## 2. 16 Hành động cơ bản (Action Primitives)
`Walking`, `Running`, `Jumping`, `Falling`, `Turning`, `Reaching`, `Holding`, `Pushing`, `Pulling`, `Chasing`, `Escaping`, `Defending`, `Interacting`, `Looking`, `Facial Reactions`, `Body Posture Changes`.

## 3. Phân tích chuyên biệt theo đối tượng

### Nhiều nhân vật
- Tách riêng từng nhân vật (không gộp chung "they move").
- Ghi nhận rõ hướng nhìn, điểm tiếp xúc vật lý và thứ tự nhân quả giữa các nhân vật.

### Video động vật (Wildlife)
- Phân tích hành vi từng cá thể và tương tác giữa các cá thể.
- Ghi rõ hướng di chuyển, tư thế giải phẫu tự nhiên và phản ứng với môi trường (bụi, cỏ, nước).
- **Tách bạch hành vi quan sát được với suy diễn cảm xúc** (ví dụ ghi "tai ép sát đầu, cúi thấp vai" thay vì suy đoán chủ quan).

### Video máy móc / kỹ thuật (Engineering & Mechanical)
- Mô tả từng bộ phận chuyển động (piston, trục quay, cánh quạt, cần cẩu, van thủy lực), cơ chế vận hành, hướng chuyển động và trình tự nhân quả cơ khí.
- Duy trì đúng tỷ lệ vật thể và quan hệ không gian.

## 4. Khoảng phân tích Video Timeline (`video-analysis-v3`)
- Hỗ trợ 7 chế độ khoảng thời gian: `0.5s`, `1s`, `2s`, `3s`, `5s`, `8s`, và `auto_shot_boundary`.
- Phân biệt rõ 4 cấp cấu trúc: **Shot → Scene → Sequence → Chapter**.
- Sử dụng nhiều frame liên tiếp để suy ra chuyển động; mọi chi tiết không nhìn rõ phải đánh dấu `UNKNOWN` hoặc `LOW CONFIDENCE`.
