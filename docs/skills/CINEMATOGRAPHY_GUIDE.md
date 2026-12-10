# Cinematography Skill V3.0 Guide

Tài liệu chuẩn hóa ngôn ngữ điện ảnh được tích hợp trong skill `cinematography-v3` (`runner/skillcenter/v3/skills_catalog.py`).

## Nguyên tắc cốt lõi
1. **Mọi lựa chọn góc máy, cỡ cảnh và chuyển động camera đều phải phục vụ mục đích kể chuyện cụ thể** — không thêm chuyển động camera chỉ để prompt nghe phức tạp hơn.
2. **Phân biệt rõ chuyển động vật lý của camera với zoom quang học**: `Dolly In` làm thay đổi phối cảnh (parallax) giữa tiền cảnh và hậu cảnh, còn `Zoom In` chỉ phóng đại khung hình mà không thay đổi vị trí máy quay.
3. **Phân biệt rõ chuyển động camera với chuyển động chủ thể**: một cú máy `Static` vẫn có thể rất giàu nhịp điệu khi chủ thể chuyển động ngang khung hình.
4. **Không bịa thông số ống kính** (ví dụ "85mm f/1.4") khi phân tích video nguồn nếu không có dữ liệu EXIF hoặc bằng chứng quang học rõ ràng — chỉ mô tả đặc tính quan sát được (`shallow depth of field`, `wide perspective`, `compressed background`).

## Danh mục chuẩn hóa trong Skill Engine V3.0

- **Camera Angles (13):** Eye-level, High Angle, Low Angle, Bird's-eye View, Worm's-eye View, Over-the-shoulder, Point-of-view, Dutch Angle, Front View, Rear View, Side Profile, Three-quarter View, Top-down View.
- **Shot Sizes (12):** Extreme Wide Shot, Establishing Shot, Wide Shot, Full Shot, Medium Wide Shot, Medium Shot, Medium Close-up, Close-up, Extreme Close-up, Macro Shot, Insert Shot, Detail Shot.
- **Camera Movements (20):** Static, Pan, Tilt, Dolly In, Dolly Out, Tracking Shot, Trucking Shot, Pedestal, Crane Shot, Jib Shot, Orbit Shot, Drone Flyover, Push In, Pull Back, Handheld, Steadicam, Gimbal Tracking, Rack Focus, Zoom In, Zoom Out.
- **Composition (12):** Rule of Thirds, Leading Lines, Symmetry, Negative Space, Foreground, Midground, Background, Framing, Depth of Field, Scale Comparison, Perspective, Visual Hierarchy.
- **Lighting (12):** Natural Daylight, Soft Lighting, Hard Lighting, Backlighting, Side Lighting, Rim Lighting, Volumetric Lighting, Golden Hour, Blue Hour, Practical Lighting, Low-key Lighting, High-key Lighting.
