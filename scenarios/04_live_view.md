# Kịch bản 4 — xem trực tiếp camera Client qua GO bằng laptop

## Phạm vi và điều kiện đạt

- R2 làm GO, R5 làm Client có camera, laptop là trạm thứ ba gia nhập nhóm Wi‑Fi Direct của R2. Không cần map, Nav2 hoặc robot di chuyển.
- R5 lấy frame mới từ ROS 2, nén JPEG và đẩy qua IP nội cụm đến R2. R2 giữ duy nhất frame mới nhất, cung cấp MJPEG qua HTTP cho trình duyệt laptop tại địa chỉ WFD của GO (`10.77.1.1`). Laptop không cần tham gia ROS 2 hoặc DDS.
- Mỗi frame có số thứ tự và thời gian chụp. Màn hình hiển thị tốc độ frame, tuổi frame và số frame bị bỏ. Nếu đường truyền chậm, bỏ frame cũ thay vì xếp hàng vô hạn.
- Thử tối thiểu 60 giây sau khi cả ba thiết bị đã gia nhập; xác nhận hình thay đổi theo cảnh thật, thống kê độ trễ và tốc độ dữ liệu, lưu log trên cả R2 và R5.

## Khác biệt với ba kịch bản đã có

Kịch bản này **không tự động khôi phục mạng quản trị** sau khi xem. R2 và R5 tiếp tục ở nhóm WFD cho đến khi người vận hành chủ động khởi động lại hoặc dừng phiên. Không dùng `run_wfd_scenario.py` hiện tại để chạy kịch bản 4: bộ chạy đó hẹn cả timer khôi phục ngoài và timer trong `PrivateWfdSession`, còn agent gọi `radio.stop()` khi hết thời lượng. Các kịch bản 1–3 giữ nguyên toàn bộ hành vi khôi phục và watchdog đang có.

## Trình tự triển khai riêng

1. Kiểm tra camera R5 có frame liên tiếp và R2/R5 có radio WFD khả dụng; từ chối chạy nếu thiếu một trong hai.
2. Chuẩn bị một nhóm GO có SSID và khóa đã biết **trước khi** hai robot rời mạng quản trị. Cần xác nhận cách tạo persistent group bằng `wpa_supplicant` trên đúng radio TurtleBot 4; không suy đoán khóa từ tên nhóm. Chỉ lưu khóa trong file quyền 0600. Laptop kết nối như trạm Wi‑Fi thông thường bằng WPA2-PSK, đặt IP tĩnh `10.77.1.100/24` vì phiên WFD hiện tại chưa có DHCP.
3. R2 khởi tạo GO tại `10.77.1.1/24`; R5 gia nhập tại `10.77.1.6/24`. Xác nhận R5 ping R2 và laptop ping R2. Nếu laptop không thấy SSID hoặc không association được, dừng phép thử và ghi lỗi; chưa coi tính năng này là đã xác minh.
4. R2 mở HTTP/MJPEG trên interface nhóm WFD. R5 gửi frame JPEG định kỳ, ban đầu 2–5 fps, dùng bộ đệm một frame và giới hạn kích thước frame. Không chuyển video qua Service Discovery: SD chỉ phù hợp metadata điều khiển.
5. Mở trình duyệt laptop tới `http://10.77.1.1:8088/`. Đo frame-rate đầu ra, tuổi frame, byte/s và tỉ lệ frame rơi. Lưu JPEG mẫu nếu cần kiểm tra ảnh sau thử.
6. Khi xem xong, người vận hành khởi động lại **chỉ R2 và R5** để quay về mạng quản trị, rồi kiểm tra lại SSH và trạng thái NetworkManager. Việc khởi động lại là thao tác kết thúc của riêng kịch bản 4, không thay đổi quy trình kịch bản 1–3.

## Cách chuẩn bị và chạy phần live view đã có mã

Thực hiện trên máy chủ **trước khi** robot rời mạng quản trị. Đảm bảo R2 và R5 đang ở gần nhau và camera R5 đã phát frame mới. Không dùng `01_intra_group.sh`: nó hẹn timer khôi phục và sẽ cắt nhóm. Các lệnh bên dưới chỉ triển khai ứng dụng live view; chúng **không tạo nhóm WFD**.

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
for ip in 10.11.57.172 10.11.57.175; do
  rsync -av tools/live_view_stream.py tools/live_view_start.sh ubuntu@"$ip":/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/
done
openssl rand -hex 16 > /tmp/dpgr-live-view-token
for ip in 10.11.57.172 10.11.57.175; do
  scp /tmp/dpgr-live-view-token ubuntu@"$ip":/home/ubuntu/DPGR_TB4/state/live-view-token
  ssh ubuntu@"$ip" 'chmod 600 /home/ubuntu/DPGR_TB4/state/live-view-token'
done
rm /tmp/dpgr-live-view-token
```

Trên R5, bật và kiểm camera khi vẫn còn SSH quản trị. R5 dùng CycloneDDS, `ROS_DOMAIN_ID=0`; chỉ tiếp tục khi lệnh đo thấy frame mới liên tiếp. Nếu topic có tên nhưng không phát frame, kiểm nguồn/cáp OAK-D như cổng camera của kịch bản 1.

```bash
ssh ubuntu@10.11.57.175 'bash -lc '\''source /etc/turtlebot4/setup.bash; export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=0 ROS2CLI_DISABLE_DAEMON=1; timeout 20 ros2 service call /robot5/oakd/start_camera std_srvs/srv/Trigger "{}"; timeout 12 ros2 topic hz /robot5/oakd/rgb/preview/image_raw'\'''
```

Sau khi đã chuẩn bị nhóm WFD với SSID/khóa biết trước, arm hai tiến trình trước lúc mất SSH quản trị:

```bash
ssh ubuntu@10.11.57.172 'sudo systemd-run --unit=dpgr-live-go --collect --property=User=ubuntu --property=Environment=HOME=/home/ubuntu /bin/bash /home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/live_view_start.sh go'
ssh ubuntu@10.11.57.175 'sudo systemd-run --unit=dpgr-live-client --collect --property=User=ubuntu --property=Environment=HOME=/home/ubuntu /bin/bash /home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/live_view_start.sh client'
```

Hai service chờ tối đa 240 giây để thấy lần lượt `10.77.1.1` và `10.77.1.6`. Nếu WFD không lên trong khoảng này, chúng thoát và không thay đổi radio. Khi nhóm đã hoạt động, laptop kết nối SSID WFD của R2 bằng khóa đã chuẩn bị, cấu hình IP tĩnh `10.77.1.100/24`, gateway có thể để trống. Trên laptop:

```bash
ping -c 3 10.77.1.1
curl http://10.77.1.1:8088/status
```

Mở `http://10.77.1.1:8088/` trong trình duyệt. `/status` phải tăng `frames_received`; ảnh trong trình duyệt phải thay đổi khi cảnh trước camera R5 thay đổi. Nếu laptop chỉ có một radio Wi‑Fi và đang dùng nó cho mạng quản trị, laptop sẽ rời mạng quản trị khi gia nhập nhóm WFD; đó là hành vi dự kiến của phép thử.

Sau khi xem xong, khởi động lại R2 và R5 tại hiện trường, đợi SSH quản trị trở lại rồi kiểm tra `nmcli device status`. Không reboot các robot khác. Log service nằm trong `journalctl -u dpgr-live-go` trên R2 và `journalctl -u dpgr-live-client` trên R5; cần đọc trước khi reboot nếu muốn giữ toàn bộ journal không bền vững.

## Cổng còn thiếu trước khi có thể thực hiện trọn kịch bản

Ứng dụng MJPEG và lệnh chờ IP đã có; phần **dựng GO/Client WFD độc lập với agent DPGR và có SSID/khóa đã biết trước** chưa được triển khai/kiểm trên robot. Không chạy hai service trên rồi chờ live view nếu chưa có bước này: cả hai sẽ thoát sau 240 giây. Cần xác minh trên R2 rằng `P2P_GROUP_ADD persistent=<network-id>` thực sự tạo nhóm với khóa đã định, R5 gia nhập được ở vai trò WFD Client, và laptop association được như legacy station. Khi cổng đó đạt, mới ghép thành lệnh `04_live_view.sh` một bước. Ba kịch bản 1–3 không cần sửa.
