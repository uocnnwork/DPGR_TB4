# Thử ngắn hai TurtleBot 4: R5 chụp và gửi một JPEG cho R2

Lượt này đứng yên, không cần bản đồ hoặc Nav2. R2 (`10.11.57.172`) tạo GO, R5 (`10.11.57.175`) gia nhập làm Client. R5 lấy đúng một frame mới từ `/robot5/oakd/rgb/preview/image_raw`, mã hóa JPEG rồi gửi qua IP của giao diện Wi‑Fi Direct. R2 ghi JPEG xuống đĩa, kiểm SHA-256 rồi gửi `APP_ACK`. Sau ACK, R5 dừng; R2 dừng sau 5 giây. Cả hai khôi phục Wi‑Fi quản trị khi agent dừng. Giới hạn chạy là 120 giây; watchdog khôi phục độc lập vẫn được giữ nếu agent bị kẹt. Nếu ảnh chưa đến, lượt chạy hết hạn và log ghi nguyên nhân; không coi là thành công.

## 1. Trước khi chuyển radio sang WFD

Hai robot phải bật và cùng phòng, SSH qua mạng quản trị còn hoạt động. Mọi lệnh ở phần này chạy **trên máy chủ**, trong thư mục source:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
RUN="short-image-$(date +%Y%m%d-%H%M%S)"
mkdir -p "runs/$RUN"
```

Trên R5, camera ROS 2 phải phát frame mới. Script dưới đây lấy môi trường ROS TurtleBot 4 trên chính robot và gọi dịch vụ bật camera; không thay đổi cấu hình ROS/DDS toàn hệ thống:

```bash
python3 tools/f0_1_camera_start.py --ip 10.11.57.175 --out "runs/$RUN/camera-start.json"
python3 tools/f0_1_camera_probe.py --out "runs/$RUN/camera-probe" 10.11.57.175
```

Kiểm tra kết quả JSON của script bật camera có `probe.rc: 0`; file `camera-probe/10.11.57.175.json` có `probe.sample.rc: 0`, dữ liệu mẫu `raw_distinct > 0`, đúng topic và frame mới. Nếu service không có hoặc không nhận frame, xử lý camera/ROS trước khi chạy WFD. R2 không cần bật camera vì chỉ nhận. Trên R5 có thể tự kiểm tra bằng SSH:

```bash
ssh ubuntu@10.11.57.175
source /etc/turtlebot4/setup.bash
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=0 ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True
ros2 service list -t | grep '/robot5/oakd/start_camera'
ros2 topic info -v /robot5/oakd/rgb/preview/image_raw
ros2 topic hz /robot5/oakd/rgb/preview/image_raw
exit
```

Nếu camera đang tắt, lệnh ROS tương ứng trên R5 là `ros2 service call /robot5/oakd/start_camera std_srvs/srv/Trigger '{}'`; đợi service trả `success: true`, rồi chạy lại probe. Không cần mở RViz, SLAM hoặc Nav2. R2 dùng FastDDS/domain 32 và R5 dùng CycloneDDS/domain 0 theo `config/robots.yaml`; worker tự đặt môi trường **riêng từng robot**.

## 2. Chuyển bản source mới và build trong thư mục DPGR riêng

```bash
python3 tools/f0_deploy_isolated.py --out "runs/$RUN/deploy" 10.11.57.172 10.11.57.175
```

Sau đó build trên **từng robot**. Mỗi lệnh SSH hỏi mật khẩu của robot; build chỉ dùng `~/DPGR_TB4`:

```bash
for IP in 10.11.57.172 10.11.57.175; do
  ssh "ubuntu@$IP" 'source /etc/turtlebot4/setup.bash; cd ~/DPGR_TB4; colcon --log-base ~/DPGR_TB4/logs/short-build build --base-paths ~/DPGR_TB4/src/DPGR_TB4 --packages-select dpgr_tb4 --build-base ~/DPGR_TB4/build --install-base ~/DPGR_TB4/install'
done
```

Nếu build báo quyền sở hữu cũ trong đúng `~/DPGR_TB4/build/dpgr_tb4` hoặc `install/dpgr_tb4`, chỉ sửa/xóa hai thư mục build đó rồi chạy lại. Không sửa ROS, NetworkManager hay cấu hình của dự án khác.

## 3. Chuẩn bị và chạy đúng một nhu cầu

```bash
python3 tools/f1_4_prepare_image_r2r5.py "$RUN" --single-shot --out "runs/$RUN/prepare"
python3 tools/f1_4_dispatch_private.py "$RUN" --pair r2r5 --out "runs/$RUN/dispatch"
```

Lệnh `prepare` kiểm chứng restore audit đã có trên từng robot, tạo runtime riêng theo `RUN` và bật `single_shot`; nếu proof không đạt thì dừng, không chạy radio. `dispatch` hẹn giờ start sau khoảng 30 giây để hai service cùng được lập lịch. Vì radio Wi‑Fi quản trị được dùng lại cho WFD, SSH sẽ tạm mất trong lúc chạy. Không chạy `dispatch` lần hai với cùng `RUN`.

Đợi mạng quản trị quay lại, tối đa khoảng 3 phút tính từ lúc dispatch. Trên máy chủ có thể theo dõi bằng `ping` rồi thử SSH một lần:

```bash
for IP in 10.11.57.172 10.11.57.175; do
  OK=0
  for I in $(seq 1 36); do
    if ping -c 1 -W 1 "$IP" >/dev/null 2>&1; then OK=1; break; fi
    sleep 5
  done
  if [ "$OK" -ne 1 ]; then echo "$IP chưa quay lại mạng quản trị"; break; fi
  ssh -o ConnectTimeout=5 "ubuntu@$IP" true
done
```

Nếu quá 3 phút chưa khôi phục, **kiểm tra watchdog và trạng thái robot tại chỗ** trước khi thử tiếp.

## 4. Lấy log và xem ảnh trên máy chủ

```bash
python3 tools/f1_4_collect_pair.py "$RUN" --pair r2r5 --out "runs/$RUN/collection"
ssh ubuntu@10.11.57.172 "find ~/DPGR_TB4/spool/$RUN/R2/received -maxdepth 1 -name '*.jpg' -type f -printf '%f %s bytes\n'"
mkdir -p "runs/$RUN/received"
scp "ubuntu@10.11.57.172:DPGR_TB4/spool/$RUN/R2/received/*.jpg" "runs/$RUN/received/"
sha256sum "runs/$RUN/received/"*.jpg
```

Ảnh **vẫn còn trên R2** tại `~/DPGR_TB4/spool/$RUN/R2/received/<job_id>.jpg`; ảnh nguồn cũng còn trên R5 tại `~/DPGR_TB4/spool/$RUN/R5/<job_id>.jpg`. Bản sao ở máy chủ nằm trong `runs/$RUN/received/` và có thể mở bằng trình xem ảnh thông thường. Worker chuyển quyền đọc chỉ cho spool của lượt chạy này sau khi agent dừng, để `scp` không cần sudo.

Điều kiện PASS: log R5 có `JOB_RELEASED`, `IMAGE_ACK`, `SINGLE_IMAGE_SOURCE_COMPLETE`; log R2 có `IMAGE_RX_VERIFIED`, `SINGLE_IMAGE_RECEIVER_COMPLETE`; file JPEG đích tồn tại, hash trùng với `JOB_RELEASED.sha256`; cả hai SSH quản trị trở lại và restore audit không báo lỗi. Nếu thiếu `IMAGE_ACK` nhưng có file trên R2, phải coi là lần truyền chưa được nguồn xác nhận, xem log trước khi chạy lại với `RUN` mới.
