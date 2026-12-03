# Khảo sát 3: SD trực tiếp giữa hai GO R4 và R5

Ngày đo 2026-12-02. R4 và R5 cùng làm GO độc lập, không Client, không ảnh/di chuyển. Hai chiều đều chủ động gửi SD với bản tin điều khiển gọn hiện tại; 5200 MHz, công suất gốc, thời lượng 180 s/lượt, chu kỳ tìm 10 s, timeout 20 s. Mỗi lượt có log hai phía đã đối chiếu SHA-256, `f2-audit.json` và bản ghi khôi phục mạng quản trị.

| Run ID | Chiều | Hoàn tất/đã ngã ngũ | Timeout | Chưa ngã ngũ cuối lượt | RTT trung vị thành công |
|---|---|---:|---:|---:|---:|
| `sd-r4r5-cal-20261202a` | R4→R5 | 4/6 | 2 | 1 | 14,289 s |
| `sd-r4r5-cal-20261202a` | R5→R4 | 1/5 | 4 | 1 | 16,770 s |
| `sd-r4r5-cal-20261202b` | R4→R5 | 4/6 | 2 | 1 | 16,198 s |
| `sd-r4r5-cal-20261202b` | R5→R4 | 2/6 | 4 | 1 | 13,297 s |

Gộp hai lượt: R4→R5 có 8/12 giao dịch đã ngã ngũ thành công; R5→R4 có 3/11. Tổng 11/23 thành công, 12 timeout; thêm 4 giao dịch chưa ngã ngũ ở cuối lượt, không đưa vào mẫu số tỷ lệ đã ngã ngũ. Cả hai phía đều nhận được request, nhưng phản hồi khớp không ổn định. Hai mẫu RTT trung vị theo lượt không thay cho phân bố RTT của toàn bộ giao dịch; phân tích hiệu chuẩn cần lấy mẫu thô và mô hình hóa timeout/censoring riêng. Cả bốn bản khôi phục có `passed=true`; địa chỉ quản trị R4 `.174` và R5 `.175` được xác nhận sau mỗi lượt.
