# `--adaptive` và OpenCV 5: ngõ cụt phụ thuộc (mục 9)

## 1. Lỗi

`wmcore/adaptive.py` dùng `cv2.CascadeClassifier` (Haar). OpenCV 5.0 và 5.1 không còn thuộc tính đó (đã kiểm: `hasattr(cv2, "CascadeClassifier")`
là `False` trên 5.0.0 và 5.1.0, `True` trên 4.10). Hệ quả, tái hiện trên bản gốc với OpenCV 5.1.0.95:

- `python cli/watermark.py in.jpg out.png --adaptive` → `AttributeError: module 'cv2' has no attribute 'CascadeClassifier'`
  (`adaptive.py`, hàm `_get_face_cascade`). Code cũ chỉ bắt `cv2.error`/`ValueError`, không bắt `AttributeError`.
- 13 test trong `test_adaptive.py` / `test_wmapp.py` fail.
- `requirements.txt` phải chặn `opencv-python-headless<5` để né lỗi.

## 2. Đã làm

Chuỗi detector mới (`wmcore/adaptive.py`):

| `--face-cascade` | dùng gì | nếu không dùng được |
|---|---|---|
| không đặt | YuNet đóng kèm (`cv2.FaceDetectorYN`) | Haar của OpenCV 4.x, kèm cảnh báo; không có nữa thì chỉ dùng bản đồ độ chi tiết, kèm cảnh báo |
| đường dẫn `.onnx` | file đó, coi như model dạng YuNet | bản đồ độ chi tiết + cảnh báo (nêu đường dẫn và lý do) |
| đường dẫn khác | file đó, coi như Haar XML (cần OpenCV 4.x) | bản đồ độ chi tiết + cảnh báo |

- **Không còn crash.** Thiếu detector chỉ làm bản đồ nhạy cảm còn tín hiệu độ chi tiết, như bạn đề nghị.
- **Cảnh báo một lần mỗi lần chạy**: `wmapp.prepare()` gọi `wmcore.face_detector_note()` và phát cảnh báo `adaptive_face_detector` qua bus ghi chú
  (CLI, API và serve cùng thấy). Trước đây `--face-cascade` sai đường dẫn thì im lặng, giờ cũng có cảnh báo. Người gọi `wmcore.compute_sensitivity_map`
  trực tiếp vẫn nhận bản đồ độ chi tiết không báo gì, nhưng có thể gọi `face_detector_note()`.
- **Model**: `face_detection_yunet_2026may.onnx` (229.738 byte, sha256 `ebafce4e…f0f0`, MIT, © 2020 Shiqi Yu) từ OpenCV Zoo, nằm trong
  `cli/wmcore/models/` cùng LICENSE và README. Hash được kiểm mỗi lần nạp; sai hash thì không dùng. Mình chọn bản `2026may` (kích thước động,
  bản mặc định của Zoo, README của Zoo nói tương thích engine ONNX của OpenCV 5); `2023mar` chạy giống hệt trên mọi phiên bản mình thử.
- Detector được tạo một lần, chạy thử trên ảnh đen 64×64 ngay lúc nạp, nên model nạp được mà không chạy được sẽ lộ ra ở `prepare()` chứ không
  giữa chừng một batch. Dòng `WARN … Targets are not supported by the new graph engine` mà OpenCV 5 in khi dựng mạng bị tắt chỉ trong lúc dựng.
- `requirements.txt` bỏ chặn `<5`.
- Docs/CLI help/docstring cập nhật (`docs/cli.md`, `docs/visible-mark.md`, `--face-cascade`, `watermark.py`).
- Test mới `tests/test_face_detector.py` (34 test; 14 đầu cho chuỗi detector, 20 sau cho hộp rác, xem mục 4) và ảnh `tests/data/face_256.jpg` (chân dung phi hành gia NASA, phạm vi công cộng).
  Các test giả lập OpenCV 5 bằng `monkeypatch.delattr(cv2, "CascadeClassifier")`, nên chạy được trên mọi phiên bản.

## 3. Đã đo

Mọi số dưới đây đo lại ở lượt cuối (bản đã vá, mục 4). Script nằm trong `bench/experiments/face_detector_eval.py` và
`face_detector_readback.py` (cần 9 ảnh + nhãn của dlib, không nằm trong repo; cách lấy ở docstring).

**Ma trận phiên bản × model.** OpenCV 4.10, 4.11, 4.14, 5.0, 5.1 × hai model (`2026may`, `2023mar`) trên astronaut, cameraman, nhiều kích thước,
kích thước lẻ, ảnh 3×3 và tái dùng một detector qua nhiều kích thước: kết quả giống nhau ở mọi ô, không lỗi. Mask `--adaptive` trên OpenCV 5.1 và 4.14
giống hệt từng pixel (max diff 0).

**Độ chính xác Haar so với YuNet** (9 ảnh PASCAL VOC 2011 của dlib `examples/faces`, 43 mặt có nhãn; ảnh có cạnh dài 480–500 px).
Ảnh được phóng/thu ×s để giả lập ảnh to nhỏ khác nhau, thu nhỏ ÷4 như tool làm mặc định, rồi dò. Một mặt "tìm được" khi có hộp IoU ≥ 0,3. Haar: `scaleFactor=1.1, minNeighbors=5, minSize=20`; YuNet: ngưỡng 0,7.

| ảnh (×s, cạnh dài) | Haar nhớ | YuNet nhớ | Haar ms/ảnh | YuNet ms/ảnh |
|---|---|---|---|---|
| ×0,5 (250 px) | 0/43 | 3/43 | 7,7 | 1,1 |
| ×1 (500 px) | 5/43 (12%) | 22/43 (51%) | 4,0 | 2,1 |
| ×2 (1000 px) | 22/43 (51%) | 43/43 (100%) | 24,6 | 3,9 |
| ×4 (2000 px, ~3 MP) | 38/43 (88%) | 43/43 (100%) | 96,4 | 12,7 |

- Ở ×4, hộp không khớp nhãn: Haar 0,22/ảnh, YuNet 0,00/ảnh. Cũng ở ×4, dò ở ÷2 hoặc ÷1 (không phải mặc định) YuNet vẫn 43/43 và Haar 93–95%, nhưng cả hai bắt đầu có hộp
  không khớp nhãn (YuNet 0,67–0,89/ảnh, Haar 1,44–4,22/ảnh); nhãn của tập này có thể thiếu mặt rất nhỏ nên đó chưa chắc là báo nhầm.
- Giới hạn kích thước (câu hỏi mở ở bản trước): sau khi thu nhỏ, mặt rộng từ 16 px trở lên YuNet tìm được hết (mọi ô đều 100%); dưới 16 px chỉ 17/78 (22%). Với tool, mặt dưới
  khoảng 64 px ở ảnh gốc (÷4) là vùng YuNet bỏ sót. Haar thì yếu cả ở 16–32 px, nơi YuNet vẫn đủ: nó tìm được 5/8 và 15/35 mặt (hai nhóm mặt), ở 32–64 px 7/8 và 31/35.
- YuNet nhanh hơn 2–8 lần ở ÷4 (1,9× ở ×1, 6,3× ở ×2, 7,6× ở ×4).
- Số WIDER FACE (AP 0,88/0,87/0,75) vẫn là của OpenCV Zoo, không phải mình đo.

**Detector có ảnh hưởng đến việc đọc lại mark ẩn không?** 11 ảnh (9 ảnh VOC phóng lên 1280 px rộng + astronaut + cameraman), cùng seed, `--adaptive --stamp-id --invisible spread`,
chỉ khác detector; đọc lại ID từ ledger:

| | sạch | JPEG 50 | JPEG 25 | JPEG 15 | JPEG 10 |
|---|---|---|---|---|---|
| Haar | 11/11 | 11/11 | 11/11 | 11/11 | 5/11 |
| YuNet | 11/11 | 11/11 | 11/11 | 11/11 | 4–5/11 |

Hai bản đồ khác nhau thật (độ chênh trung bình 0,02–0,16 mỗi ảnh) nhưng tỉ lệ đọc lại giống nhau. Ở JPEG 10 con số dao động 4–5/11 giữa các lần chạy với cả hai detector
(ID ngẫu nhiên mỗi lần), nên chênh lệch nằm trong nhiễu. Kết luận chỉ là "không thấy ảnh hưởng ở mẫu này" (n=11, một seed).

**OpenCV 4.9.0 (sàn trong `requirements.txt`)**: bản trước không thử được vì wheel của nó không import với numpy 2. Lần này chạy với numpy 1.26.4 (Python 3.12): model YuNet đóng kèm nạp và chạy,
bảng độ chính xác ở trên giống hệt từng ô (trừ cột thời gian) và cả bộ test pass (mục 6). Nên không cần nhánh dự phòng riêng cho 4.9.

## 4. Quyết định và lỗi tìm thấy lúc kiểm

### 4.1 Mặc định trên OpenCV 4.x: giữ YuNet

Bản trước để bạn quyết. Bạn bảo mình tự xử, nên mình quyết: **YuNet là mặc định trên cả 4.x và 5.x.** Lý do: (1) cùng một lệnh cho cùng kết quả trên mọi phiên bản
OpenCV (Haar mặc định trên 4.x thì ra hai kết quả tùy phiên bản); (2) ở cả 12 cấu hình đo (3 mức thu nhỏ × 4 cỡ ảnh) YuNet nhớ nhiều hơn Haar (100% so 88% ở ảnh ~3 MP với mặc định ÷4,
51% so 12% ở ảnh 500 px), và ở mặc định không báo nhầm trên tập này; (3) nhanh hơn 2–8 lần; (4) không thấy khác biệt ở tỉ lệ đọc lại mark ẩn.

Hệ quả cần biết: trên 4.x, cùng một lệnh `--adaptive` có thể ra pixel khác bản trước (vùng được tô đậm hơn khác). Mark ẩn không đổi định dạng và vẫn đọc như nhau.
Muốn Haar như cũ: `--face-cascade <đường dẫn haarcascade_frontalface_default.xml>`; muốn Haar làm mặc định trên 4.x: đổi thứ tự trong `_resolve_uncached`.

### 4.2 Lỗi tìm thấy khi giả lập CI: hộp "mặt" rác từ OpenCV 4.14 (đã vá)

Chạy bộ test đầy đủ trong môi trường giống job bắt buộc của CI (Python 3.12 + đúng `requirements-lock.txt`) cho **2 fail** ở `test_adaptive.py::TestComputeSensitivityMap`:
`OverflowError: cannot convert float infinity to integer` ở `adaptive.py` (đoạn đổi hộp mặt của YuNet sang số nguyên). Chạy riêng thì pass, nên không phải lỗi logic của test.

Truy ra:
- Chạy 12 bản `test_adaptive.py` song song (CPU bị tranh chấp) thì khoảng 1/72 lần fail đúng lỗi đó.
- Gọi thẳng `net.detect` trong 1200 tiến trình mới (12 song song): **6/1200 lần trả ra một dòng rác** (ví dụ x=-inf, y=-6,2e20, w=inf, h=0), **0/1200 khi `cv2.setNumThreads(1)`**.
  Nhiều khả năng là race trong thread pool của module DNN (OpenCV 4.14.0.94). Mình chỉ đo trên bản đó, chưa đo trên 5.1 hay 4.9.
- Hậu quả bản trước: tool sập giữa chừng bằng `OverflowError`. Nếu dòng rác hữu hạn thì sẽ không sập mà tô cả ảnh như một khuôn mặt (suy luận, chưa gặp trường hợp đó).

Vá (`wmcore/adaptive.py`): `_sane_boxes` chỉ nhận một hàng khi hộp có bốn số hữu hạn, có diện tích, không lớn hơn 2× ảnh và có giao với ảnh. Nếu có hàng không đạt thì chạy lại `net.detect`
(tối đa `_YUNET_ATTEMPTS = 3` lượt); sau lượt cuối chỉ giữ hàng đạt. Mình không đặt `cv2.setNumThreads(1)`: đó là cài đặt toàn tiến trình, ảnh hưởng mọi chỗ khác.
Thêm 20 test (`test_face_detector.py`) dùng mạng giả trả dòng rác theo kịch bản, nên chứng minh được logic mà không cần tái hiện race.

**Đợt sau: siết thêm điểm số và landmark (vì "dòng rác trông hợp lệ vẫn lọt")**

Chỉ nhìn hộp là phép thử yếu. Mô phỏng hỏng hàng ngẫu nhiên (không cần race; `bench/experiments/yunet_glitch_probe.py mc`, 200000 hàng mỗi kiểu, nền là 43 hàng thật), tỉ lệ hàng bị coi là hợp lệ:

| Kiểu hỏng | chỉ hộp (bản trước) | hộp + điểm số + landmark (bản này) |
|---|---|---|
| bit ngẫu nhiên ở cả 15 cột | 1,07% | 0,0000% |
| bit ngẫu nhiên ở 4 cột hộp | 1,07% | 0,0005% |
| bit ngẫu nhiên ở landmark + điểm số (hộp còn nguyên) | 76,8% | 0,0000% |
| bit ngẫu nhiên ở một nửa số cột | 18,8% | 0,0040% |
| hộp thay bằng số ngẫu nhiên đều trong ảnh (hỏng "trông hợp lệ" nhất) | 24,9% | 4,3% |

Hàng giờ còn phải có (khi đủ 15 cột) điểm số trong [0,7; 1] và năm landmark hữu hạn, lệch ra ngoài hộp không quá 25% kích thước hộp. Căn cứ: 454 hàng thật (9 ảnh, nhiều tỉ lệ, OpenCV 4.9 / 4.14 / 5.1 cho
cùng số liệu): điểm số 0,72 đến 0,95, mọi landmark nằm trong hộp (độ lệch ra ngoài 0,000; lượt đo rộng hơn ở dưới thấy tới 0,225 với mặt bị mép ảnh cắt). 43 hàng thật dùng làm nền mô phỏng không bị coi là hỏng, và test chạy mạng thật ở nhiều tỉ lệ không có báo động giả.
Hàng không đủ 15 cột (model `.onnx` khác) thì chỉ xét hộp như trước. Còn thêm: ép kiểu tín hiệu NaN (signalling NaN) và tràn số không còn làm bật `RuntimeWarning` từ chính hàm kiểm.
Test mới (`test_face_detector.py`, 23 ca): 13 ca hàng có hộp tốt nhưng điểm số/landmark vô lý, 5 ca hàng thật được giữ, 2 ca hàng ngắn, ca NaN, ca mô phỏng ngẫu nhiên với seed cố định (đòi 0,01% và nhỏ hơn nửa so với chỉ-hộp), ca mạng thật không báo động giả.
Chạy bộ test mới trên `_sane_boxes` cũ thì 15 test fail (13 + NaN + mô phỏng), tức là chúng phân biệt được hai bản.

Giới hạn của cách vá và cách kiểm:
- **Race không tái hiện được nữa**: trên máy ở đợt này, 0/4520 tiến trình mới (1500 ở 6 song song, 1500 ở 20 song song, 1520 bằng probe gốc ở 8 song song), so với 6/1200 trước đó. Nên stress test vẫn không chứng minh được bản vá
  (và cũng không đo được việc dòng rác trông hợp lệ có thật sự xảy ra). Bản vá dựa vào test xác định và mô phỏng ở trên; mô phỏng là một mô hình của hỏng hóc, không phải hỏng hóc thật.
- **Lượt đo thêm trên OpenCV 5.0.0.93 (cùng môi trường lock, Python 3.12, máy 1 nhân CPU)**: `test_face_detector.py` 56 pass, 1 skip trên cả 4.14.0.94 và 5.0.0.93.
  Stress bằng `yunet_glitch_probe.py race` (9 ảnh dlib, 12 tiến trình song song): chế độ `raw` 0/1000 tiến trình mới trên 4.14.0.94 và 0/1000 trên 5.0.0.93;
  chế độ `wrapped` 0/400 trên mỗi bản. Tức là **không thấy dòng rác ở bản nào, kể cả bản 4.14.0.94 từng cho 6/1200**, nên lượt này cũng không phân biệt được trước/sau khi vá
  và không nói được 5.0 có hay không có race. Máy đo chỉ có 1 nhân nên các luồng của DNN chỉ chia thời gian chứ không chạy song song thật; muốn một phép đo có nghĩa thì
  chạy lại lệnh `race` trên máy nhiều nhân (ví dụ runner CI) với `raw`, rồi `wrapped`.
- **Phần còn lọt, và ngưỡng 0,25 (đo lại trên nhiều mặt hơn, `bench/experiments/yunet_check_calibration.py`)**: kiểu "hộp thay bằng số ngẫu nhiên, landmark của mặt thật" vẫn lọt
  (4,3% ở bảng trên với nền 43 hàng; 3,7% với nền 10824 hàng dưới đây, mặt đặt ngẫu nhiên trong ảnh 160x120).
  Phép đo: 46 ảnh (9 ảnh dlib + ảnh trong repo `ageitgey/face_recognition`, `ShiqiYu/libfacedetection`, `opencv/opencv_zoo`, lấy bằng `git clone --depth 1`), 44 ảnh cho ra mặt, hai tỉ lệ (cạnh dài 320 và 512),
  38 biến thể mỗi ảnh -> **10824 hàng thật của mạng**. Không cần nhãn vì câu hỏi chỉ là "kiểm tra có loại thứ mạng tự trả ra không". Chạy trên OpenCV 4.14.0.94 và 5.0.0.93: cùng số hàng ở mọi biến thể và bảng độ lệch / tỉ lệ bị loại giống hệt (chỉ khác một ô: điểm thấp nhất của `rot30`, 0,70 và 0,71); từng hàng thì không trùng từng bit (ghép theo tâm hộp, chênh tối đa 14,5 đơn vị ở biến thể xoay 45 độ, có thể do hai bản tìm ra mặt hơi khác nhau).

  | Biến thể | hàng | độ lệch landmark ra ngoài hộp, lớn nhất (tỉ lệ kích thước hộp) |
  |---|---|---|
  | gốc, lật, mờ, tối + nhiễu, JPEG chất lượng 15, phóng to từ nửa độ phân giải | 1142 | 0,020 (một hàng lật); còn lại 0,000 |
  | xoay trong mặt phẳng 15, 30, 45, 90, 180 độ | 598 | 0,000 |
  | che nửa dưới, dải mắt, nửa trái của mọi mặt | 531 | 0,000 |
  | mặt bị mép ảnh cắt (20/40/60/80% từ 4 phía) | 6910 | **0,225** (cắt 40% ở mép trên) |
  | mặt ở góc ảnh (40/60%) | 1643 | 0,179 |

  Số hàng thật bị loại theo ngưỡng: 0,25 -> 0/10824; 0,2 -> 5 (0,05%); 0,15 -> 19; 0,1 -> 64 (0,6%; riêng mặt bị cắt 40% ở mép trái thì 6,1% số hàng, ở mép trên 60% thì 2,9%); 0,05 -> 175 (mặt cắt 40% ở mép trái: 11,4%).
  Mặt nghiêng, bị che và ảnh xấu **không** là chỗ nguy hiểm (0 hàng bị loại ở bất kỳ ngưỡng nào từ 0,02 trở lên); chỗ nguy hiểm là mặt bị mép ảnh cắt, vì khi đó mạng đoán landmark ra ngoài hộp.
  Lượng lọt của kiểu hỏng xấu nhất theo ngưỡng: 0,02 -> 1,38%; 0,05 -> 1,63%; 0,1 -> 2,06%; 0,15 -> 2,56%; 0,2 -> 3,10%; 0,25 -> 3,66%. Tức là siết từ 0,25 xuống 0,1 chỉ bớt 1,6 điểm phần trăm
  lọt của một kiểu hỏng mô hình (chưa từng thấy ngoài đời), đổi lại loại thêm 0,6% hàng thật (cao hơn nhiều với mặt ở mép ảnh), và dưới 0,02 vẫn còn lọt 1,4%: **không nên siết**. Ngược lại, biên của 0,25 là mỏng
  (lớn nhất đã thấy 0,225, dư 11%), nên cũng không nên coi nó là dư dả; một mặt bị cắt nặng hơn các biến thể trên có thể vượt, và khi đó mặt đó mất boost.
  Đã thử một phép khác: so độ trải của 5 landmark với kích thước hộp (cận lấy từ nhóm đứng thẳng): bản chặt nhất loại 3,7% mặt nghiêng và 7,1% mặt bị cắt mép mà vẫn để lọt 10,9% (xét riêng), nên bỏ.
  Hàng rác thật từng thấy (x=-inf, w=inf, y=-6,2e20) đã bị kiểm tra hộp bắt; "hàng rác hữu hạn trông hợp lệ" vẫn chỉ là mô hình.
  Giới hạn của lượt đo này: ảnh chủ yếu là chân dung/ảnh ví dụ (có người nổi tiếng nhiều lần), 46 ảnh chứ không phải một tập đa dạng; ảnh "mặt bị cắt" là do mình cắt ảnh, không phải ảnh chụp lệch thật;
  không có nhãn nên không đo được bỏ sót mặt.
- Race cũng có thể làm detector bỏ sót mặt (không đo được).

## 5. Chưa làm / giới hạn

- **Số đo độ chính xác vẫn nhỏ**: 9 ảnh / 43 mặt, một tập (VOC qua dlib), ảnh nhỏ được phóng to để giả lập ảnh lớn; nhãn có thể thiếu mặt nhỏ. Đủ để chọn mặc định, chưa phải benchmark có ý nghĩa thống kê.
  Muốn đo thật cần một tập như WIDER FACE.
- Thử đọc lại mark ẩn: n=11, một seed (mục 3).
- Detector vẫn chạy trên ảnh thu nhỏ ÷4, nên mặt dưới khoảng 64 px ở ảnh gốc vẫn bị bỏ sót nhiều (mục 3).
- Với `--face-cascade` là `.onnx`, model phải đúng định dạng đầu ra của YuNet (`cv2.FaceDetectorYN`); model khác sẽ không báo lỗi lúc nạp mà có thể cho kết quả vô nghĩa
  (lúc nạp chỉ chạy thử trên ảnh đen).
- **CI thật (GitHub Actions) vẫn chưa chạy**, không có cách chạy từ đây. Đã chạy bộ test đầy đủ ở hai job bằng venv (mục 6) và thêm Python 3.10, 3.11, 3.13 và OpenCV 4.9 (xem `LATVAT-NOTES.md`, "Đợt đóng giới hạn").
  Container kiểm là Ubuntu 24.04 với ffmpeg 6.1.1-3ubuntu5 từ apt, cùng bản phát hành với `ubuntu-latest` (mình chưa xác minh runner hiện cài đúng phiên bản nào, bản vá bảo mật có thể khác);
  `actionlint` 1.7.12 không báo lỗi gì ở `tests.yml` (không có shellcheck/pyflakes nên hai luật đó tắt). Chưa giả lập: runner thật, macOS/Windows (workflow chỉ chạy ubuntu-latest).
