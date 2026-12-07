# Lượt DPGR năm robot `dpgr-full-20261205-c`

Ngày 2026-12-05. Năm robot tạo hai cụm ban đầu: R1–R3–R4 và R2–R5. Pi5 gia nhập cụm R2 sau khi các robot đã bắt đầu. Mỗi robot bắt đầu đồng hồ hoạt động 300 giây khi cụm ban đầu của chính nó đạt điều kiện liên kết WFD và STATUS. Công suất radio mặc định; vùng phủ giả lập 10 m; vận tốc cấu hình 0,1 m/s.

## Xác minh chạy và khôi phục

- Cả năm robot ghi `STARTUP_GROUPS_READY` và `RUN_DURATION_ELAPSED`, không có `STARTUP_GROUP_TIMEOUT`.
- Cụm R2–R5 bắt đầu lúc khoảng 03:17:27–28; R1–R3–R4 bắt đầu lúc khoảng 03:19:01–04. Khác biệt phản ánh các thời điểm gia nhập WFD, không phải thời lượng hoạt động khác nhau.
- Năm tiến trình DPGR kết thúc sạch. Log sao chép khớp checksum; xác minh khôi phục Wi‑Fi quản trị đạt trên cả năm robot. Pi5 đã được đưa khỏi WFD sau khi thu log.
- R3 hoàn thành một giao dịch `PROMOTE` thành GO. Điều này chứng minh nhánh đổi vai trò đã chạy trên phần cứng trong lượt này; không tự suy ra rằng toàn bộ topology sau đó tối ưu.

## Kết quả sơ bộ

| Thành phần | Kết quả |
|---|---:|
| Nhu cầu dữ liệu chính được tạo | 5 |
| Nhu cầu được đích nhận và kiểm tra đủ dữ liệu | 1 |
| Thời gian hoàn tất nhu cầu đã giao | 1,594 s |
| Ảnh quan sát Pi5 nhận | 4 (R2: 3; R5: 1) |
| Frame video Pi5 nhận | 0 (không có yêu cầu chọn live view trong lượt) |
| Goal Nav2 của R2 | 17 được chấp nhận; 5 thành công, 12 bị hủy |
| Goal Nav2 của R1/R3/R4/R5 | Mỗi robot có 1 lần bị từ chối; không có goal được chấp nhận |

Nhu cầu hoàn tất là R2→R5, tức truyền nội cụm. Bốn nhu cầu còn lại chưa tới đích khi thu log. Ba trong số đó hướng đến robot ở cụm khác theo cấu hình ban đầu; không thể dùng lượt này để khẳng định hiệu quả giao dữ liệu ngoại cụm.

## Giới hạn và sửa sau lượt

- Camera R1 có thiết bị USB và dịch vụ `start_camera` trả thành công nhưng không phát frame. R1 không tạo nhu cầu ảnh trong lượt này.
- Nav2 của R4 và R5 ghi “Action server is inactive. Rejecting the goal”; R1/R3 cũng có goal bị từ chối. Kiểm tra sau lượt xác nhận `planner_server` và `bt_navigator` của R1/R3/R4/R5 ở trạng thái `inactive [2]`, trong khi R2 ở `active [3]`. Nhật ký R1 cho thấy bộ quản lý vòng đời thất bại khi kích hoạt `planner_server` do biến đổi tọa độ `map` chưa sẵn sàng lúc khởi động. Khởi động lại dịch vụ Nav2 sau khi định vị sẵn sàng đã đưa cả năm robot về `active [3]` mà không cần chạy WFD.
- Mã lúc chạy đã đặt thời điểm thử waypoint kế tiếp sau tối đa 300 giây kể cả khi goal bị từ chối ngay. Sau khi đọc log, mã nguồn máy chủ được sửa để thử lại sau `rest_interval_s` khi bị từ chối hoặc lỗi gửi goal. Bản sửa này **chưa được kiểm chứng bằng lượt chạy phần cứng mới**.
- Một số trao đổi SD bị timeout và nhiều đề nghị nhu cầu ngoại cụm ở trạng thái HOLD; cần phân tích riêng log điều khiển và vị trí trước khi quy nguyên nhân cho thuật toán.
- Dịch vụ media trên Pi5 hoạt động và có bốn ảnh nhận được. Đường chuyển tiếp web trong lượt trỏ nhầm vào cổng `18088` trên Pi5, trong khi dịch vụ Pi5 nghe ở cổng `8088`. Đường chuyển tiếp đúng đã được kiểm tra sau lượt: trang chủ, `/status` và `/photos` đều trả HTTP 200 qua `127.0.0.1:18088` trên máy chủ. Không có thao tác chọn live view trong lượt nên chưa khảo sát FPS video.

Nguồn số liệu: `collection-audit.json`, `analysis.json`, `R1`–`R5`/`events.jsonl`, `pi5-media-events.jsonl`. Ảnh thống kê media: `observer-media.png`.
