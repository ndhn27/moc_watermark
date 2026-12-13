# LATTICE-NOTES - mã ID rải theo lưới 2D thay cho raster (mục 7 của review: "Nợ thiết kế")

Script: `bench/experiments/id_lattice_layout.py` (`--exp crops|jpeg|circuit|slopes|tiles`). Mọi số dưới đây đo trên
ảnh tổng hợp ("photo-like", "circuit board", "tile lặp") và 4 ảnh thật của scikit-image (astronaut, chelsea, coffee, rocket).
Không có ảnh chụp thật nào khác, không có video. Đọc phần 6 (hạn chế) trước khi trích dẫn bất kỳ con số nào.

## 1. Review nói gì, và code gốc có đúng vậy không

Mã ID là 112 bit (32 bit độ dài + 10 ký tự x 8 bit), mỗi block 8x8 mang 1 bit. Bản gốc xếp bit theo thứ tự raster:
block (r, c) mang bit `(r * bw0 + c) mod 112`, `bw0` là bề rộng ảnh *lúc đóng dấu* tính theo block. Đó chính là một lưới 2D
với "độ dốc" `bw0 mod 112` - một tham số ẩn mà chỉ ảnh gốc biết. Cắt trái/phải đổi bề rộng, tức đổi độ dốc.

Chạy lại trên code gốc (`repro_claims.py`, ảnh 1280x960, key cố định):

| crop (theo block)        | decoder thường | có resync |
|--------------------------|----------------|-----------|
| trên 8 / dưới 8 / trên 64 + dưới 8 | đọc được | đọc được |
| trái 8, phải 8, trái 64, trái 8 + trên 8 | **không đọc** | đọc được |

Giới hạn gcd cũng đúng: ảnh rộng 448 px (56 block, gcd(56, 112) = 56) đọc được khi cắt trái 8 px nhưng **mất mã khi cắt trái 64
và 200 px**. Ở 896, 1344 và 1792 px, với 1 ID và các mức cắt trái 8 / 64 / 200 px, resync đọc được cả; con số "phải giữ >= 448 / 896 px"
trong docs/video.md vì thế là ngưỡng thận trọng hoặc phụ thuộc ID/ảnh - mình không tách ra được từ 1 ID mỗi ô. Vậy: ý "cắt trái/phải
làm hỏng decoder thường" và "chỉ trên/dưới sống sót" đúng hoàn toàn; ý gcd đúng ở 448 px, chưa tái hiện được ở 896 trở lên;
câu "README ghi sống sót crop block-aligned chỉ đúng nhờ resync" đúng.

## 2. Thiết kế mới

Block (r, c) mang bit `(41 * r + c) mod 112`, với mọi kích thước ảnh. Cắt ở block (R0, C0) chỉ *xoay* 112 bit đi
`phi = (41 * R0 + C0) mod 112`; bộ đọc thử 112 phép xoay trên bảng gấp (fold) 112 x 112 - không cần biết bề rộng gốc.

- 41 nguyên tố cùng nhau với 112 nên mỗi hàng, mỗi cột đều chứa đủ 112 bit; mọi hình chữ nhật >= 204 block chứa đủ 112 bit
  (kiểm bằng vét cạn tới 112 x 112 block trong `tests/test_id_lattice.py`). Hết giới hạn gcd.
- Decoder thường cần biết độ dài hàng của lưới block: mảng `BlockArray` (lớp con của ndarray) mang thuộc tính `blocks_wide`.
- Ảnh quá nhỏ để lưới phủ đủ 112 bit thì lúc đóng dấu quay lại bố cục raster. Văn bản tự do, payload không chuẩn và lớp LSB giữ raster.
- Tương thích ngược: bộ đọc thử lưới trước, rồi vòng raster cũ; `resync.py` thử lưới trước rồi tìm (stride, phase) như cũ. Mã đóng dấu
  theo lưới cũng chính là một mã raster có độ dốc cố định 41, nên `resync.py` **bản gốc** đọc được nó: 12 ảnh đóng dấu bằng bản mới (4 bề rộng x 3 ID),
  đọc bằng code gốc: resync 12/12, kể cả sau khi cắt trái 8 px và cắt trái 64 + phải 40 px; còn decoder thường của code gốc 0/12. Nghĩa là bản
  extract cũ vẫn đọc được ảnh mới nhờ resync (mặc định bật), nhưng không đọc được với `--no-resync`.
- Crop lệch lưới 8 px và đổi tỉ lệ vẫn cần resync / `--rescale`: lý do nằm ở DCT theo block, không phải ở mã 1D.

## 3. Đo A/B: crop theo block (`--exp crops`)

6 bề rộng (448, 896, 1344, 1792, 1280, 1080 px; cao 640 px), 10 kiểu crop theo block (L1, L8, L33, R1, R8, R40, T9+B3, L5+R7+T2,
dải 2 cột, khung 17x12 block), 1 ID, không nén. Raster = bản gốc đọc bằng **resync đầy đủ**; lưới = bản mới đọc bằng **decoder thường**.

```
w=  448 gcd=56   L1:F/o L8:F/o L33:F/o R1:F/o R8:F/o R40:F/o T9+B3:o/o L5+R7+T2:F/o 2-col:F/o 17x12:F/o
w=  896 gcd=112  L1:o/o L8:o/o L33:o/o R1:o/o R8:F/o R40:F/o T9+B3:o/o L5+R7+T2:F/o 2-col:F/o 17x12:F/o
w= 1344 gcd=56   ... (raster mất 2-col, 17x12)
w= 1792 gcd=112  ... (raster mất 2-col, 17x12)
w= 1280 gcd=16   ... (raster mất 2-col)
w= 1080 gcd=1    ... (raster mất 17x12)
tổng: raster 40/60   lưới 60/60
```

(Ô "F/o": raster fail, lưới đọc được.) Phần lớn ca raster hỏng là bề rộng có gcd lớn; ca crop rất nhỏ (2 cột, 17x12 block) raster
hỏng ở cả những bề rộng khác. Chạy lại `--exp crops` để xem đủ từng ô.

Chi phí giải mã một ảnh đã crop: xem mục 4b.

## 4. JPEG, chi phí (`--exp jpeg`)

Không crop, 8 ID ngẫu nhiên mỗi ảnh và mỗi chất lượng (q60 / q50 / q40), decoder thường, raster so với lưới:

- 7 trong 8 ảnh: 8/8 ở cả hai bố cục, mọi chất lượng.
- **chelsea 451x300 (56 block rộng, gcd = 56): raster 0/8 ở cả q60, q50, q40; lưới 8/8 ở cả ba.** Thăm dò thêm (`--exp chelsea`, 8 ID mỗi ô):
  raster đọc 8/8 khi lưu PNG và ở q90, nhưng 0/8 ở q60; cùng ảnh phóng lên 456x304 (57 block) thì raster 8/8 ở q60; cắt còn 448x296 (vẫn 56
  block) lại 0/8 ở q60; lưới 8/8 ở mọi ô. Vậy đây là điểm yếu theo bề rộng của raster, hiện ra trên ảnh thật khi có nén JPEG, **không cần crop**.
  Cơ chế (vì sao đúng bề rộng 56 block) mình chưa tách riêng.

### 4b. Chi phí giải mã

Ảnh 1 lõi, ảnh đã cắt trái 8 px, trung vị 15 lần, máy rảnh (`--exp cost`):

| ảnh        | đọc ID từ bảng tương quan | decoder thường, tổng (lưới) | bản raster cũ qua resync | ảnh lưới qua resync |
|------------|---------------------------|-----------------------------|--------------------------|---------------------|
| 640x480    | 0.04 ms                   | 4.0 ms                      | 67.6 ms                  | 61.7 ms             |
| 1280x960   | 0.06 ms                   | 16.1 ms                     | 97.3 ms                  | 84.9 ms             |

Bước tách 112 phép xoay rất rẻ; thời gian chủ yếu là tính tương quan DCT (3.8 / 16.0 ms), mà bản cũ cũng phải trả trước khi quyết
định gọi resync. Với một ảnh lưới bị cắt theo block, `extract` không còn phải chạy resync: tiết kiệm khoảng 60-80 ms mỗi ảnh ở các cỡ này.
Resync vẫn chạy khi crop lệch lưới 8 px (và khi decoder thường không đọc được).

## 5. Chọn độ dốc 41

Độ dốc là một phần của định dạng, nên chọn có đo. Hiện tượng: host có hoa văn tuần hoàn (bảng mạch, texture lặp, bảng tính) cộng vào
mỗi bit một độ lệch bằng tổng dọc theo các đường cùng độ dốc; vài độ dốc "cộng hưởng" với host và làm mất mã.

**Quét độ dốc, chỉ giải mã** (`--exp slopes --slopes all`; host bảng mạch 640x480 ở 4 hướng: gốc, lật trái-phải, lật trên-dưới, chuyển vị;
4 key x 4 host x 6 ID = 96 lần đọc mỗi ô). Trích:

```
raster  1.00 1.00 1.00 1.00        41   1.00 1.00 1.00 1.00     31  1.00 1.00 1.00 0.29
  9     0.00 0.00 0.00 0.98        71   1.00 1.00 1.00 1.00     25  1.00 1.00 1.00 0.00
 17     0.00 0.00 0.10 1.00        47   0.25 0.26 0.25 1.00     33  1.00 1.00 1.00 0.02
 65     0.00 0.00 0.00 1.00        1    0.67 0.62 0.68 0.59     81  1.00 1.00 1.00 0.00
```

Nhiều độ dốc đạt 1.00 ở hướng gốc nhưng sụp ở hướng chuyển vị (25, 31, 33, 43, 81, 87...), nên chỉ các độ dốc "min = 1.00" trên cả 4
hướng mới được xét (5, 11, 15, 19, 23, 27, 29, 41, 45, 51, ...). Trong số đó chọn 41 vì ngưỡng phủ 204 block vừa phải và sau đó
đo thêm bằng đường ống thật.

**Đường ống thật** (`--exp circuit`): host bảng mạch 640x480, crop (35,27,601,455) -> x0.75 -> JPEG q85 -> tìm tỉ lệ thật
(`find_spread_spectrum_id_resync_scaled`); 6 key x 4 host x 12 ID = 288 lần đọc:

| bố cục / độ dốc | đọc được | cặp (key, host) dưới 6/12 |
|-----------------|----------|---------------------------|
| raster (cũ)     | 241/288 = 83.7% | 3 |
| **41**          | **242/288 = 84.0%** | 2 |
| 71              | 241/288 = 83.7% | 4 |
| 33              | 241/288 = 83.7% | 3 |
| 81              | 240/288 = 83.3% | 2 |
| 31              | 233/288 = 80.9% | 3 |
| 17              | 231/288 = 80.2% | 3 |
| 95              | 232/288 = 80.6% | 3 |
| 47              | 112/288 = 38.9% | 15 |
| 65              | khoảng 21.5% (đo lần trước, không chạy lại) | - |

Nghĩa là: trên host cực đoan này **lưới 41 không tốt hơn raster** (84.0% so với 83.7%, chênh lệch nằm trong nhiễu); ưu điểm của nó
là bỏ giới hạn gcd và không phải tìm độ dốc. Với một cặp riêng (key 905, host 1), 30 ID ngẫu nhiên: raster 29/30, lưới 41 chỉ 22/30
(độ dốc 31 từng cho 15/30 ở cặp này, đó là lý do bỏ 31). Cặp (903, 0): 30/30 ở cả hai.

**Host lát tile** (`--exp tiles`, decode only): một texture ngẫu nhiên q x p block (q, p thuộc {2..16}, 144 host) lặp khắp ảnh 640x480.

| độ mạnh texture | raster | 31 | 41 | 71 |
|-----------------|--------|----|----|----|
| std 14          | 99.5% (430/432) | 100% | 100% | 100% |
| std 40          | 64.8% (280/432) | 87.5% | **88.0%** | 88.0% |

Host tile mạnh là nơi lưới thắng rõ; host tile nhẹ thì cả hai đều gần 100%.

### 5b. Nhiều host hơn: 32 host, và nơi 41 yếu (`--exp hosts`)

Lần đo đầu chọn 41 chỉ từ hai họ tuần hoàn tổng hợp, nên đo thêm: 18 ảnh của scikit-image (astronaut, brick, camera, cell, chelsea,
coffee, coins, grass, gravel, moon, page, rocket, text, clock, hubble_deep_field, immunohistochemistry, retina, checkerboard) và 14 host
tổng hợp (weave 4 kiểu chu kỳ, halftone, bảng tính, sọc dọc/ngang, tường gạch). Mỗi host 12 ID (mỗi ID một key), hai phép đọc, chỉ giải mã,
không tìm kiếm: **A** = không crop, JPEG q60, decoder thường; **B** = crop (35,27) -> x0.75 -> JPEG q85 -> phóng lại x1.3317 -> đọc ở
lưới đã biết.

| bố cục | A | B | host đọc dưới một nửa |
|--------|---|---|-----------------------|
| raster | 311/384 = 81.0% | 232/384 = 60.4% | 8 |
| **41** | **333/384 = 86.7%** | **273/384 = 71.1%** | 5 |
| 31     | 332/384 = 86.5% | 272/384 = 70.8% | 4 |
| 71     | 334/384 = 87.0% | 273/384 = 71.1% | 5 |

Theo từng host (chênh lệch tổng A + B của 41 so với raster, mỗi host 24 lần đọc): 41 hơn rõ ở chelsea (+24), text (+9), stripes v8 (+14),
stripes v16 (+15), cell, rocket, bảng tính; ngang bằng ở phần lớn host còn lại; **kém hơn ở 3 host**: `real:page` (A 1/12 so với 4/12; cả hai
gần như không đọc được), `real:clock` (B 3/12 so với 7/12; A 0/12 ở cả hai) và `syn:weave 16x16` (B 6/12 so với 12/12). Bốn host (page, checkerboard,
cell và clock ở phép A) gần như không bố cục nào đọc được: ảnh quá phẳng hoặc quá tương phản, giới hạn chung "ảnh trơn/bão hoà mang mark yếu" đã có sẵn.

**Điểm mù thật của độ dốc lẻ:** host có chu kỳ 2 block (16 px) theo cả hai chiều. Mọi độ dốc nguyên tố cùng nhau với 112 đều lẻ, nên chẵn lẻ của
chỉ số bit bằng chẵn lẻ của (r + c): mỗi bit gom các block thuộc cùng một nửa trong 4 lớp (r mod 2, c mod 2) của host chu kỳ 2 block, và độ lệch của host cộng thẳng vào bit. Quét bề rộng 432-720 px
trên host này (8 ID mỗi ô): raster **88/104** (8/8 ở mọi bề rộng có số block chẵn, 5-6/8 ở bề rộng lẻ), lưới 41 **70/104** (5-6/8 ở mọi bề rộng).
Nói cách khác lưới cố định trúng "trường hợp xấu" của raster ở mọi bề rộng, trong khi raster chỉ xấu ở một nửa số bề rộng.

**Thử độ dốc chẵn (gcd(S, 112) = 2)** để tránh điểm mù đó: 2, 6, 10, 18, 22, 26, 30, 34, 38, 46, 50, 54, 58, 62, 66, 74, n = 8 ID, cùng 32 host.
Weave 16x16 được cứu (8/8 ở cả A và B) nhưng sọc dọc 16 px lại thua (5/8 ở A và 2-3/8 ở B; raster ở bề rộng 640 px: 5/8 và 0/8; so với 8/8 và 8/8 của 41). Tổng thể
không độ dốc nào vượt trội: A 84.8%-88.3% và B 62.1%-74.6% (độ dốc 6: 88.3% / 74.6%, 41: 86.7% / 73.4%, chênh lệch nằm trong sai số của n = 8); độ dốc chẵn còn
mất tính chất "mỗi cột chứa đủ 112 bit". Vậy đổi điểm mù chứ không xoá được, nên giữ 41.

### 5c. Cặp (key 905, host mạch 1) đọc kém hơn

Chẩn đoán trên 30 ID ngẫu nhiên (lần chạy này lưới đọc 23/30, raster 30/30; lần đo trước 22/30 so với 29/30). Với các ảnh lưới không đọc được,
giá trị quét tỉ lệ tại tỉ lệ đúng (4/3) xếp hạng **11-16** trong các đỉnh (`_PEAKS_PER_KEY` = 4), tức đỉnh thật nằm ngoài 4 đỉnh được kiểm.
Đây là điểm yếu của bước xếp hạng đỉnh trên host cực đoan này (cả bước đọc lẫn mark vẫn ổn nếu có đúng tỉ lệ). Nâng số đỉnh lên khoảng 16 sẽ
cứu các ca này nhưng tốn gấp vài lần thời gian xác minh trên mọi ảnh không có mark (hiện khoảng 1 s mỗi seed), nên **không đổi** `_PEAKS_PER_KEY`;
ghi lại như một hạn chế.

## 6. Hạn chế, nói thẳng

- Dữ liệu: ảnh tổng hợp + 18 ảnh của scikit-image (mục 5b), chưa có ảnh chụp ngoài đời (điện thoại, ảnh chụp màn hình thật) và chưa có video.
  Độ dốc 41 hơn raster ở tổng thể (A 86.7% so với 81.0%; B 71.1% so với 60.4%) nhưng có điểm mù cấu trúc: host chu kỳ 2 block theo cả hai chiều
  (mục 5b), mà raster chỉ gặp ở nửa số bề rộng còn lưới gặp ở mọi bề rộng. Muốn đổi độ dốc sau này phải giữ 41 làm giả thuyết cho ảnh đã đóng dấu.
- Crop rất nhỏ (dải 2 cột, 17x12 block) chỉ đo trên ảnh tổng hợp, 1 ID mỗi ô: đừng đọc đó là tỉ lệ.
- Crop lệch lưới 8 px: decoder thường có đọc được khi lưới lệch vài pixel hay không phụ thuộc vào ID và key, nên những
  ca này vẫn dựa vào resync; việc này không thay đổi. Decoder thường đôi khi tự đọc được ảnh cắt lệch chỉ vài pixel
  (6/60 ID ngẫu nhiên ở gốc crop (37, 23), tức lưới lệch 3 và 1 px; 0/80 ở (36, 21), lệch 4 và 3 px; một ảnh test, một key). Đọc đúng, nhưng báo cáo
  không ghi "cropped" vì resync không chạy. **Điều này không mới**: cắt trên 1 px (dưới 7 px) cho decoder thường đọc 32/32 ở cả raster lẫn lưới (cắt trên
  3 hoặc 5 px: 0/32 ở cả hai), tức bản raster cũ cũng đọc được và không báo "cropped" khi lưới chỉ lệch 1 px. Cái mới là kiểu crop có cắt trái/phải cũng rơi vào
  trường hợp đó. Nó làm 3 test trong `tests/test_resync.py` chập chờn (1 lần trong 10-25 lần chạy) cho tới khi mình cố định (ID, seed) cho chúng. Không sửa phần
  báo cáo: muốn nó nói "cropped" thì mỗi lần extract ảnh sạch phải chạy thêm một lượt dò lưới, đổi thời gian lấy một cờ thông tin (chưa đo chi phí đó).
- `resync.py` **không ngắn đi đáng kể**: nó vẫn lo lệch lưới 8x8, tỉ lệ, và vòng raster cũ cho ảnh đóng dấu trước đó. Cái giảm là số giả
  thuyết (112 thay vì 112 x 112 cho ảnh mới) và giới hạn gcd.
- Tương thích ngược kiểm theo hai cách: (1) mô phỏng bố cục cũ trong test (`tests/layouts.py`); (2) **ảnh đóng dấu thật bằng bản gốc chưa vá**:
  15 ảnh (5 bề rộng x 3 ID, qua `wmapp.watermark` có sổ cái), đọc bằng `extract` của bản vá và của bản gốc; 6 kiểu (nguyên bản, JPEG q75, cắt trên/dưới,
  cắt trái 8, cắt trái 64 + phải 40, lệch lưới (37, 23) + JPEG q85) cho **cùng số lượng đọc được ở cả hai bản**: 15/15, 15/15, 15/15, 15/15, 9/15, 13/15.
  Tức ảnh cũ không tệ đi, và cũng không tốt lên: các giới hạn bề rộng cũ vẫn áp dụng cho ảnh cũ (9/15 ở kiểu cắt trái + phải là các ảnh rộng 448 và 896 px).
- Chỉ áp dụng cho ID chuẩn 10 ký tự, và quyết định này giữ nguyên: văn bản tự do có độ dài biến thiên, nên người đọc không biết chu kỳ để xoay, còn lớp LSB
  là lớp pixel, không có lưới block. Cả hai vẫn theo raster và vẫn có giới hạn bề rộng.
- Ảnh nhỏ (vài trăm block) không chứa đủ 112 bit trên lưới thì đóng dấu theo raster như cũ: đó là giới hạn toán học (cần >= 204 block với độ dốc 41),
  không phải của cách cài đặt.
- Cặp (905, host mạch 1) đọc kém hơn raster (mục 5c); nguyên nhân nằm ở bước xếp hạng đỉnh của quét tỉ lệ.

## 7. Chạy lại

```
python3 bench/experiments/id_lattice_layout.py --exp crops
python3 bench/experiments/id_lattice_layout.py --exp jpeg
python3 bench/experiments/id_lattice_layout.py --exp circuit --slopes raster,41      # ~4 phút
python3 bench/experiments/id_lattice_layout.py --exp slopes  --slopes all            # vài phút
python3 bench/experiments/id_lattice_layout.py --exp tiles   --slopes raster,41 --std 40
python3 bench/experiments/id_lattice_layout.py --exp cost
python3 bench/experiments/id_lattice_layout.py --exp chelsea
python3 bench/experiments/id_lattice_layout.py --exp hosts --slopes raster,41 --n 12       # 32 host, vài phút
```
