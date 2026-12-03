# Hồ sơ WFD dùng lại giữa các lượt chạy — R1/R2

Thử nghiệm tĩnh, không di chuyển, sử dụng agent của project chính. R1 là GO,
R2 là Client; cả hai dùng cùng radio WFD tại 5200 MHz. Chế độ thử bật
`cross_run_profile_enabled` và lưu cấu hình `wpa_supplicant` riêng theo cặp
robot/GO ở `/home/ubuntu/DPGR_TB4/state/profiles/` trên mỗi robot. File có
quyền `0600`, thư mục có quyền `0700`; khóa nhóm không được kéo về máy chủ.
Mỗi lần chạy vẫn có `run_id` và nhật ký độc lập.

| Lượt | Gia nhập R2 | R2: request → nhóm | GO mở PBC | Invitation thành công | GO nhận STATUS từ R2 | Khôi phục quản trị |
|---|---|---:|---:|---:|---:|---|
| `crossrun-r1r2-first-20261202a` | PBC tạo hồ sơ lần đầu | 26,16 s | 2 lần | 0 | 21 | R1/R2 đạt |
| `crossrun-r1r2-second-20261202a` | Nạp hồ sơ; persistent invitation | 12,07 s | 2 lần, theo cấu hình cũ | 1 | 26 | R1/R2 đạt |
| `crossrun-r1r2-no-pbc-20261202b` | Nạp hồ sơ; persistent invitation | 12,09 s | **0 lần** | **1** (`status=0`) | 26 | R1/R2 đạt |

Ở lượt thứ ba, R1 ghi `WFD_CROSS_RUN_PBC_DISABLED`, không ghi
`WFD_WPS_PBC_ARMED`; R2 ghi `WFD_CROSS_RUN_INVITE_REQUESTED`, nhận kết quả
`status=0`, rồi ghi `WFD_GROUP_STARTED`. Không có fallback PBC. Các log đã
thu về và kiểm SHA-256; bản tổng hợp máy đọc được nằm tại
`cross_run_audit.json`. Thời gian trong bảng chỉ tính từ lệnh gia nhập của R2
đến sự kiện nhóm bắt đầu trên chính R2, không gồm thời gian khởi động dịch vụ,
khám phá GO hay dữ liệu ảnh.

Trong `config/runtime.yaml`, chế độ lưu qua các lượt **mặc định tắt**. Lượt
đầu với GO mới vẫn cần PBC để tạo hồ sơ; lượt sau chỉ dùng invitation nếu cả
hai bên còn hồ sơ tương ứng. Khi hồ sơ bị xóa/thay đổi, cần ghép lại lần đầu.
Không suy rộng ba lượt này thành phân bố độ trễ hoặc độ tin cậy; chưa thử
đổi vai GO, nhiều Client, GO khác hay mất điện giữa lúc lưu hồ sơ.
