# Khảo sát 2: tái gia nhập cùng GO R1

Ngày đo 2026-12-02. R1 làm GO, R2 làm Client; 5200 MHz, 24 dBm. Mỗi lượt tạo nhóm persistent và kiểm tra UDP ban đầu, ngắt nhóm rồi yêu cầu `P2P_INVITE` về chính R1. Log mỗi phía, `measurements.csv` và `collection.json` nằm trong từng thư mục run.

| Run ID | Gia nhập ban đầu R2 | Invitation tái gia nhập | Kết quả |
|---|---:|---|---|
| `tb4-pr-r1r2-20261202-084804` | JOIN_REQUESTED→GROUP_STARTED 16,098 s; bắt đầu→UDP ổn định 26,548 s | R2 gửi sau 2,049 s; supplicant trả `FAIL` | Không tái gia nhập |
| `tb4-pr-r1r2-20261202-085424` | JOIN_REQUESTED→GROUP_STARTED 26,530 s; bắt đầu→UDP ổn định 32,389 s | R2 gửi sau 2,011 s; lệnh được chấp nhận nhưng hai phía không dựng lại nhóm trong timeout 55 s | Không tái gia nhập |

**0/2 lượt** có nhóm/IP/UDP sau invitation. Không dùng hai lượt này để gán thời gian tái gia nhập thành công cho ns-3. Cần phân tích supplicant chi tiết và thử đường PBC dự phòng riêng; `P2P_INVITE` được chấp nhận ở control interface chưa phải bằng chứng kết nối.

R1 có `restore_verified=true` ở cả hai lượt; R2 lượt đầu cũng true. Lượt thứ hai, kiểm tra tự động của R2 ghi `restore_verified=false` vì chưa xác nhận profile/IP trong cửa sổ kiểm tra. Sau đó kiểm tra SSH thấy `wlan0` đã kết nối đúng profile `netplan-wlan0-UET-Wifi-Office-Free 5Ghz` tại `10.11.57.172/20` và không còn marker WFD riêng. Giữ nguyên cờ gốc và ghi bổ sung kiểm tra sau, không sửa dữ liệu thô.
