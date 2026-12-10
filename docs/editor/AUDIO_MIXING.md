# Automatic Audio Mixing Engine (`runner/editor/audio_mix.py`)

## 1. Xử lý từng Track âm thanh (48kHz Stereo)
- **A1 — Voiceover**: giữ nguyên nội dung và tốc độ giọng đọc, không cắt mất từ; hỗ trợ tùy chọn lọc nhiễu `afftdn=nf=-25` chỉ khi người dùng bật `voice_denoise=True`.
- **A2 — Background Music**: tự động `afade` vào/ra (`music_fade_in`, `music_fade_out`) và **Sidechain Ducking** tự động giảm âm lượng nhạc nền khi có lời thoại qua bộ lọc FFmpeg `sidechaincompress` (`attack=25ms`, `release=350ms`, tỉ lệ và ngưỡng tùy chỉnh).
- **A3 — Original Video Audio**: hỗ trợ các chế độ `mute` (mặc định), `ambient` (-18 dB), `reduce` (-12 dB), `keep` (0 dB).
- **A4 — Sound Effects**: hòa trộn thêm nếu người dùng cung cấp thư mục SFX.
- Hỗ trợ Mute / Solo / Volume dB riêng cho từng track.

## 2. Chuẩn hóa Loudness hai lượt (Two-Pass FFmpeg `loudnorm`)
- Áp dụng **duy nhất lên bản mix tổng cuối cùng** (không áp `-14 LUFS` riêng lẻ lên từng track gây sai cân bằng nhạc–thoại).
- Preset mặc định cho YouTube (`YOUTUBE_LOUDNORM_PRESET`):
  - **Integrated Loudness**: `-14.0 LUFS`
  - **True Peak**: `-1.0 dBTP`
  - **Loudness Range (LRA)**: `11.0 LU` (tùy chỉnh được)
- Lượt 1 đo thông số thực tế (`input_i`, `input_tp`, `input_lra`, `input_thresh`, `target_offset`) bằng `print_format=json`; Lượt 2 áp dụng chuẩn hóa tuyến tính (`linear=true`) cho độ chính xác cao.
