# Thư viện prompt video cho Muse

Dữ liệu nằm trong `runner/prompt_library_data/`, đọc bằng `runner/prompt_library.py`.

**Chưa có prompt nào được HanaMedia chạy thử thực tế.** Mọi mục đều có `hanamedia_tested: false` và `muse_verified: false`.
Hai trường này chỉ được đổi khi đã có video thử thật.

## 1. Nguồn và giấy phép

| Kho | Commit | Giấy phép | Lấy gì |
|---|---|---|---|
| apimodels/muse-video-prompts | de5ab0b | CC BY 4.0 | Toàn văn 205 prompt kèm tác giả, link X và link video |
| imagineVid/Awesome-muse-video-prompts-and-skills | 5a23ead | CC BY 4.0 | Toàn văn 9 ca Muse kèm mức bằng chứng |
| sonlovinbot-team/Muse-animated-short-film | 72561de | MIT | 8 mega prompt của phim mẫu và bài học quy trình |
| ai-boost/awesome-image-video-prompts | 9bf6d21 | GPL-3.0 cho code; prompt thuộc người đăng | **Chỉ metadata** và link gốc |
| molyin-ai/awesome-ai-prompts | 8f48987 | MIT cho cấu trúc; prompt thuộc tác giả | **Chỉ metadata** và link gốc |

Hai kho cuối ghi rõ văn bản prompt thuộc người đăng gốc, nên thư viện không chép nguyên văn.
Thư viện chỉ lưu tiêu đề, model, tác giả, link, chủ đề và đặc điểm, đủ để tra cứu và mở nguồn.

Mỗi prompt đều giữ `author`, `source_url`, `video_url` (nếu có) và `license`.

## 2. Mức bằng chứng (`evidence`)

| Mức | Số prompt | Ý nghĩa |
|---|---:|---|
| `muse_official_exact_prompt` | 3 | Prompt đúng nguyên văn Meta công bố kèm clip Muse |
| `muse_official_prompt_completed` | 1 | Prompt chính thức, phần thiếu do người tuyển chọn bổ sung |
| `editorial_reconstruction_of_muse_clip` | 5 | Viết lại từ clip Muse, không phải prompt gốc |
| `creator_reported_muse_run` | 200 | Tác giả tự báo đã chạy trên Muse và có đăng video; HanaMedia chưa kiểm tra |
| `author_pipeline_example` | 8 | Ví dụ trong skill của tác giả |
| `none_other_model` | 3.076 | Viết cho Seedance, Kling, Veo, MiniMax, Wan…; không có bằng chứng chạy trên Muse |

- Prompt có bằng chứng Muse nằm ở `muse_prompts.json` (217 mục, có toàn văn).
- Prompt của model khác nằm ở `other_models_index.json` (chỉ mục, không có toàn văn).

## 3. Lọc trùng

Có 3.575 prompt đọc được. Sau khi lọc còn **3.293**, bỏ 282 mục:

- **216 trùng nguyên văn**: so sau khi chuẩn hoá văn bản.
- **60 gần trùng**: độ giống Jaccard ≥ 0,8 trên cụm 5 từ.
- **6 quá ngắn.**

Chi tiết từng mục bị bỏ và mục được giữ nằm trong `dedup_report.json`.

## 4. Phân loại chủ đề

Phân loại tự động theo tiêu đề, danh mục, thẻ và tín hiệu trong văn bản. Một prompt có thể thuộc nhiều chủ đề.

| Chủ đề | Tất cả | Có bằng chứng Muse |
|---|---:|---:|
| Cinematic | 2.112 | 50 |
| Viral Shorts | 1.001 | 139 |
| Wildlife Documentary | 150 | 6 |
| Engineering Documentary | 140 | 2 |

**Phát hiện quan trọng:** cả 5 kho đều rất ít prompt tài liệu động vật và tài liệu kỹ thuật chạy trên Muse.
Phần lớn prompt Muse là selfie, vlog, thời trang, phim ngắn và một ít phong cảnh hoặc nhân văn.
Vì vậy bộ Master Prompt cho hai chủ đề này do HanaMedia tự viết, dựa trên bài học cấu trúc chứ không chép.

## 5. Phân tích cấu trúc

### So sánh nhóm Muse và nhóm model khác

| | Muse (217) | Model khác (3.076) |
|---|---|---|
| Độ dài trung vị | 861 ký tự | 2.080 ký tự |
| Có mô tả máy quay | 85% | 87% |
| Có mô tả ánh sáng | 89% | 82% |
| Có mô tả âm thanh | 53% | 54% |
| Có mốc thời gian theo giây | 46% | 35% |
| Có câu cấm (negative) | 66% | 48% |
| Khoá nhân vật / ảnh tham chiếu | 58% | 55% |
| Một cảnh liền, không cắt | 27% | 12% |
| Có trường nhãn (Camera:, Style:…) | 62% | 55% |
| Tình tiết đánh số «1. 2.» | 3% | 5% |

Tỷ lệ là phần trăm số prompt của nhóm có đặc điểm đó (`analysis.json`). Prompt Muse **ngắn hơn hẳn** (trung vị 861 so với 2.080 ký tự), dùng **một cảnh liền** gấp đôi và hay có câu cấm.

### Bài học rút ra từ prompt Muse có bằng chứng

Danh sách đầy đủ nằm ở `master_prompts.json`, mục `lessons`.

1. **Nói đúng số con và giữ nguyên.** Ví dụ: «exactly five ducklings… never add or remove» (ca chính thức của Meta).
2. **Một khoảnh khắc có mở, bước ngoặt và kết** trong khoảng 10 giây.
3. **Một cảnh quay liền**, thường gặp ở prompt phong cảnh và tài liệu.
4. **Chất phim tài liệu thật**: ánh sáng tự nhiên, màu dịu, hạt phim, «không da/lông bóng nhựa».
5. **Tả tiếp xúc vật lý**: bụi tung, nước bắn, bị hất lùi.
6. **Âm thanh tự nhiên khớp hành động.** Muse tạo âm thanh cùng với hình.
7. **Giữ một địa hình, một ánh sáng và một ngoại hình** suốt cảnh.
8. **Mọi động từ phải làm được ngoài đời thật.** Đây là bài học từ phim mẫu "The Last Lantern".

### Điểm khác với HanaMedia

Nhiều prompt Muse cộng đồng dùng khối có nhãn (人物：, 场景：, Camera:…).
HanaMedia **không** dùng kiểu này, vì người dùng đã yêu cầu bỏ trường có nhãn.

Bộ Master Prompt vẫn theo kiểu riêng của HanaMedia:

- một câu bối cảnh tiếng Anh;
- tiếp theo là «1. … 2. …»;
- cuối cùng là một câu âm thanh viết liền, không có dấu «:».

## 6. Bộ Master Prompt cho Muse (`master_prompts.json`)

Có 15 mẫu, mỗi mẫu gồm:

- `template` với các ô `{slot}`;
- `example` đã điền sẵn;
- `when_to_use`, `seconds`, `aspect`, `structure_notes`;
- `based_on`: các prompt nguồn truyền cảm hứng;
- `status: untested_in_hanamedia`.

Danh sách mẫu theo chủ đề:

- **Wildlife Documentary:**
  - `wild_fight` (đánh nhau)
  - `wild_hunt` (săn mồi)
  - `wild_chase` (rượt đuổi)
  - `wild_calm` (cảnh yên)
  - `wild_portrait` (cận cảnh)
- **Engineering Documentary:**
  - `eng_construction` (thi công)
  - `eng_mechanism` (cơ chế, exploded view)
  - `eng_machine_work` (máy làm việc)
  - `eng_physics_explainer` (giải thích nguyên lý)
- **Cinematic:**
  - `cine_one_take` (một cảnh liền)
  - `cine_drama_beats` (kịch tính)
  - `cine_story_scene` (phim nhiều cảnh nối khung đầu và khung cuối)
- **Viral Shorts** (9:16):
  - `viral_hook_animal` (động vật hài)
  - `viral_pov` (góc nhìn thứ nhất)
  - `viral_transformation` (biến đổi)

`converted_for_muse.json` có 8 prompt HanaMedia viết lại theo kiểu Muse đơn giản.
Ý tưởng lấy từ prompt của model khác, nguồn ghi ở trường `inspired_by`.
Trạng thái của chúng là `converted_untested`.

## 7. Dùng trong code

```python
from runner import prompt_library as lib

lib.masters("wildlife_documentary", "fight")   # mẫu đánh nhau
lib.fill(mau, animals="Two wolves", ...)       # thiếu ô nào thì báo KeyError
lib.examples("viral_shorts")                   # prompt Muse có nguồn, có toàn văn
lib.examples(muse_only=False)                  # thêm chỉ mục model khác
lib.lessons()                                  # bài học cấu trúc
```

Quy tắc viết prompt cho agent (`simple_prompt.RULES`, mục 8) đã thêm tóm tắt các bài học này.
Phiên bản quy tắc trong skill tăng lên v5, nên các skill tự cập nhật.

## 8. Việc nên làm tiếp

1. Chạy thử từng master prompt trên Muse.
2. Ghi kết quả (đạt hoặc không, video, ngày thử).
3. Chỉ khi đó mới đổi `hanamedia_tested` hoặc `muse_verified` thành `true` cho mục đã thử.
