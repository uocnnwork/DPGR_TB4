# Các kịch bản WFD

Lượt một cụm có R4 làm GO, R1/R2/R5 gửi ảnh qua WFD, R4 chuyển dữ liệu bằng
Ethernet tới Pi5 đang giữ Wi-Fi quản trị: [10_r4_wired_gallery.md](10_r4_wired_gallery.md).

Kịch bản một cụm gồm năm robot và hai Pi để gửi ảnh định kỳ, chọn live trên web:
[08_one_group_wired_observer.md](08_one_group_wired_observer.md). Xem cấu hình
không phát WFD bằng `./scenarios/08_one_group_wired_observer.sh`.

Lượt thực nghiệm năm robot di chuyển với hai cụm và Pi5 quan sát có mã nguồn/hướng dẫn riêng tại [06_full_dpgr.md](06_full_dpgr.md). Cấu hình đó hiện mới được kiểm thử tĩnh, chưa chạy trên phần cứng.

Lượt kiểm tra ngắn cùng cấu hình, chờ các cụm đầy đủ rồi mới di chuyển và sinh nhu cầu: [07_full_short.md](07_full_short.md).

Kịch bản xem live camera qua laptop tạm dừng. Ba kịch bản dưới đây vẫn tự khôi phục mạng quản trị.

Chạy trên **máy chủ** trong `/home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4`. Các robot ở gần nhau, cùng phòng, có nguồn ổn định; không cần map hoặc Nav2. Mặc định R3 là Client nguồn; có thể thêm `--source R5` để dùng R5 thay R3. Chỉ kịch bản 1 xoay Client nguồn tại chỗ. Robot nguồn phải có camera gắn và topic ảnh hoạt động. Mỗi lệnh hỏi một lần mật khẩu SSH/sudo của robot. Bộ chạy tự bật và kiểm frame camera của nguồn, triển khai/build bản mã trong `~/DPGR_TB4` của các robot tham gia, kiểm serial/IP/hash, tạo cấu hình riêng, hẹn watchdog khôi phục, chạy WFD, thu log và **chép mọi JPEG nguồn, JPEG nhận cùng ảnh custody của relay** về máy chủ. Không xóa ảnh trên robot. Nếu một cổng chuẩn bị thất bại, WFD không được khởi chạy.

| Kịch bản | Vai trò | Ảnh và hành vi phải thấy | Trần agent WFD |
|---|---|---|---:|
| 1 | R2=GO; R1,R3=Client | R3 gửi 3 frame khác nhau tới R1; sau ACK frame 1 và 2, R3 xoay tại chỗ rồi mới chụp frame kế tiếp; dữ liệu đi qua R2 | 240 s |
| 2 | R2=GO A, R1=GO B, R3=Client A | R3 chụp/gửi frame thứ nhất tới R2, sau ACK mới chụp frame thứ hai cho R1; hai GO thương lượng để R3 chuyển sang B rồi giao ảnh | 330 s |
| 3 | R2=GO A; R3=Client nguồn, R4=Client relay tại A; R1=GO B kiêm đích | R3 chụp ảnh, chuyển custody cho R4; R4 chuyển cụm sang B và giao ảnh cho R1 | 390 s |

Kịch bản 3 dùng `trial_force_case4` **chỉ trong smoke đứng yên**, vì vị trí/map thật không được dùng ở đây. Nó xác minh giao dịch relay đã thử trước, không phải số liệu đánh giá chính sách tự chọn relay. Mọi robot không tham gia kịch bản vẫn giữ nguyên mạng quản trị. Thời lượng trên là giới hạn tối đa của agent; nguồn và robot đích trong kịch bản 1/2 có thể dừng sau khi hoàn thành. Bản khôi phục độc lập được hẹn sau giới hạn, đồng thời bộ chạy kiểm và khôi phục mạng quản trị sớm khi agent đã dừng. Nếu không đạt, xem log và khôi phục robot tại chỗ trước lượt sau.

Kịch bản 1 yêu cầu robot nguồn rời dock, đứng trên sàn phẳng, có khoảng trống ít nhất 0,8 m quanh robot và có người quan sát để dừng khẩn cấp. Robot chỉ xoay khi LiDAR và odometry còn mới, không có nguồn lệnh vận tốc khác; tốc độ góc 0,12 rad/s trong tối đa 3 giây mỗi lượt. Nếu điều kiện không đạt, robot phát lệnh dừng và lượt thử bị đánh dấu lỗi.

Chạy **một kịch bản một lần**, đợi lệnh kết thúc rồi mới chạy kịch bản tiếp theo:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
./scenarios/01_intra_group.sh
./scenarios/02_two_go_move.sh
./scenarios/03_four_robot_relay.sh
```

R3 là mặc định, nên không cần thêm tùy chọn nguồn. Muốn dùng lại R5: `./scenarios/01_intra_group.sh --source R5`. R1/R2 vẫn giữ vai trò cũ; kịch bản 3 vẫn dùng R4 làm relay. R3 dùng ROS Domain 32/FastDDS; worker đã cấu hình truyền ROS bằng UDPv4 để nhận ảnh camera khi chạy dưới quyền root.

Mỗi lệnh tự đặt run ID theo thời gian. Muốn đặt tên riêng: `./scenarios/01_intra_group.sh --run-id ten-luot`. Muốn dùng đúng bản mã đã triển khai/build trước đó (sẽ vẫn kiểm hash và dừng nếu không khớp): thêm `--skip-deploy`. Không chạy song song nhiều kịch bản vì cả ba dùng chung radio `wlan0` trên R3/R2/R1.

Sau khi chạy, kết quả ở `runs/wfd_scenarios/<run-id>/`. `frames/<robot-nguồn>/*.jpg` là ảnh nguồn; `frames/R1/received/*.jpg` hoặc `frames/R2/received/*.jpg` là ảnh đích; kịch bản 3 còn có `frames/R4/custody/`. `frames/sha256.json` đối chiếu mã băm giữa robot và máy chủ. Bản ảnh gốc vẫn nằm trên mỗi robot tại `~/DPGR_TB4/spool/<run-id>/<robot-id>/`. `collection-audit.json` xác nhận log/restore; `scenario-audit.json` (kịch bản 1/2) hoặc `gate2-audit.json` (kịch bản 3) xác nhận giao dịch. Kịch bản 1 chỉ PASS khi R1 nhận ba JPEG khác nhau, robot nguồn nhận đủ ba ACK và log xác nhận hai lần xoay nằm giữa ba lượt chụp. Chỉ xem là PASS khi lệnh in `PASS` và các báo cáo đều đạt.

Đã chạy với R3 trên phần cứng: kịch bản 1 PASS (`wfd-s1-r3-20261128b`, ba ảnh tới R1 và hai lần xoay), kịch bản 2 PASS (`wfd-s2-r3-20261128a`, hai ảnh tới R2/R1 trước và sau chuyển cụm), kịch bản 3 PASS (`wfd-s3-r3-20261128a`, ảnh tới R4 rồi R1). Cả ba lượt có `collection-audit.json` báo log được xác minh và Wi-Fi quản trị đã khôi phục cho mọi robot tham gia. Đây là smoke test đứng yên, chưa phải số liệu hiệu năng thống kê. Nếu thời gian cắt ngang ở giới hạn mà frame chưa tới, giữ nguyên log/ảnh và tăng thời lượng bằng cách sửa `DURATION` trong `tools/run_wfd_scenario.py` sau khi xác định giai đoạn chậm; không kết luận gói đã giao chỉ từ ACK của bản tin SD.

Nếu dừng tại `R3 camera preflight failed`, xem `camera-start.json` và `camera-probe.json` trong thư mục run. Topic/service được liệt kê không chứng minh camera đang phát ảnh; yêu cầu ít nhất hai frame mới. Khi `usb.out` rỗng và log OAK-D báo `Cannot find any device with given deviceInfo`, kiểm tra nguồn và cáp OAK-D trên R3 tại chỗ, rồi chạy lại bằng một run ID mới. Không bỏ qua cổng kiểm này vì dữ liệu thử nghiệm phải là frame chụp thật tại thời điểm sinh nhu cầu.
