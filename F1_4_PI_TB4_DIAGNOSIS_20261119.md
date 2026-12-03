# Đối chiếu đường WFD đã đạt trên Pi với R1/R5

## Kết luận từ mã và log

Đường radio của DPGR TB4 **chưa giống** bộ `turtlebot4ComVerify` đã đạt trên Pi. Lỗi lượt R1/R5 xảy ra trước khi Client bắt đầu `P2P_CONNECT`; không có cơ sở gán lỗi tìm GO cho việc R1 dùng Fast DDS còn R5 dùng Cyclone DDS. R5 đồng thời không nhận được frame camera trong phép thử ROS độc lập; đây là lỗi nguồn ảnh riêng, chưa thể dùng để giải thích việc không có kết nối P2P.

| Giai đoạn | Pi đã đạt | DPGR TB4 tại lượt `f1-wfd-20261119b/c` | Hệ quả |
| --- | --- | --- | --- |
| Quyền sở hữu radio | `nmcli` nhường `wlan0` và `p2p-dev-wlan0`, dừng shared `wpa_supplicant`, chạy private `wpa_supplicant` bằng root | Agent ubuntu ra lệnh vào shared supplicant trong khi NetworkManager vẫn giữ AP quản trị 5 GHz | Hai cấu hình radio khác nhau; không thể lấy kết quả Pi để giả định hành vi đồng kênh trên robot |
| Tạo GO | `P2P_GROUP_ADD freq=2412`; log Pi xác nhận GO thực ở 2412 MHz | Yêu cầu 2412; quan sát `iw dev` sau lượt `b` cho thấy GO ở 5200 MHz, cùng kênh AP quản trị | Khác kênh hoạt động thực; nguyên nhân khả dĩ là ràng buộc concurrency với AP quản trị, chưa được đo tách riêng |
| Mở cửa gia nhập | GO gọi `WPS_PBC` trên control socket của giao diện nhóm | Chưa gọi `WPS_PBC` | Kể cả khi Client nhìn thấy GO, lệnh `P2P_CONNECT ... pbc join` chưa có cửa WPS được chuẩn bị như Pi |
| Dò và join | Client `P2P_FIND` đầy đủ, lọc tên/GO capability, `P2P_CONNECT ... pbc join` (hoặc `persistent join` ở các block tái kết nối) | Lượt `b` dò social; lượt `c` đã dò đầy đủ. Không ghi nhận `GO_DISCOVERED` hoặc `WFD_INITIAL_JOIN_REQUESTED` | Điểm dừng chứng minh được là trước lệnh join. Log cũ không lưu sự kiện `P2P-DEVICE-FOUND` bị lọc, nên chưa phân biệt được không thu được khung RF với có thu nhưng không khớp tên/capability |
| Địa chỉ và đường dữ liệu | GO đặt `10.77.1.1/24`, chạy `dnsmasq`; Client dùng `udhcpc` hoặc cấu hình tĩnh; sau đó `IP_READY` và UDP ACK | Giao diện GO có mặt nhưng không được cấp IPv4; agent chờ IP mới mở TCP socket | Giả sử join được, đường ảnh vẫn chưa thể chạy |
| Khôi phục | Timer độc lập dọn phiên private rồi trả NetworkManager/shared supplicant và profile cũ | Timer thử R1/R5 đã khôi phục đúng IP, lượt `c` dọn P2P mới | Phần an toàn quản trị đã được kiểm, còn chuỗi radio/IP chính cần port từ Pi |

Minh chứng Pi: `turtlebot4ComVerify/p2/evidence/f2-pi4-client-strict-001/pi-client/summary.json` đạt cả lượt cold WPS + DHCP (15,14 s) và lượt cache-miss WPS (12,03 s). Block `p2-0611-smoke-01` ghi `SHARED_SUPPLICANT_STOPPED → PRIVATE_SUPPLICANT_READY → WPS_PBC_ARMED → GROUP_STARTED → IP_READY`, GO đúng 2412 MHz. Mã chính nằm ở `turtlebot4ComVerify/turtlebot4ComVerify/session.py`, `f2_runner.py`, `network.py`.

Minh chứng robot: `evidence/f1_4_r1r5_collected_20261119/f1-wfd-20261119b/` và `...c/` có log hai đầu đã kiểm SHA-256. R1 chỉ đến `WFD_GROUP_STARTED`; R5 chỉ đến `WFD_INITIAL_FIND_STARTED`, không có join. Timer lượt `c` khôi phục cả hai quản trị và không để lại giao diện P2P mới. Cấu hình R1 Fast DDS/domain 32 và R5 Cyclone DDS/domain 0 nằm trong `config/robots.yaml`; `RadioOwner` giao tiếp qua control socket `wpa_supplicant`, còn ảnh chạy TCP ràng buộc WFD. Hai đường này không sử dụng DDS liên robot.

Phép kiểm tra camera R5 **khi radio đã dừng** thấy environment `rmw_cyclonedds_cpp`, `ROS_DOMAIN_ID=0`, graph có `/robot5/oakd/rgb/preview/image_raw` với một publisher `zenoh_bridge_ros2dds`, nhưng không nhận frame trong 10 s: `evidence/f1_4_r5_camera_recheck_20261119/10.11.57.175.json`. Đây là nguyên nhân trực tiếp của `JOB_REJECTED TimeoutError` trong lượt ảnh. Cần kiểm camera/bridge và timestamp tại R5 riêng; không dùng sự cố này để suy ra nguyên nhân dò GO.

`tools/f1_4_agent_worker.py` trước đó chỉ nạp `/etc/turtlebot4/setup.bash`; đã sửa để đặt tường minh `RMW_IMPLEMENTATION`/`ROS_DOMAIN_ID` từ manifest từng robot cho lượt thử sau. Phép kiểm R5 cho thấy environment hiện tại đúng với hàng R5, nên đây là biện pháp chống sai lệch về sau, **không phải bằng chứng rằng lệch DDS giữa R1/R5 gây lỗi WFD**.

## Trình tự sửa và xác minh

1. Port đường private supplicant đã kiểm trên Pi vào project TB4: nhường quyền radio tạm thời, chạy phiên riêng, khôi phục qua timer độc lập; toàn bộ file phiên dưới `~/DPGR_TB4/`.
2. Giữ trình tự Pi: GO tạo nhóm ở kênh xác nhận thực, mở `WPS_PBC`; Client dò đầy đủ, xác nhận tên/GO capability, join. Ghi sự kiện `P2P-DEVICE-FOUND` đã lọc và tần số nhóm để biết chính xác nơi dừng. Đã thêm hai trường log này vào `dpgr_tb4/radio.py`, chưa chạy lại phần log mới trên robot.
3. Dùng đúng cơ chế địa chỉ Pi (DHCP hoặc địa chỉ tĩnh theo block), kiểm `IP_READY` ở cả hai giao diện WFD, rồi mới chạy ảnh và APP_ACK.
4. Kiểm camera R5 độc lập cho đến khi có frame tươi trước khi lấy số liệu ảnh. Sự khác DDS giữa **hai robot** không cần đồng nhất cho đường WFD; cấu hình DDS của **mỗi robot với camera ROS cục bộ** phải đúng.

Không kết luận lỗi do phần cứng TurtleBot 4 từ các log hiện có: Pi và robot khác nhau về quyền sở hữu `wlan0`, supplicant, kênh thực, WPS và IP; các yếu tố này chưa được giữ giống nhau trong một thử nghiệm đối chứng.
