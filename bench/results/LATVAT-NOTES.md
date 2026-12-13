# Lặt vặt: 8 mục (seed, layer lưới, ngân sách, audio, quyền file, lỗi 500, bench/)

Mỗi mục: đã kiểm có đúng không, đã sửa gì, đo được gì, hành vi nào đổi, còn thiếu gì.

## 1. `derive_seed` dễ trùng

**Đúng.** Công thức cũ `seed + crc32(key) % 100000` chỉ có 100.000 giá trị. Đo (seed gốc 7, tên file `IMG_00000.jpg`…):

| số file | file bị trùng seed với file khác (cũ) | (mới) |
|---|---|---|
| 1.000 | 6 | 0 |
| 10.000 | 473 | 0 |
| 100.000 | 36.964 (chỉ 63.036 seed khác nhau) | 0 |

Hai seed gốc kề nhau còn chồng dải: file của seed 8 trùng seed của file thuộc seed 7 ở 37/2000 file (mới: 0).

**Đã sửa**: `derive_seed` = 48 bit đầu của SHA-256 trên `"derive_seed/v2" + seed + key`. Các seed không còn liên hệ số học với nhau.

**Cái không đổi, có chủ ý**: khóa mark ẩn theo đoạn của video (`derive_segment_key`) giữ nguyên công thức cũ. Bộ giải mã tính lại khóa này
từ khóa gốc trong ledger; đổi công thức là làm mồ côi mọi video đã đóng dấu. Trùng ở đây chỉ xảy ra giữa các đoạn của cùng một video
(vài chục đoạn), nên rủi ro thực tế rất nhỏ. Có test ghim công thức cũ và test kiểm `video.py` dùng đúng hàm.

**Thay đổi hành vi**: seed của lớp **nhìn thấy** theo từng file (jitter vị trí/góc/alpha của lưới) đổi, nên cùng `--seed` + batch cho bố cục jitter
khác bản cũ. Hình dạng mark, cách đọc mark ẩn của ảnh không đổi (khóa mark ẩn lấy từ ledger/`--ss-seed`, không qua `derive_seed`).
Test: `tests/test_seed_derivation.py` (11 test).

## 2 + 3. Layer lưới: canvas diagonal² và rotate từng ô

**Đúng cả hai.** Ở 12 MP (4000×3000): canvas 5500×5500 RGBA = 121 MB trong khi vùng cần giữ là 48 MB; 528 ô, 58% nằm ngoài ảnh; 91% thời gian là `Image.rotate`.

**Đã sửa** (`wmcore/visible.py`):
- canvas chỉ bằng vùng giữ lại, ô nào không thể chạm vùng đó thì bỏ (vẫn bốc số ngẫu nhiên cho ô đó, để dòng RNG và vì thế kết quả theo seed không đổi);
- chỉ xoay phần có mực của ô (bbox), bằng `Image.transform` AFFINE tái tạo đúng số học của `rotate(expand=True, BICUBIC)`;
- lúc nạp, tự kiểm cách xoay nhanh với `rotate` thật của Pillow đang chạy; lệch (Pillow tương lai đổi số học) thì tự quay về `rotate` nguyên ô, vẫn ra đúng pixel;
- lớp infill của `--adaptive` giữ mảng uint8 thay vì bản sao float32 của cả layer.

**Đo** (máy này, Pillow 12.3.0, `layer_profile`): 12 MP: **3,56 s → 0,68 s (5,2×)**; RSS đỉnh của tiến trình 219 → 103 MB.
(Bạn đo 4,6 s với 3,6 s rotate trên máy bạn; tỉ lệ cùng cỡ.)

**Pixel y hệt.** `tests/test_visible_layer.py` có bản builder cũ làm tham chiếu và so từng byte: 6 cấu hình (mặc định, góc 0, góc 90, góc âm + jitter lớn,
font to/spacing nhỏ, opacity 0) × 3 kích thước (kể cả kích thước lẻ), cộng lớp adaptive. Thêm: không cấp phát canvas nào lớn hơn layer; ô không thể hiện không bị render;
xoay-chỉ-mực == xoay-cả-ô trên 60 ô ngẫu nhiên; đường lùi về `rotate` cho cùng pixel.

**Lưu ý**: `wmapp.estimate_tiles` (giới hạn của server) vẫn đếm số vị trí lưới mà builder duyệt, nên là cận trên của số ô thực sự render (khoảng một nửa).
Mình giữ nguyên để cái server chấp nhận không đổi. Test `test_wmapp.py` cũ đòi "ước lượng == số ô vẽ" nên fail sau thay đổi này (5 test);
đã đổi thành "ước lượng == số vị trí duyệt" và "số ô vẽ ≤ ước lượng". Chỉ bộ test đầy đủ mới bắt được lỗi này.

## 4. Ngân sách tìm kiếm phụ thuộc đồng hồ

**Đúng.** `resync.py`, `rescale.py`, `extraction.py` dừng theo `time.monotonic()`, nên cùng ảnh, cùng khóa có thể ra "đọc được" ở máy nhanh và "chưa kết luận" ở máy chậm hoặc đang bận.
Test cũ đua một đồng hồ thật 1,2 s với vòng quét 6 khóa (comment của test cũ ghi nó từng fail trên runner nhanh hơn).

**Đã sửa**: `wmcore/budget.py`. Ngân sách tính bằng **giây tham chiếu**: mỗi đơn vị việc (một bước quét, một bước tinh chỉnh, một lần đọc cả ảnh, một lần giải mã ở chiều rộng thử) bị trừ
một chi phí cố định từ mô hình, không phải thời gian thật. Cùng ảnh + khóa + ngân sách thì làm cùng việc và kết thúc cùng chỗ, trên máy nào cũng vậy.
- Một ngân sách chung cho mọi thứ `--rescale` làm với một ảnh: tìm quy mô+crop được tối đa 40% (như trước), phần còn lại cho tìm resize cổ điển, từng khóa trong ledger.
- Hết ngân sách vẫn chỉ có nghĩa "dừng sớm, chưa kết luận" (`budget_exhausted`), không bao giờ nới ngưỡng chấp nhận, nên không tạo ra ID sai.
- `max_seconds` giữ tên; nhận số, `None` (không giới hạn) hoặc một `Budget` dùng chung. Mặc định giữ nguyên số (10 / 20 / 5 mỗi khung video), giờ là giây tham chiếu.
- Test: `tests/test_budget.py` (số học ngân sách; mã tìm kiếm không còn đọc đồng hồ, kiểm bằng nguồn; **chạy chậm đi vẫn kết thúc y hệt**, kể cả `spent` đến từng lần trừ; số khóa đọc được đúng bằng số khóa ngân sách trả nổi).
  Test cũ đua đồng hồ được viết lại: ngân sách = đúng chi phí một vòng quét, nên luôn hết ngay sau vòng đầu.

**Mô hình chi phí so với thời gian thật** (`bench/experiments/budget_calibration.py`, chạy lại được; máy này):

| việc | thật | mô hình |
|---|---|---|
| đọc 1 khóa, 0,3 / 1,2 / 4 / 12 MP | 15,9 / 18,9 / 28,0 / 53,3 ms | 14,3 / 18,4 / 30,9 / 67,0 ms |
| 1 bước quét (1 khóa) | 0,58–1,12 ms | 0,80 ms |
| 1 bước tinh chỉnh | 1,30 ms | 2,00 ms |
| patch `--rescale` 160 / 320 / 640 / 960 px | 3,0 / 9,7 / 36,7 / 79,6 ms | 2,8 / 11,3 / 45,1 / 101,4 ms |
| giải mã 0,3 / 1,2 / 4 / 12 MP | 2,1 / 6,6 / 22,1 / 82,7 ms | 2,3 / 9,1 / 30,5 / 91,8 ms |

Cả cuộc tìm (ảnh không có mark): ước lượng / thời gian thật = **0,77–1,30** trên 13 phép thử (crop 20 khóa, quy mô+crop 1 và 6 khóa, `--rescale` 0,3–4 MP). Mô hình cố ý làm tròn lên một chút ở các đơn vị lớn.

**Cái bạn cần biết**:
- Đây là **mô hình, không phải đồng hồ bấm giờ**: nó không bảo đảm thời gian thật. Máy chậm gấp đôi thì 20 giây tham chiếu mất ~40 giây thật; máy nhanh thì xong sớm hơn.
  Đổi lại, kết quả không còn đổi theo máy. Muốn giới hạn thời gian thật thì cần đồng hồ, và quay lại đúng vấn đề cũ.
- Phần không đưa vào mô hình (nạp ảnh, đổi định dạng, bộ nhớ) làm ước lượng lệch ở các ảnh rất nhỏ (cột "crop 1,2 MP, tiền kiểm" cho 0,78).
- Hằng số hiệu chuẩn trên máy này (1 lõi, container cloud). Muốn hiệu chuẩn lại: chạy script trên, sửa hằng số đầu `wmcore/budget.py`.
- Con số "38 trên 42 ca đọc được với ngân sách 8 s" trong `docs/video.md` được đo hồi còn dùng đồng hồ; chưa đo lại bằng giây tham chiếu.

## 5. Audio video luôn encode lại AAC

**Đúng.** Lệnh ffmpeg luôn `-c:a aac -b:a 192k`: mỗi video qua tay tool mất thêm một thế hệ audio, kể cả khi nguồn đã là AAC.

**Đã sửa** (`cli/video.py`): dò codec audio đầu tiên của nguồn (`ffprobe`, không có thì đọc báo cáo của `ffmpeg -i`); nếu codec nằm trong danh sách **copy được vào container đầu ra**
thì `-c:a copy`, ngược lại vẫn AAC 192k và in một ghi chú nói rõ lý do (`audio_reencoded`).

| container ra | copy được |
|---|---|
| `.mp4` | aac, mp3, ac3, eac3 |
| `.m4v` | aac (ban đầu mình ghi cả mp3/ac3/eac3: sai, xem "Đợt đóng giới hạn" bên dưới) |
| `.mov` | + alac, pcm_s16le, pcm_s24le |
| `.mkv` | + opus, vorbis, flac, dts, truehd |
| `.webm` | opus, vorbis |
| `.avi` | mp3, ac3, pcm_s16le |

Không dò được codec thì làm như cũ (AAC). (Bảng này là bản gốc của đợt đó; bản đã sửa và các cải tiến nằm ở "Đợt đóng giới hạn" cuối file.) Nguồn không có audio: không đổi. Chỉ giữ track audio đầu tiên (như trước).

**Đo**: test so **hash từng gói audio** (`ffprobe -show_data_hash`) giữa nguồn và đầu ra: giống hệt với aac/mp4, mp3/mp4, mp3/mkv, flac/mkv (đầu ra chỉ có thể ngắn hơn vài gói vì `-shortest`).
Đối chứng: encode lại AAC cho hash khác. Test cũng kiểm: flac→mp4 bị encode lại AAC kèm ghi chú; video câm vẫn câm; dò codec không có `ffprobe`; file hỏng rơi về AAC.

**Chưa làm / giới hạn** (lúc viết): nhiều track audio (chỉ giữ track đầu). Copy nghĩa là giữ nguyên stream nguồn, kể cả độ trễ đầu; chưa so lệch A/V với nguồn có audio bắt đầu muộn.
Lúc đó còn ba điều nữa, đều đã xử ở "Đợt đóng giới hạn" cuối file: test end-to-end chỉ có bốn cặp; `.webm` ghi ra hỏng từ trước (H.264 không vào WebM); và rò shared memory khi ffmpeg lỗi.

## 6. Key/ledger chmod sau khi ghi

**Đúng, hai chỗ.**
- **Ledger** (`wmapp/ledger.py`): SQLite tạo file theo umask (thường 0644), chmod 0600 sau khi ghi schema. Giờ file được tạo trước bằng `os.open(O_CREAT|O_EXCL, 0o600)` rồi mới mở bằng SQLite
  (0 byte là CSDL rỗng hợp lệ; journal/WAL của SQLite thừa quyền của file chính). `O_EXCL`: ai tạo trước một tích tắc thì file không bị coi là mới và không bị đụng vào. Ledger có sẵn giữ nguyên quyền chủ nhân đặt.
- **Khóa ký C2PA dev** (`c2pa_provenance.py`): `write_bytes` rồi `chmod`. Giờ ghi vào file tạm do `mkstemp` tạo (0600, nguyên tử) cùng thư mục rồi `os.replace`: không lúc nào có file khóa đọc được bởi người khác, và không ai thấy khóa ghi dở.

**Test** (`tests/test_private_files.py`): chạy với umask 0 **và `os.chmod` bị tắt**, nên file chỉ có thể ra 0600 nếu được *tạo* như thế; nhìn file đúng lúc SQLite mở lần đầu và đúng lúc khóa được `replace` vào chỗ.
Chỉ unix; Windows không có quyền kiểu này (best effort như trước).

**Chưa sửa**: cặp cert + key vẫn ghi hai file riêng, hai tiến trình chạy đồng thời lần đầu có thể tạo hai cặp lệch nhau (docstring cũ đã dặn gọi một lần trước). Thư mục chứa không bị ép 0700.

## 7. Thông báo lỗi 500 lộ nội dung exception

**Đúng.** `serve.py` trả `f"{type(exc).__name__}: {exc}"` cho client: tên lớp, nội dung, và thường là đường dẫn file trên server.

**Đã sửa**: 500 giờ chỉ nói `internal error (reference 1a2b3c4d); the details are in the server log`. Exception đầy đủ (loại, nội dung, traceback) ghi vào log server (stderr, logger `wmapp.serve`) dưới cùng mã `reference`
(mã ngẫu nhiên, mỗi lần một mã). `serve.py` bật logging mặc định ở mức WARNING nên lỗi luôn thấy.

Hai chỗ liên quan mình sửa theo:
- Lỗi file ledger (`LedgerFileError`, lớp con của `SpecError`, nên CLI giữ nguyên thông báo và mã thoát) từng ra 422 kèm **đường dẫn ledger của server**; giờ đi đường 500 chung.
- Ảnh upload bị cắt/hỏng từng thành 500 (lỗi xuất hiện sâu trong pipeline); khi các 500 không còn kể lý do, đó sẽ là một lỗi mất thông tin. Giờ `_sniff` giải mã thử ảnh (khi nằm trong giới hạn pixel) và trả **415 `bad_image`**.
  Đối chứng: không có bước này, ảnh PNG cắt đôi cho 500. `/api/verify` không giải mã (file hỏng vẫn có thể mang manifest đáng verify).

Test: `test_serve.py` (500 không chứa nội dung exception/đường dẫn nhưng log có, cùng mã; mỗi 500 một mã; ledger hỏng không lộ đường dẫn; ảnh cắt cho 415 ở watermark và extract).
**Chưa làm**: thông báo của `SpecError`/`LimitError` (lỗi do input của client) vẫn gửi nguyên văn, đó là chủ ý; mình không soát từng thông báo đó xem có chứa gì ngoài input.

## 8. `bench/` chiếm chỗ

Đo (cây hiện tại): `bench/` = **1,58 MB trong 3,2 MB** của repo (49%).
- khung đo `bench/*.py`: 1.900 dòng, 89 KB, **bị `tests/` import** (`test_bench.py`, `test_repost_roundtrip.py`, `conftest.py`);
- `experiments/`: 3.700 dòng, 226 KB;
- `results/`: 1,28 MB, trong đó ghi chú `*-NOTES.md` ~200 KB, còn lại là bảng thô và ảnh (PNG 648 KB).
(Bạn ghi ~4,2k dòng và ~150 KB ghi chú; cây hiện tại 5,6k dòng và ~200 KB vì các mục 7–9 và lần này đã thêm script/ghi chú vào đó.)

**Không xóa gì và không chuyển đi đâu**: test phụ thuộc khung đo, và các ghi chú được `docs/` dẫn tới. Làm hai việc có thể đảo ngược:
- `.gitattributes`: `export-ignore` cho `bench/results/*/` và `bench/results/*.txt` (dữ liệu thô, ảnh, ~1,1 MB). `git archive`/"Download ZIP"/tarball của GitHub không còn chứa chúng: **3,23 → 2,11 MB (-35%)**
  (đo bằng `git archive` trên repo thử). `git clone` vẫn có đủ. Xóa file `.gitattributes` là về như cũ.
- `bench/README.md`: bảng "cái gì ở đây, cái gì không có trong archive".

**Nếu bạn muốn tách hẳn** `bench/` khỏi repo (việc của chủ repo, vì viết lại lịch sử): chuyển `bench/` sang repo riêng (`git subtree split -P bench`), giữ lại khung đo + hai test import nó, hoặc bỏ cả hai test.
Mình không làm vì nó đổi lịch sử git và bỏ đi hai test đang chạy.

## Phát hiện thêm (ngoài danh sách): đã xử ở "Đợt đóng giới hạn"

- Khi ffmpeg lỗi giữa chừng (ví dụ ghi `.webm`), tiến trình in `resource_tracker: There appear to be 2 leaked shared_memory objects`: vùng nhớ chia sẻ của các worker không được dọn ở đường lỗi.
  Có sẵn từ cây mục 9 (mình chạy lại trên đó để chắc), không do lần này gây ra.

## Kết quả test

Lần chạy đầy đủ cuối cùng, trên cây này:
- **OpenCV 4.14.0.94: 992 passed, 13 skipped, 0 failed.**
- **OpenCV 5.1.0.95: 991 passed, 14 skipped, 0 failed.**

Trước đó, lần chạy đầy đủ đầu tiên có 5 fail ở `test_wmapp.py::test_tile_estimate_*` (mục 2+3, lỗi do thay đổi layer của mình, đã sửa); các test nhắm riêng vào layer chạy xanh nhưng không chạm test đó.
Lúc đó chưa chạy CI thật và chưa thử Python 3.10/3.11: xem "Đợt đóng giới hạn" bên dưới.
Test mới của đợt này: `test_budget.py`, `test_video_audio.py`, `test_private_files.py`, `test_visible_layer.py`, `test_seed_derivation.py` (thêm), `test_serve.py` (viết lại/thêm). Test video audio và serve cần ffmpeg/ffprobe, tự skip nếu không có.

## Đợt đóng giới hạn (sau báo cáo "lặt vặt")

Báo cáo trước nêu năm giới hạn. Làm từng cái; lần chạy kiểm chứng lòi thêm hai lỗi nữa (một do chính mình gây ở mục 5 phía trên, một có sẵn từ mục 7), ghi ở mục 3 và 6.

### 1. `.webm` ghi ra hỏng: đã sửa

Tái hiện: mọi nguồn (mp4 hay webm) ghi ra `.webm` đều thất bại, ffmpeg từ chối H.264 trong WebM.
Sửa (`cli/video.py`): video mã hóa theo container: H.264 như cũ, riêng `.webm` dùng VP9 (`libvpx-vp9 -crf 20 -b:v 0 -row-mt 1 -deadline good -cpu-used 4`). Audio phải encode lại thì WebM không nhận AAC, nên
dùng Opus 160k (Vorbis 192k nếu ffmpeg thiếu libopus); nguồn là Opus/Vorbis thì copy như thường. Tool hỏi ffmpeg có encoder đó không (`ffmpeg -encoders`) **trước khi đọc frame**; thiếu thì báo lỗi nêu đúng tên encoder.
Không có ffmpeg (writer của OpenCV): `.webm` dùng VP90; trước đó `mp4v` vào `.webm` làm writer không mở được mà tool cứ chạy tiếp và không ghi gì, không báo lỗi. Giờ writer không mở được ở mọi container đều là lỗi rõ ràng.

Đo: mark ẩn (spread) đọc lại được **36/36 frame** từ file `.webm`, giống `.mp4` và `.mkv` (ba clip, một máy). VP9 chậm hơn: đoạn ffmpeg mất 6,3 s so với 2,6 s của H.264 cho 60 frame 720p
(ảnh nhiễu, 2 nhân), tức khoảng 2,4 lần; file to hơn (9,5 so với 5,4 MB) nhưng nội dung nhiễu không đại diện cho kích thước thật.
Chưa làm: AV1; chọn codec/CRF cho `.webm` từ dòng lệnh; test fallback OpenCV cho `.webm` tự bỏ qua nếu bản OpenCV không ghi được VP9 vào WebM.

### 2. Rò shared memory khi ffmpeg lỗi: đã sửa

Nguyên nhân: trong `finally`, ffmpeg thoát mã ≠ 0 thì `raise RuntimeError` chạy **trước** khi unlink hai vùng nhớ; `proc.stdin.close()` trên pipe đã vỡ (ffmpeg chết) cũng ném `BrokenPipeError` và nhảy ra khỏi `finally`.
Ngoài ra ffmpeg, vùng nhớ và pool được tạo *trước* `try`, nên lỗi lúc dựng cũng rò (hoặc để ffmpeg chạy mồ côi).
Sửa: mọi tài nguyên tạo bên trong `try`; `finally` đóng ffmpeg (`_finish_ffmpeg`: nuốt `BrokenPipeError`, đọc stderr, ném lỗi bằng lời của ffmpeg) rồi **luôn** unlink bằng `_release_shm` (khối `finally` lồng nhau);
pool đóng với `cancel_futures=True` (frame không ai đọc thì bỏ, không làm nốt). Nếu run đang hỏng vì lý do khác (lỗi worker, Ctrl-C), lời phàn nàn của ffmpeg về luồng bị cắt không che lỗi gốc; chỉ khi pipe vỡ thì lỗi của ffmpeg mới là nguyên nhân.
Test (`tests/test_video_failure.py`, 6 test; ffmpeg giả là một tiến trình Python chết theo kịch bản): trên cây cũ 3 test hành vi fail (rò + `BrokenPipeError` trần), sau sửa xanh cả.
Chưa làm: file đầu ra dở dang vẫn nằm lại khi ffmpeg chết giữa chừng (ffmpeg `-y` đã ghi đè file cũ nên tool không xóa gì).

### 3. Bảng audio: mux thật cho cả bảng, và một lỗi do mình gây

`tests/test_video_containers.py`: ma trận **6 container × 12 codec nguồn** (aac, mp3, ac3, eac3, opus, vorbis, flac, alac, pcm_s16le, pcm_s24le, dts, truehd) = 72 ô, mux bằng đúng lệnh ffmpeg của tool, rồi
phát lại tới cuối không lỗi, kiểm codec video (vp9 cho webm, h264 cho phần còn lại), codec audio, và hash từng gói khi bảng bảo "copy". Thêm: nguồn không audio ở cả 6 container, webm đầu-cuối.

**Kết quả đầu tiên: 2 ô fail, do mình**: `.m4v` + MP3 và `.m4v` + E-AC-3. Bảng ở đợt "lặt vặt" coi `.m4v` như `.mp4`, nhưng ffmpeg ghi `.m4v` bằng muxer `ipod`, chỉ nhận AAC (và vài thứ khác) nên từ chối ("Could not find tag for codec").
Hậu quả: bản trước **gây lỗi** ở chỗ trước đây (luôn AAC) chạy được. Sửa: `.m4v` chỉ còn `aac` (ac3 vào `.m4v` ffmpeg 6.1.1 nhận được nhưng muxer không liệt kê chính thức, nên mình bỏ cho chắc, nó sẽ bị encode lại AAC).
Thêm một lớp bảo vệ độc lập với bảng: trước khi hứa copy, tool hỏi chính ffmpeg sẽ dùng (`_can_stream_copy`: ghi thử mẫu 0,1 s vào đúng container); không được thì encode lại như cũ kèm ghi chú. Có test cố ý đưa lại bảng sai để chứng minh nó đỡ được.
70 ô còn lại qua ngay trên ffmpeg 6.1.1 (Ubuntu). Mình chỉ kiểm trên bản đó; trên bản ffmpeg khác bảng có thể sai ở ô nào đó, và lớp bảo vệ kia là để che chuyện này.
Thêm khoảng 35 s vào bộ test.

### 4. Python 3.10 / 3.11 / 3.13 và CI

Dựng bằng `uv` đúng như các job thông tin của CI (`requirements-dev.txt`, bản mới nhất lúc cài): Python 3.10.20 (OpenCV 5.1.0, numpy 2.2.6, Pillow 12.3.0), 3.11 (OpenCV 5.1.0.95, numpy 2.4.6), 3.13.18 (OpenCV 5.1, numpy 2.5.5, Pillow 13.0.0); cùng c2pa-python 0.37.10.
Kết quả bộ đầy đủ ở cuối file. **CI thật (GitHub Actions) vẫn chưa chạy**: không có đường chạy từ đây; chưa giả lập hệ điều hành runner. Job CI cài ffmpeg bằng apt; nếu bản đó khác 6.1.1 thì ma trận ở mục 3 chưa được kiểm trên bản ấy.

### 5. 5 test `test_tile_estimate_*` fail ở lần chạy đầu

Đã sửa từ trước (bộ đầy đủ xanh ở mọi môi trường). Bài học là về cách làm: test nhắm riêng vào phần vừa đổi không chạm test ở nơi khác, nên sau thay đổi lớn mình chạy bộ đầy đủ; đợt này nó lại bắt được mục 3 và 6 mà test nhắm riêng không thấy.

### 6. Phát hiện thêm: đọc payload văn bản tự do bị ghi đè bằng ID bịa (có sẵn từ mục 7, đã sửa)

Lần chạy đầy đủ trên OpenCV 4.9 có 1 fail ở `test_wmapp.py::test_spread_spectrum_mark_round_trips_with_the_generated_key` (lần trước pass). Khoá của test là ngẫu nhiên, nên mình lặp lại phần thân test:
**5 trong 300 lần** (3/150 trên OpenCV 4.9, 2/150 trên 4.14) đọc ảnh sạch bằng đúng khoá trả về một ID 10 ký tự dạng `VRPTRVVTTP` thay vì "@me" (khoảng 1,7%, cả OpenCV 4.9 lẫn 4.14). Không phải lỗi test mà là lỗi thật: `--ss-seed` đọc thường ra "@me" đúng, nhưng vì "@me" không phải ID nên bước tìm lệch lưới (crop) vẫn chạy,
và trong hàng trăm nghìn giả thuyết (stride, phase) trên một payload lặp lại, thỉnh thoảng một giả thuyết ghép ra một ID hợp lệ (đúng chữ kiểm tra), rồi ID đó thắng "@me". Ảnh không có mark thì không bị: 0/200 khoá ngẫu nhiên. Đường đọc bằng ledger chỉ nhận ID nên không bị.

Sửa: khi bước đọc thường đã ra một văn bản không phải ID, ID của bước tìm crop phải "xứng đáng" mới được thay: năng lượng tương quan tại (chiều lật, lệch lưới) nó đọc ra phải **không thấp hơn** mức mạnh nhất mà bản không lật đạt ở mọi lệch lưới
(`resync.grid_shift_scores`). Crop/lật thật thì mark nằm đúng chỗ ID được đọc nên qua; ID bịa nằm ở chỗ không có mark nên bị loại.
Đo sau sửa: 0/600 lỗi (so với ~1,7%). Test: `test_resync.py` thêm 3 test (6 ca): bốn khoá ghi lại được cho ra đúng ID bịa trên cây cũ (đỏ) và đúng "@me" trên cây mới; năng lượng đạt đỉnh ở đúng nơi lưới bắt đầu; crop thật vẫn thắng văn bản rác.
91 test resync cũ và mới pass, kể cả các ca ghi lại mà kết quả đọc thường là rác.
Giới hạn: (1) ID bịa đọc ra đúng ở (không lật, lệch (0,0)) vẫn lọt, chưa gặp trong 600 lần đo; (2) với ảnh bị nén rất nặng, nếu lệch lưới thật không phải đỉnh mạnh nhất của bản không lật thì ID đúng của bản crop bị bỏ, chưa đo ở quy mô lớn (chỉ các ca ghi lại sẵn); (3) chỉ chạm đường `--ss-seed`.

### Kết quả test của đợt này (bộ đầy đủ, một lần chạy mỗi môi trường, bản cuối)

| môi trường | kết quả |
|---|---|
| Python 3.12 + đúng `requirements-lock.txt` (OpenCV 4.14.0.94, numpy 2.5.4, Pillow 13.0.0, c2pa-python 0.37.10): job bắt buộc của CI | 1123 passed, 1 skipped, 0 failed |
| Python 3.10.20 + `requirements-dev.txt` (OpenCV 5.1.0, numpy 2.2.6, Pillow 12.3.0): lần đầu thử 3.10 | 1122 passed, 2 skipped, 0 failed |
| Python 3.11 + `requirements-dev.txt` (OpenCV 5.1.0.95, numpy 2.4.6, Pillow 13.0.0) | 1122 passed, 2 skipped, 0 failed |
| Python 3.13.18 + `requirements-dev.txt` (OpenCV 5.1, numpy 2.5.5, Pillow 13.0.0) | 1122 passed, 2 skipped, 0 failed |
| Python 3.12 + OpenCV 4.9.0.80 + numpy 1.26.4 (sàn của `requirements.txt`) | 1123 passed, 1 skipped, 0 failed |
| Python 3.13 hệ thống, OpenCV 4.14.0 (không c2pa-python/playwright) | 1113 passed, 13 skipped, 0 failed |

Lần chạy đầy đủ đầu của đợt này (trước bản vá mục 6) có đúng 1 fail ở OpenCV 4.9 (mục 6); các môi trường còn lại hôm đó xanh. Sau bản vá cả sáu môi trường chạy lại từ đầu và xanh.
Bản đóng gói chỉ khác cây đã chạy ở một dòng chú thích trong `extraction.py` và các file ghi chú.
Chưa chạy: CI thật (GitHub Actions), test Node của `web/index.html` (không đổi), ffmpeg khác bản 6.1.1.
