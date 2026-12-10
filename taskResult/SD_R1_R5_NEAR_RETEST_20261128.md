# Thử lại SD GO–GO khi R1 và R5 đặt cạnh nhau (28/11/2026)

Người vận hành xác nhận R1 và R5 đã ở cạnh nhau. Thử tại vị trí đó, không điều khiển di chuyển, chỉ hai robot này. Giữ đường SD chính (`sd_short_hello_ack=false`, `sd_mirror_response=false`), 5200 MHz, TX 24 dBm theo runtime, `sd_find_period_s=15`, `sd_timeout_s=35`. Mỗi lượt đặt watchdog khôi phục trước khi khởi động. Mã và runtime được kiểm hash trên cả hai robot. Log hai phía đã kéo về và kiểm SHA-256 tại `runs/sd_r1r5_near_20261128/`.

| Lượt | Cách khởi tạo | R1→R5: khớp / yêu cầu | R5→R1: khớp / yêu cầu | Nhận xét |
|---|---|---:|---:|---|
| `sd-r1r5-near-a-20261128` | Cả hai GO cùng hỏi, 150 s | 4/5 (4/4 đã kết thúc) | 0/4 (0/3 đã kết thúc) | R1→R5 tốt; chiều ngược vẫn hỏng |
| `sd-r1r5-near-r5only-20261128` | Chỉ R5 hỏi, R1 đáp, 150 s | Không phát | 0/4 (0/3 đã kết thúc) | Không phải do hai GO đồng thời gửi GO_HELLO |
| `sd-r1r5-near-debug-20261128` | Chỉ R5 hỏi, log supplicant, 90 s | Không phát | 0/2 (0/1 đã kết thúc) | R1 vẫn nhận yêu cầu; R5 không ghép được phản hồi |

Số mẫu bao gồm một yêu cầu còn pending ở cuối mỗi lượt. `f2-audit.json` của từng lượt ghi rõ số `timeout` và `censored_at_run_end`; không tính pending là thất bại. Toàn bộ ba lần thu log đủ hai phía, hash PASS; cả sáu bản ghi restore đều `passed=true`; SSH quản trị R1/R5 mở lại sau thử.

Trong lượt debug, `wpa_supplicant` của R1 ghi yêu cầu GAS đến từ R5, lệnh `P2P_SERV_DISC_RESP` trên 5200 MHz, và trạng thái TX của khung phản hồi có ACK vô tuyến. Điều này chứng minh R1 đã gửi khung tới lớp Wi-Fi, **không** chứng minh supplicant/ứng dụng R5 đã nhận và ghép payload GAS. Log R5 còn cho thấy có các lần thử khung Action trên 2462 MHz với TX ACK xen kẽ thất bại; cần phân tích chi tiết tương quan thời gian/kênh nếu muốn sửa ở tầng P2P. Không suy nguyên nhân duy nhất từ trace này.

**Kết luận:** đặt gần không đủ để đường SD hai chiều đạt cổng an toàn. Không bật split-SD, không giảm timeout để che mất gói, không cho phép MOVE chỉ từ request một chiều hay `SD_RESPONSE_SUBMITTED`. `MOVE_REQUEST` vẫn cần `MOVE_ACCEPT` đúng peer, transaction và thời hạn; thiếu phản hồi thì HOLD. T3.3 vẫn mở. Bước kỹ thuật kế tiếp, nếu tiếp tục sửa SD, là đối chiếu trace GAS hai phía theo timestamp cùng với tần số Action và thử một thay đổi vô tuyến tại một thời điểm; sau sửa phải lặp lại nhiều giao dịch hai chiều trên cùng bố trí. Cũng cần thử riêng MOVE_REQUEST/MOVE_ACCEPT vì các lượt này chỉ đo GO_HELLO.
