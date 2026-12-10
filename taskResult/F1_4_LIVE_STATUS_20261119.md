# F1.4: phép thử R1/R5 ngày 2026-11-19

**Cập nhật 2026-11-20:** Kết luận chưa join dưới đây chỉ áp dụng các lượt shared-supplicant cũ. Sau khi chạy lại mã Pi và đưa chuỗi private-supplicant vào Agent, lượt `f1-private-20261120d` đã đạt WFD/IP/STATUS hai đầu trên R1–R5; xem `F1_4_PRIVATE_WFD_RESULT_20261120.md`. F1.4 toàn phần còn mở vì chưa truyền frame ảnh.

Đối chiếu chi tiết với đường Pi đã đạt và phân tích DDS/camera: `F1_4_PI_TB4_DIAGNOSIS_20261119.md`.

Chỉ R1 (`10.11.57.171`) và R5 (`10.11.57.175`) tham gia phép thử này; không chạy WFD trên R2/R3. Mọi mã, cấu hình, log và bằng chứng phía robot nằm trong `~/DPGR_TB4/`. Cấu hình thử đặt R1 là GO, R5 là Client của R1 và chỉ R5 sinh nhu cầu ảnh gửi R1. Không sửa `config/robots.yaml` chính.

## Bằng chứng đạt

- Cơ chế khôi phục mạng quản trị độc lập SSH của R5 đã được kích hoạt sau khi chủ động ngắt `wlan0`: trở lại đúng UUID và IP `.175`, `nmcli connection up` trả 0. R1 đã đạt phép thử tương tự ở lượt trước. Xem `evidence/f1_4_watchdog_r5_20261119/check-R5.json` và `evidence/f1_4_watchdog_20261119/check-R1.json`.
- Mã nguồn chuyển tới R1/R5 và `colcon build` trả 0. Lượt đầu `f1-wfd-20261119a` phát hiện bản cài Python cũ dưới `~/DPGR_TB4/install`; đã xóa riêng `build/dpgr_tb4`, `install/dpgr_tb4`, xây lại và kiểm chuỗi mã mới trong bản cài ở cả hai robot.
- Lượt `f1-wfd-20261119b`: R1 nhận sự kiện `WFD_GROUP_STARTED` vai GO trên `p2p-wlan0-0`; R5 chạy dò và sinh nhu cầu R5→R1. Lượt `f1-wfd-20261119c` với dò đầy đủ mọi kênh vẫn không phát hiện GO. Log hai đầu của cả ba lượt đã thu về, kiểm SHA-256 so với file trên robot: `evidence/f1_4_r1r5_collected_20261119/`.
- Hai timer khôi phục của lượt `b` đã chạy và quản trị trở lại đúng IP `.171/.175`. Giao diện GO thử còn sót ở R1 đã được xóa thủ công bằng `iw dev p2p-wlan0-0 del`, kiểm tra không còn. Bộ restore đã được sửa để kiểm và xóa giao diện P2P mới khi lệnh supplicant không xóa được; ở lượt `c`, hai file `*.restore.json` đều báo `passed=true`, không còn giao diện P2P mới.

## Chưa đạt F1.4

R5 không phát hiện R1, không join; R1 tạo giao diện GO nhưng không có IPv4 trên đó. Không có `GROUP_OBSERVED`, socket WFD, `IMAGE_RX_VERIFIED` hay `APP_ACK`. Vì thế **F1.4 và Gate F1 vẫn mở**. Không được dùng việc R1 tạo GO hoặc việc camera sinh nhu cầu để khẳng định truyền ảnh đã thành công.

Quan sát `iw dev` sau lượt `b` cho thấy R1 được yêu cầu tạo GO ở 2412 MHz nhưng giao diện thực tế ở channel 40/5200 MHz, trùng AP quản trị 5 GHz. Mã Client cũ dùng `P2P_FIND type=social`; đổi sang `P2P_FIND` đầy đủ trong lượt `c` vẫn không đủ. Việc thiếu địa chỉ WFD trên GO là chướng ngại độc lập. R1 trong lượt `b` báo pin khoảng 22%, nên cần bảo đảm nguồn trước lượt chạy tiếp.

**Quyết định kiến trúc theo kết quả Pi đã đo:** không coi việc thay lệnh scan là hoàn tất. Bộ thử Pi thành công đã nhường quyền `wlan0` khỏi NetworkManager, dừng shared supplicant, dùng private `wpa_supplicant`, tạo GO rồi `WPS_PBC`, cho Client dò/join, cấp địa chỉ tĩnh hoặc DHCP trên giao diện nhóm, cuối cùng khôi phục Wi-Fi quản trị bằng timer độc lập. Mã TB4 hiện đang dùng shared supplicant, chưa `WPS_PBC` và chưa cấp IP; phải chuyển sang đúng chuỗi Pi này trước lượt ảnh tiếp theo. Các bước chỉ được tạo file phiên chạy trong `~/DPGR_TB4/` trên robot; thay đổi dịch vụ hệ thống là tạm thời và timer phải phục hồi. Tham chiếu mã Pi: `turtlebot4ComVerify/turtlebot4ComVerify/session.py` và `network.py`.

`rclpy.shutdown()` khi tiến trình dừng do hết thời lượng đã gây traceback mặc dù agent ghi `AGENT_STOPPED`. Đã sửa chỉ gọi shutdown khi context còn hoạt động; chưa tái chạy phần sửa này trên robot.

## Bước tiếp theo

1. Port đúng chuỗi quản lý radio riêng của Pi sang DPGR TB4, kèm preflight/restore độc lập và `WPS_PBC` trên GO. Giữ nguyên phương thức cấp địa chỉ tĩnh/DHCP đã đo trên Pi; không dùng IP quản trị để thay đường WFD.
2. Với nguồn ổn định trên cặp R1/R5 hoặc R4/R5, xác nhận `GO_DISCOVERED`, `WFD_GROUP_STARTED` hai đầu và `IP_READY` của giao diện nhóm. Nếu không đạt, thu sự kiện supplicant chi tiết và dừng trước phép thử ảnh.
3. Chạy agent để đo `IMAGE_TX → IMAGE_RX_VERIFIED → APP_ACK` cùng `job_id`/SHA-256, thu log hai đầu và mới đánh dấu F1.4.
