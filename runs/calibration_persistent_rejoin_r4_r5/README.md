# Khảo sát 2: rời nhóm rồi tái gia nhập **cùng GO** (R4–R5)

Ngày đo: 2026-12-02. R4 là GO, R5 là Client. Mỗi lượt dùng một supplicant riêng, tạo nhóm persistent bằng PBC, ngắt nhóm có chủ đích rồi thử tái gia nhập chính R4 bằng `P2P_INVITE`. Công suất đặt 24 dBm; bộ khôi phục tự động trả mạng quản trị sau lượt đo. Đây **không phải** khảo sát SD hay chuyển sang GO khác.

| Run ID | Kênh | Gia nhập đầu | Invitation / tái gia nhập | Kết luận |
|---|---:|---|---|---|
| `tb4-pr-r4r5-20261202-081727` | 5200 MHz | R5 không tìm thấy GO | Chưa tới pha này | Không có mẫu tái gia nhập |
| `tb4-pr-r4r5-20261202-082330` | 5200 MHz | UDP ban đầu thành công | Không gửi invitation vì không nhận sự kiện khám phá GO lần hai | Không có mẫu tái gia nhập |
| `tb4-pr-r4r5-20261202-083027` | 5200 MHz | UDP ban đầu thành công; R5 JOIN_REQUESTED→GROUP_STARTED 16,009 s | Invitation phát sau 2,011 s; `P2P-INVITATION-RESULT status=0`; R4 dựng lại nhóm persistent sau 32,172 s nhưng R5 `P2P-GROUP-FORMATION-FAILURE`, không có IP/dữ liệu | Không được tính là tái gia nhập thành công |
| `tb4-pr-r4r5-20261202-083653` | 2437 MHz | R5 không gia nhập trong timeout | Chưa tới pha này | Không chứng minh khác biệt tần số |

Tất cả các lượt có `restore_verified=true` ở cả R4 và R5. Log nguyên gốc, `collection.json` và `measurements.csv` nằm trong thư mục tương ứng với từng Run ID. Chỉ sử dụng các lượt này làm bằng chứng **lỗi/giới hạn**, không dùng để hiệu chuẩn thời gian tái gia nhập thành công trong ns-3.

Điểm cần sửa trước phép đo tiếp theo: sau invitation được chấp nhận, Client vẫn không hoàn tất hình thành nhóm. Cần thu log supplicant chi tiết ở hai phía và thử lại bằng cấu hình invitation của đường radio chính; sau khi có ít nhất một lượt truyền UDP sau tái gia nhập mới lấy khoảng `PERSISTENT_REJOIN_START`→`PERSISTENT_DATA_RESUMED`. Phép thử 2437 MHz đã lỗi từ pha đầu nên không thể quy lỗi 5200 MHz từ đối chứng đó.
