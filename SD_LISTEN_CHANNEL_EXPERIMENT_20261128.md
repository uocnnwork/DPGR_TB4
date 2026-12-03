# Thử đồng bộ kênh Listen P2P cho SD GO–GO trên R1/R5

## Động cơ

Ở bố trí R1/R5 cạnh nhau, đường SD mặc định từng đạt R1→R5 4/4 giao dịch đã kết thúc nhưng R5→R1 0/3. Trace `wpa_supplicant` cho thấy Action frame có lúc được thử trên 2462 MHz trong khi nhóm GO hoạt động ở 5200 MHz. Tham số `P2P_FIND freq=5200` chỉ ưu tiên tần số quét đầu và không khóa kênh Listen trong toàn bộ quá trình tìm kiếm ([mô tả `p2p_find`](https://w1.fi/wpa_supplicant/devel/p2p_8h.html)). Vì vậy thử ép cùng kênh Listen cho hai GO trong phiên `wpa_supplicant` riêng của project; nhóm WFD vẫn hoạt động ở 5200 MHz. [Tài liệu wpa_supplicant](https://android.googlesource.com/platform/external/wpa_supplicant_8/+/master/wpa_supplicant/README-P2P) lưu ý đổi Listen channel chỉ phù hợp thử nghiệm và có thể gây lỗi giao thức.

## Cách thử

Chỉ dùng R1 và R5, không di chuyển. Mã thêm tùy chọn `experimental_p2p_listen_channel` trong `dpgr_tb4/private_wfd.py`, không có trong `config/runtime.yaml` mặc định. `tools/f2_1_trial.py` thêm `--listen-channel`; mọi lượt dùng 5200 MHz GO, TX 24 dBm, SD timeout 35 s, FIND mỗi 15 s, thời gian 150 s. Hai robot kiểm mã và runtime bằng SHA-256, đặt watchdog độc lập trước khi chạy, thu log hai phía và kiểm hash sau khi tự khôi phục quản trị.

| Cấu hình thử | R1→R5: khớp / giao dịch đã kết thúc | R5→R1: khớp / giao dịch đã kết thúc | Kết quả |
|---|---:|---:|---|
| Listen 40, lớp 115 (5200 MHz) | 0 yêu cầu | 0 yêu cầu | Hai GO tạo nhóm nhưng không khám phá được nhau; loại bỏ phương án |
| Listen 11, lớp 81 (2462 MHz), lượt A, debug bật | 3/5 | 2/4 | Có giao dịch hai chiều, nhưng mất 4/9 |
| Listen 11, lượt B, debug tắt | 0/3 | 3/4 | Đổi chiều tốt; mất 4/7 |
| Listen 11, lượt C, debug bật, cùng hash runtime với A | 1/3 | 2/4 | Có giao dịch hai chiều; mất 4/7 |

Các mẫu pending khi hết run không nằm trong mẫu số. RTT trung vị của các phản hồi khớp ở lượt A: 11,56 s (R1→R5), 15,77 s (R5→R1); lượt C: 11,61 s và 15,86 s. Audit chi tiết, manifest, log và kết quả restore ở `runs/sd_r1r5_listen5200_20261128/` và `runs/sd_r1r5_listen11_20261128/`. Tất cả các lượt thu file hai phía khớp SHA-256; R1/R5 khôi phục quản trị PASS sau mỗi lượt.

## Kết luận và quyết định

Ép Listen 11 tạo được phản hồi ứng dụng hai chiều ở hai lượt cùng cấu hình A/C, trong khi lượt GO mặc định ở gần có một chiều 0/3. Tuy nhiên số mẫu nhỏ, tỷ lệ mất cao, một lượt khác đảo chiều và tác động riêng của ghi log chưa xác định. Chưa có bằng chứng rằng xác suất thành công của quyết định MOVE đạt mức an toàn, và các lượt này chỉ đo GO_HELLO chứ chưa đo MOVE_REQUEST/MOVE_ACCEPT.

Giữ `experimental_p2p_listen_channel` **không bật mặc định**. Không dùng khám phá peer, ACK vô tuyến hay `SD_RESPONSE_SUBMITTED` để suy ra GO đích đã chấp nhận chuyển cụm. Nếu tiếp tục cải thiện, nên thử retry SD có giới hạn và idempotency trên GO_HELLO trước, rồi kiểm MOVE_REQUEST/MOVE_ACCEPT theo cả hai chiều với nhiều run. Không rút timeout tùy ý vì RTT khớp còn 11–16 s. Chỉ bật cấu hình cho mạng chính sau khi tỷ lệ giao dịch hoàn tất đạt tiêu chí định trước trên bố trí năm robot.
