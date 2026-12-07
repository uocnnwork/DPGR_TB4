# Lượt kiểm tra ngắn toàn bộ DPGR

`07_full_short.sh` dùng đúng cấu hình mạng của lượt chính, nhưng chỉ chạy **120 giây hoạt động**. Lệnh mặc định chỉ xem cấu hình, chưa khởi động WFD hoặc chuyển động.

Đặt robot theo thứ tự cố định trên `map_r1`: R1 `(-6; 7)`, R2 `(-4,5; 8)`, R3 `(-4,5; 6)`, R4 `(-4,5; 3)`, R5 `(-2,5; 4)` mét. Hướng khởi tạo trong `config/arena.yaml` lần lượt là `1,768; 2,129; 1,966; 1,842; 2,083` rad, cùng nhìn gần về mốc `(-7; 12)`. Đây là vị trí đặt **dự kiến**, không thay cho định vị AMCL: sau khi đặt thật, phát initial pose riêng cho từng robot, xác minh pose, độ bất định, LiDAR, odometry, TF và vùng sàn an toàn. Nếu vị trí/hướng thực tế lệch, đo lại và cập nhật cấu hình trước lượt chạy.

R1, R2 khởi tạo làm GO; R3, R4 thuộc R1; R5 thuộc R2. Pi5 được lên lịch gia nhập R2 để quan sát, nhưng không chặn robot bắt đầu. Mỗi GO bắt đầu khi liên kết WFD thật với ít nhất một robot Client đã được ghi nhận; mỗi Client bắt đầu sau khi liên kết WFD có IP và nhận STATUS xác nhận chính nó thuộc GO ban đầu. Điều kiện phải ổn định 1 giây. Robot nào chưa gia nhập thì đứng yên và thử lại invitation bằng hồ sơ đã lưu; không dùng PBC dự phòng cho Client robot. Sau 300 giây, chỉ robot đó dừng và ghi lỗi. Hai luồng quyết định và di chuyển bắt đầu độc lập theo thời điểm sẵn sàng của từng robot; 120 giây hoạt động được tính riêng từ thời điểm ấy.

Trên máy chủ:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
./scenarios/07_full_short.sh
./scenarios/07_full_short.sh --run --run-id dpgr-short-YYYYMMDD-01 \
  --motion-audit /duong/dan/bao-cao-kiem-chuyen-dong-moi.json
```

Lệnh thứ hai chỉ chạy khi năm robot đã ở đúng vị trí, rời dock, Nav2/AMCL trên `map_r1` hoạt động với profile riêng tốc độ 0,1 m/s, Pi5 và đường Ethernet/web hoạt động, camera có frame mới và có người quan sát để dừng khẩn cấp. Bộ chạy kiểm báo cáo chuyển động năm robot, mã băm map và profile Nav2. Không dùng báo cáo của lần đặt robot khác. Chỉ chạy một lượt trên năm radio tại một thời điểm. Mã nguồn đã chuẩn bị và kiểm thử ngoại tuyến; cấu hình đầy đủ này **chưa được xác nhận bằng lượt chạy phần cứng**.

Xem web tại `http://127.0.0.1:18088/`. Sau khi các robot quay về mạng quản trị, thu và xem log bằng `tools/full_experiment_offline.py` như hướng dẫn trong [06_full_dpgr.md](06_full_dpgr.md). Sự kiện `STARTUP_WAIT_GROUPS`, `STARTUP_GROUPS_READY` hoặc `STARTUP_GROUP_TIMEOUT` trong log cho biết cổng khởi động có hoạt động đúng hay không. Nếu có timeout, kiểm hồ sơ WFD, bản tin invitation, thành viên nội cụm và phản hồi STATUS của robot đó trước khi thử lại; Pi5 không thuộc điều kiện khởi động.
