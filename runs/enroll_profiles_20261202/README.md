# Hồ sơ WFD giữa năm robot — 2026-12-02

Mỗi robot lần lượt làm GO ở 5200 MHz. Bốn robot còn lại gia nhập tuần tự; riêng lượt GO R3 ban đầu chỉ có R1, R4, R5 vì R2 cần khởi động lại. Sau đó R2 đã gia nhập GO R3 trong lượt bổ sung `enroll-r3r2-20261202a`.

| GO | Lượt | Client đã gia nhập trong log GO | Hồ sơ Client đã lưu |
|---|---|---:|---:|
| R1 | `enroll-r1-20261202a` | 4 | 4/4 |
| R2 | `enroll-r2-20261202a` | 4 | 4/4 |
| R3 | `enroll-r3-20261202a` và `enroll-r3r2-20261202a` | 3 + 1 | 4/4 |
| R4 | `enroll-r4-20261202a` | 4 | 4/4 |
| R5 | `enroll-r5-20261202a` | 4 | 4/4 |

`final_matrix_audit.json` xác nhận 25/25 tệp hồ sơ, mỗi tệp có đúng một network block và quyền `0600`; cả năm robot đã trở lại địa chỉ Wi-Fi quản trị, không còn phiên private WFD. Hồ sơ nằm **chỉ trên từng robot** tại `/home/ubuntu/DPGR_TB4/state/profiles/Rx-Ry.conf` (Rx là robot sở hữu tệp, Ry là GO); tệp này chứa thông tin kết nối nên không sao chép vào máy chủ hay log.

Log từng lượt được thu về thư mục mang tên lượt, kèm `audit.json`. Tất cả 26 bộ log robot đều đối chiếu hash thành công. Một số biên bản hẹn giờ khôi phục *dự phòng* trong lượt nhiều Client ghi `passed=false` vì hẹn giờ cũ chạy trước khi Client cuối kết thúc và chụp trạng thái NetworkManager giữa lúc đang hồi phục. Các biên bản gốc được giữ nguyên; kiểm tra cuối `final_matrix_audit.json` xác nhận quản trị đã trở lại trên cả năm máy. Thời điểm hẹn giờ dự phòng trong `tools/main_rejoin_trial.py` đã được sửa để nằm sau lượt Client cuối.

`config/runtime.yaml` đã bật nạp/lưu hồ sơ giữa các lượt. GO vẫn mở PBC để Pi5 (trạm quan sát) hoặc một Client mới không có hồ sơ có thể gia nhập theo cách thông thường. Pi5 không tham gia ma trận hồ sơ này. Hồ sơ giúp bỏ bước ghép PBC khi hai robot đã có hồ sơ tương ứng, nhưng **không bỏ thời gian dò tìm và association**. Lượt R1–R2 trước đây đo được 26,16 s ở lần PBC đầu và 12,09 s khi dùng invitation không PBC; đó là số đo của một cặp, không phải bảo đảm thời gian cho mọi cặp.
