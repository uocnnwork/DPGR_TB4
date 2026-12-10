# Pi5 làm WFD Client, nhận camera và chuyển live view qua cáp

## Sơ đồ đúng

```text
robot phát camera (Client cùng cụm) ──WFD──> robot GO ──WFD──> Pi5 Client
                                                               │ Ethernet
                                                             uoc02
                                                               │ mạng quản trị
                                                             laptop
```

Pi5 **gia nhập nhóm WFD do robot GO tạo**, không tạo GO. Pi5 có địa chỉ
`10.77.1.100/24` trên giao diện P2P Client; robot GO giữ `10.77.1.1/24`.
Camera được gửi đến bộ nhận HTTP/TCP của Pi5 tại `10.77.1.100:8088` qua WFD.
Laptop xem bộ nhận qua cáp Pi5–uoc02 và SSH tunnel. Cổng HTTP là đường dữ liệu
ứng dụng; SD vẫn chỉ dùng cho metadata điều khiển trong mạng robot.

Pi5 là **Client phụ trợ nhận live view**, chưa tham gia thuật toán chọn cụm/vai
trò như robot thứ sáu. Agent DPGR chính hiện gắn với năm TurtleBot 4, serial
và môi trường ROS của robot. Việc có kết nối WFD không tự thêm Pi5 vào roster
thuật toán. Robot GO phải chấp nhận thêm một Client, có WPS PBC đang mở và đủ
sức chứa. Robot Client phát camera có thể cần gửi qua GO ở tầng ứng dụng nếu
GO không chuyển trực tiếp Client-to-Client; đường này cần xác minh khi robot
online.

## Cấu hình đang có

| Thiết bị | Giao diện | Địa chỉ |
|---|---|---|
| uoc02 | Ethernet `eth0` | `192.168.250.1/30` |
| Pi5 | Ethernet `eth0` | `192.168.250.2/30` |
| robot GO | WFD | `10.77.1.1/24` |
| Pi5 | WFD P2P Client, khi gia nhập | `10.77.1.100/24` |
| Pi5 | bộ nhận live view | cổng `8088`, bind `0.0.0.0` |

Ethernet Pi5–uoc02 đã ping và SSH được. `dpgr-pi5-live.service` trên Pi5 đã
nhận thử JPEG giả 5.911 byte qua HTTP và laptop đã xem được qua tunnel. Pi5
từng tạo GO thành công để kiểm radio và đường Ethernet; **đó là phép chẩn đoán
cũ, không phải vai trò triển khai**. Chưa có robot online để đo Pi5 gia nhập
robot GO hay nhận frame camera thật qua WFD.

## Chạy khi robot GO đã hoạt động

Trên uoc02, SSH tiếp tới Pi5 qua cáp. `run-id` phải **khớp chính xác** với
run-id của robot GO; `go-id` là R1–R5 đang giữ vai GO. GO phải đang phát đúng
tên P2P của run đó, mở WPS PBC, dùng tần số 5200 MHz, và còn chỗ cho Client.

```bash
ssh uoc-02@100.89.201.56
ssh pi5@192.168.250.2
python3 ~/DPGR_TB4/src/DPGR_TB4/tools/pi5_wfd_gateway.py status
sudo python3 ~/DPGR_TB4/src/DPGR_TB4/tools/pi5_wfd_gateway.py \
  start-client --run-id RUN_ID_CUA_ROBOT --go-id R2 --duration-s 600
```

Chương trình kiểm cáp và bộ nhận HTTP trước khi Pi5 rời Wi-Fi quản trị, quét
P2P theo **định danh GO của run**, gia nhập bằng `P2P_CONNECT pbc persistent
join`, chỉ báo `WFD_CLIENT_READY` sau khi giao diện là P2P Client, association
`COMPLETED`, có route đúng và ping được `10.77.1.1`. Nếu không có GO, nó dừng
và khôi phục Wi-Fi quản trị. Timer độc lập gọi `stop` sau `duration-s + 30`.
Cáp Ethernet vẫn dùng được trong lúc Wi-Fi quản trị trên Pi5 tạm ngắt.

Trên máy chủ, giữ đường chuyển tiếp web mở trong một terminal khác trước và
trong suốt lượt chạy. Cổng HTTP của Pi5 là **8088**; cổng **18088** chỉ là
cổng xem trên máy chủ:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 tools/open_pi5_web.py
```

Khi hiện `Web ready`, mở hoặc tải lại `http://127.0.0.1:18088/`. Chương trình
ưu tiên IP quản trị của uoc02 và nối tiếp qua cáp Ethernet tới Pi5; không
thay đổi mạng WFD. Token nhận camera nằm ở
`/home/pi5/DPGR_TB4/state/pi5-live-token`, quyền 0600. Phía robot phát ảnh
cần token tương ứng và phải gửi đến **IP Client Pi5** `10.77.1.100`, ví dụ:

```bash
python3 /home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/live_view_stream.py client \
  --destination 10.77.1.100 --port 8088 \
  --token-file /home/ubuntu/DPGR_TB4/state/pi5-live-token \
  --topic /robot3/oakd/rgb/preview/image_raw --fps 3 --width 320
```

`--destination` là IP bộ nhận HTTP trên Pi5; `--go` vẫn là alias tương thích
với các phép thử cũ. Robot phát cần có ROS camera hoạt động và đường IP nội cụm
tới Pi5; nếu Client-to-Client bị chặn, phải thêm bước robot GO chuyển tiếp ảnh.

Để dừng trước hạn trên Pi5:

```bash
sudo python3 ~/DPGR_TB4/src/DPGR_TB4/tools/pi5_wfd_gateway.py stop
```

Log ứng dụng: `journalctl -u dpgr-pi5-live.service`. Sau reboot, Ethernet và
bộ nhận HTTP tự chạy; Pi5 không tự gia nhập WFD cho đến khi được chỉ định GO.
