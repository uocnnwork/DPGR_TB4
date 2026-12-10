# Khảo sát tối ưu SD GO–GO trên R1–R5 (28/11/2026)

## Mục tiêu và điều kiện

Kiểm tra liệu đường phản hồi SD rút gọn có cải thiện khả năng hoàn thành giao dịch GO–GO so với phản hồi GAS nguyên bản. Chỉ dùng R1 (`10.11.57.171`) và R5 (`10.11.57.175`); không di chuyển robot, không dùng R2/R3/R4. Mỗi lượt dài 120 s, hai GO cùng chạy ở 5200 MHz, `sd_find_period_s=15`, `sd_timeout_s=35`, cùng mã đã đối chiếu SHA-256. Cả hai được hẹn giờ tự khôi phục mạng quản trị trước khi chạy. Log trên hai phía được kéo về, so hash và phân tích bằng `tools/f2_audit.py`; dữ liệu gốc ở `runs/sd_r1r5_20261128/`.

`SD_RESPONSE_SUBMITTED` chỉ chứng minh lệnh được đưa cho supplicant. Tiêu chí thành công ở đây là `SD_RESPONSE_MATCHED`: phía hỏi nhận được phản hồi đúng peer và đúng mã giao dịch trước khi timeout. Mẫu bị cắt ở cuối run không được tính thành công hay thất bại.

| Lượt | Đường SD | R1→R5 khớp / số yêu cầu | R5→R1 khớp / số yêu cầu | RTT trung vị của lượt khớp | Khôi phục mạng |
|---|---|---:|---:|---|---|
| `sd-r1r5-base-20261128` | GAS response đầy đủ, FIND trên `wlan0` | 2/3 | 0/3 | 24,39 s ở R1→R5 | PASS/PASS |
| `sd-r1r5-split-20261128` | GO_HELLO ACK ngắn + phản hồi ứng dụng qua SD request độc lập | 3/4 | 1/3 | 17,80 s / 17,49 s | PASS/PASS |
| `sd-r1r5-split-repeat-20261128` | Lặp lại split, cùng cấu hình | 0/3 | 3/4 | không có / 15,47 s | PASS/PASS |
| `sd-r1r5-p2pfind-20261128` | GAS đầy đủ, FIND trên `p2p-dev-wlan0` | 0/3 | 1/3 | không có / 21,26 s | PASS/PASS |

Số yêu cầu ở bảng gồm cả lượt còn pending khi kết thúc run; xem `f2-audit.json` từng lượt để biết `timeout` và `censored_at_run_end`. Bốn lượt quá nhỏ và chiều tốt đổi qua lại, nên **không thể kết luận split-SD cải thiện độ tin cậy hoặc RTT**. Chuyển FIND sang giao diện P2P cũng không giải quyết mất phản hồi. Nhận peer request chưa đủ: ở nhiều lần peer đã nhận yêu cầu nhưng bên hỏi vẫn không nhận được phản hồi khớp.

## Quyết định triển khai

Giữ `sd_short_hello_ack: false`, `sd_mirror_response: false` và FIND mặc định trong `config/runtime.yaml`. Biến thể split vẫn có trong mã dưới cờ thử nghiệm để đối chứng, nhưng không dùng nó như bằng chứng xác nhận GO đích hoặc cho phép robot rời cụm. Đối với `MOVE_REQUEST`, chỉ `MOVE_ACCEPT` khớp giao dịch và còn hiệu lực mới cho phép chuyển; thiếu phản hồi thì HOLD. Không suy thành công từ `SD_RESPONSE_SUBMITTED`, peer discovery, hoặc bản tin GO_HELLO một chiều.

Trong bố trí có hai GO xa nhau, cần đo lại với khoảng cách ngắn hơn hoặc vị trí GO thuận lợi hơn trước khi bật chuyển cụm phụ thuộc SD. Một đường SD đáng tin cậy phải được chứng minh bằng nhiều lượt giao dịch hai chiều ở đúng vị trí và công suất phát dự kiến. Tối ưu lưu lượng ở tầng thuật toán vẫn là dùng metadata cache và một cặp yêu cầu–phản hồi cho một quyết định, không thêm vòng kiểm tra SD thường lệ; giới hạn vô tuyến thực tế không được che bằng timeout ngắn hoặc ACK giả.

## Tái hiện và kiểm chứng

- Mã và runtime hai robot được kiểm hash ở file `prepare-*.json`; bản build được lưu trong `build.json`.
- Bốn thư mục `sd-r1r5-*/` chứa `events.jsonl`, `metrics.jsonl`, manifest, audit, restore và log worker của từng robot.
- `collection-audit.json` trong từng lượt xác nhận file log hai phía khớp SHA-256. Tất cả tám kết quả restore đều `passed=true`.
- `python3 -m unittest discover -s tests -q` cần được chạy lại sau bất kỳ sửa đổi nào đối với codec, ghép giao dịch hoặc state machine SD.

Kết quả này chỉ kiểm GO_HELLO hai GO đứng yên. Nó không xác nhận MOVE_REQUEST/MOVE_ACCEPT với client, thay đổi vai trò, hoặc hiệu năng khi năm robot cùng hoạt động.
