# Watermark nhìn thấy: phủ bao nhiêu, xóa tốn bao nhiêu (mục 8)

Câu hỏi: README nói grid "phủ gần như cả ảnh" nên kẻ tấn công phải "vẽ lại gần như cả ảnh". Có đúng không?
Kết luận ngắn: **không đúng**. Số liệu bên dưới; script chạy lại được: `python3 bench/experiments/blind_inpaint_attack.py`
(`--hosts`, `--configs`, `--save-dir` để xuất PNG). Bảng đầy đủ từng ảnh: `bench/results/blind-inpaint-attack/configs-A.txt`, `configs-B.txt`.

## 1. Độ phủ (ảnh demo 960×640, mặc định, seed 7)

| | tỉ lệ pixel |
|---|---|
| alpha > 0 | 6,9% |
| alpha ≥ 40 | 5,3% |
| alpha ≥ 80 | 2,6% |
| ô 64×64 có chạm mark | 54% |

Ô vuông lớn nhất không có pixel mark (alpha ≥ 40, 5 seed): 267–395 px (960×640), 239–361 px (1920×1080), 301–439 px (4000×3000).
Nghĩa là crop lớn hơn mức đó chắc chắn còn giữ một phần mark; crop nhỏ hơn có thể không còn gì (mark ẩn lo trường hợp này).

Hình học: lưới CLI là lưới **ngang, so le** (hàng lẻ lệch nửa ô); chỉ **chữ** trong mỗi ô xoay `--angle` (30° ± 8°). Không phải lưới chéo.
Bản web thì xoay cả canvas nên lưới của nó xoay thật. Đã sửa README/docstring/CLI help (không còn "diagonal grid").

## 2. Attack

Ba kiểu kẻ tấn công, đều chấm so với mask thật của mark (alpha ≥ 40):

- **fixed**: 10 dòng OpenCV, không biết gì về scheme: white top-hat (kernel ellipse 15, ngưỡng 12) → dilate 3×3 hai lần → `cv2.inpaint(..., TELEA)`;
  với `multiply`/`overlay` thêm black-hat.
- **best**: thử 12 cấu hình top-hat (k 9/15/21 × ngưỡng 6/10/16/24), giữ cấu hình xóa được mark mà phá ảnh ít nhất.
- **oracle**: đưa mask chính xác (dilate 2 px) vào cùng Telea. Không có lỗi phát hiện, chỉ còn giới hạn của inpaint cổ điển.

Chỉ số (luma): `residual` = phần tương phản mark còn lại (1 = nguyên, 0 = hết); `damage` = PSNR so với ảnh gốc ở nơi cách mark > 6 px
(ảnh đóng dấu giống hệt gốc ở đó, nên mọi dB mất đi là do attack); `repair` = PSNR vùng mark + vòng quanh. "clean" = residual ≤ 0,25 **và** damage ≥ 30 dB.

12 ảnh: demo tổng hợp + 11 ảnh `skimage.data` (astronaut, chelsea, coffee, rocket, camera, moon, brick, grass, gravel, hubble_deep_field, retina), thu về rộng 960 px.

| cấu hình | fixed: residual trung vị / clean / % ảnh bị vẽ lại | best: clean / % vẽ lại | oracle: mark biến mất |
|---|---|---|---|
| mặc định (CLI, jitter) | 0,02 / 3 trên 12 / 54% | 3 trên 12 / 36% | 12/12 |
| không jitter (web cũ) | 0,02 / 3 trên 12 / 54% | 3 trên 12 / 37% | 12/12 |
| multiply | 0,03 / 1 trên 12 / 60% | 3 trên 12 / 50% | 12/12 |
| overlay | 0,36 / 0 trên 12 / 57% | 0 trên 12 / 54% | 11/12 |
| adaptive | 0,04 / 3 trên 12 / 56% | 3 trên 12 / 37% | 12/12 |
| opacity 160 | 0,01 / 3 trên 12 / 54% | 3 trên 12 / 36% | 12/12 |
| spacing 150 (14% pixel) | 0,01 / 3 trên 12 / 63% | 3 trên 12 / 46% | 12/12 |
| font 72 + spacing 330 (11–12% pixel) | 0,05 / 3 trên 12 / 58% | 3 trên 12 / 48% | 12/12 |

Đọc kết quả:

1. **Ảnh demo (mượt): attack mù xóa sạch** (residual 0,02; vẽ lại 18% ảnh; phần còn lại 35,6 dB). Đúng như bạn nói, và ảnh demo là trường hợp có lợi cho kẻ tấn công.
   Moon và retina cũng "clean"; chỉ 3/12 ảnh.
2. **9 ảnh còn lại: attack mù cũng bắt luôn chi tiết thật.** Nó vẽ lại 38–100% khung hình, phần lẽ ra phải giữ còn 10–21 dB (14–25 dB nếu kẻ tấn công chỉnh từng ảnh).
   Ảnh bị hỏng thấy rõ (xem `panel_astronaut.png`: trái = ảnh đóng dấu, giữa = fixed, phải = oracle), **nhưng mark thì đã mất**. Ai chấp nhận ảnh nhòe vẫn xóa được.
3. **Có mask chính xác: mark mất trên 12/12 ảnh** (11/12 với overlay), vùng sửa lệch ~23 dB trung vị, trông như vài vệt nhòe nhỏ trên ảnh có texture.
   Lấy được mask tốt mới là việc thật sự của kẻ tấn công; chưa đo kẻ tấn công thực tế tới gần mask chính xác đến đâu ngoài cột *best*.
4. **Jitter, lưới dày hơn, opacity cao hơn, adaptive: gần như không đổi kết quả.** Jitter chống ước lượng FFT/trung bình nhiều ảnh, không chống inpaint từng ảnh.

## 3. Việc đã sửa

- README: bỏ "gần như cả ảnh"; ghi 6,9%/5,3%, mô tả đúng hình học, nói rõ đây là attribution/răn đe, không phải bảo vệ. Đổi H1 "Diagonal Grid Watermark" → "Tiled Grid Watermark".
- Docstring/help CLI (`watermark.py`, `video.py`, `wmcore/visible.py`): bỏ "diagonal" và câu "phải vẽ lại cả khung hình".
- `docs/visible-mark.md`: mục mới "What the grid covers, and what it costs to remove". `docs/threat-model.md`, `docs/known-limitations.md`, `docs/web-tool.md`, `docs/architecture.md` cập nhật.
- **Web mặc định giờ có jitter**: mỗi ô lệch vị trí ±0,35·spacing, xoay ±8°, alpha ±40/255 (đúng mặc định CLI), seed ngẫu nhiên theo từng ảnh nên preview và file tải về giống nhau.
  Bỏ tích "Jitter each tile" thì ra đúng lưới cũ, từng pixel (đã so trong Chromium). Test mới: `tests/test_web_render.py` (3 test, cần Playwright + Chromium, tự skip nếu không có),
  và một test jsdom trong `tests/js/page-smoke.test.mjs`.

## 4. Giới hạn của phép đo (đừng đọc quá mức)

- Chỉ **12 ảnh**: 1 demo tổng hợp + 11 ảnh `skimage.data`; vài ảnh là texture thuần (brick, grass, gravel), có thể khó cho kẻ tấn công hơn ảnh đời thường. Chưa thử ảnh của bạn.
- **PSNR là đại diện cho "bị hỏng"**, không phải thị giác. Ngưỡng 30 dB là quy ước. Hãy xem PNG (`--save-dir`) thay vì tin con số.
- **Inpaint bằng ML (LaMa, diffusion) chưa thử**: không có model offline. Nên kỳ vọng nó làm tốt hơn Telea, tức là số "oracle" và "best" có thể còn lạc quan cho phía bảo vệ.
- Chưa thử ảnh đã nén JPEG sau khi đóng dấu, chưa thử video.
- `overlay`: attack tôi viết không xóa sạch trên ảnh nào (0/12), nhưng tôi không tinh chỉnh nó cho overlay, nên đó không phải thước đo độ mạnh của overlay.
- Một chi tiết kỹ thuật: khi mask phủ 100% ảnh, `cv2.inpaint` không làm gì. Đó là dòng grass ở multiply/overlay (residual 1,00, damage 99 dB) — đừng đọc dòng đó như "attack thất bại"; nó ra "không clean" ở cả hai cách tính.
- Với web mặc định (spacing 220, chữ rộng ~230 px) các ô liền nhau tạo thành đường liên tục. Jitter làm đường đó gợn, nhưng không đổi kết luận ở trên.
