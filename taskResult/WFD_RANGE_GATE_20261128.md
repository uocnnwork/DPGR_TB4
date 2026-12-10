# Giới hạn vùng liên kết WFD khoảng 5–6 m: kết quả kiểm tra

## Dữ liệu trực tiếp R1–R2

Hai TurtleBot 4 ở cùng phòng, cự ly do người vận hành ước lượng. Các lượt đều dùng 5200 MHz, radio tích hợp, và khôi phục mạng quản trị bằng bộ hẹn giờ độc lập. Log ở `runs/wfd_power_range/`.

| Run | Cự ly ước lượng | Công suất | RSSI liên kết R1 | Ping WFD |
|---|---:|---:|---:|---:|
| `wfd-low1-20261128-192527` | 5 m | 1 dBm | −68 dBm | 10/10 |
| `wfd-low1-20261128-193204` | 5 m | 0 dBm sau khi gia nhập ở 1 dBm | −68 dBm | 10/10 |
| `wfd-low1-20261128-194057` | 6 m | 0 dBm sau khi gia nhập ở 1 dBm | −71 dBm | 10/10 |
| `wfd-low1-20261128-194641` | 6 m | 1 dBm | −69 dBm | 10/10 |
| `wfd-low1-20261128-195302` | 5 m | 1 dBm | −76 đến −77 dBm khi giám sát | 10/10 ở mẫu sau |

Thử ngưỡng RSSI −69 dBm, 4/5 mẫu yếu thì rời cụm, đã **ngắt sai liên kết ở 5 m** trong run cuối. Do đó không có ngưỡng RSSI một chiều đủ tin cậy để tách 5 m với 6 m trong các mẫu này. Mức 0 dBm cũng không chặn được 6 m. Trường `P2P_PEER level` khi khám phá trước association bị timeout ở lượt đầu; giá trị −68 dBm chỉ xuất hiện khi khám phá lại sau association, nên không dùng để hiệu chuẩn chặn trước gia nhập.

## Cấu hình hiện hành

- `radio.tx_power_dbm: 1` là mức thấp đã chứng minh gia nhập và ping được ở cả hai mốc. Nó **không** tạo biên vật lý 6 m.
- `radio.link_min_rssi_dbm: null` tắt bộ ngắt theo RSSI. Mã vẫn hỗ trợ thử lại có cấu hình nhưng chưa dùng trong run chính.
- `relay.radio_range_m: 6` và `safety_margin_m: 0.5`: các quyết định chuyển/relay có vị trí tin cậy chỉ chấp nhận khoảng cách dự báo cộng bất định không quá 5,5 m. Đây là ngưỡng **thuật toán**, không phải bán kính sóng RF hay điều kiện áp dụng cho mọi liên kết WFD ban đầu.

Muốn thực sự cấm mọi kết nối ngoài 5–6 m, cần phát triển cổng admission theo khoảng cách giữa hai pose đã định vị và xử lý trường hợp GO chưa có tọa độ trước khi Client gia nhập. Không được mô tả cấu hình hiện tại như đã chứng minh biên kết nối vật lý.
