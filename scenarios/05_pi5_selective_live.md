# Pi5 chọn camera robot trong cụm WFD

Pi5-white nối Ethernet trực tiếp với uoc02 (`192.168.250.2 ↔ 192.168.250.1`).
Laptop xem web qua uoc02; Pi5 tham gia **một** cụm WFD với vai trò Client,
ban đầu là cụm R2. Pi5 không sinh nhu cầu ảnh và không tham gia thuật toán
chọn GO của năm robot.

## Luồng điều khiển và dữ liệu

1. Pi5 xác nhận đang liên kết WFD với GO R2 và hỏi GO qua địa chỉ WFD
   `10.77.1.1:42372/roster`. Phản hồi chứa `run_id`, `group_id` và các robot
   **đang có mặt trong chính cụm này**. Danh sách từ GO dựa trên các bản tin
   trạng thái và kiểm tra liên kết WFD hiện có; Pi5 không dùng danh bạ robot
   toàn mạng để bật nút.
2. Web luôn vẽ R1–R5. Robot ngoài roster có nút mờ, không thể chọn. Nhấn một
   nút hợp lệ làm Pi5 gửi `/live/start` tới GO hoặc `/live/proxy/start` tới GO
   nếu nguồn là Client. GO chuyển lệnh tới Client trong cùng cụm, kèm token
   và định danh lượt chạy/cụm. Cách này không cần đường Client→Client trực
   tiếp, vốn có thể bị WFD GO chặn bởi client isolation.
3. Robot được chọn dùng frame camera ROS mới nhất. Ở lượt kiểm tra tĩnh
   R3–Pi5, agent nhận trực tiếp topic JPEG do OAK-D phát và chuyển nguyên
   frame đó tới Pi5 bằng một kết nối HTTP được tái sử dụng; giới hạn gửi
   10 fps chỉ là trần, nhịp thực phụ thuộc camera. Cấu hình chạy năm robot
   thông thường hiện vẫn dùng đường tái mã hóa 2 fps cho tới khi được đo lại.
   GO gửi trực tiếp tới Pi5; Client gửi tới GO rồi GO chuyển tiếp tới Pi5.
   GO chỉ chuyển frame từ Client đang được chọn và đang thuộc cụm. Pi5 chỉ
   nhận frame có đúng nguồn đã chọn, run và group; Ethernet chỉ chở trang web
   tới laptop. Mỗi 1,5 s web cập nhật roster
   và làm mới lease 6 s. Nếu đóng web hoặc mất liên kết, lease hết và robot
   tự dừng phát.
4. Khi robot bắt đầu MOVE, rời cụm, hoặc GO loại robot khỏi roster, luồng
   live dừng và nút mờ đi. Một frame đang gửi có thể cần tối đa timeout TCP
   2 s để kết thúc; quyết định MOVE không bị chặn bởi live. Chọn lại robot
   chỉ sau khi nó có mặt trong cụm Pi5 đang tham gia.
5. Robot được chọn tạm ngừng **sinh nhu cầu ảnh ngẫu nhiên mới** trong khi
   lease live còn hiệu lực. Nó vẫn cập nhật vị trí cho GO, di chuyển waypoint
   và tham gia xét chuyển cụm như các robot khác. Nhu cầu đã sinh trước khi
   chọn live tiếp tục theo cơ chế hiện có.

## Khởi tạo thử nghiệm

Lệnh kiểm cấu hình, không phát WFD và không cho robot di chuyển:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 tools/run_pi5_selective_live.py
```

Lượt chạy dự kiến có R1/R2 là GO, R3/R4 ở R1, R5 ở R2; Pi5 tham gia R2.
Web cập nhật nút từ roster thực, nên ban đầu dự kiến chỉ R2/R5 sáng. Khi
thành viên đổi cụm, nút thay đổi theo trạng thái thực; không giả định Pi5
giao tiếp với robot ở cụm còn lại.

Chỉ chạy khi cả năm robot đã có Nav2/AMCL ổn định trên `map_r1`, ở trong
polygon đã duyệt, có người quan sát và khả năng dừng khẩn. Tạo hồ sơ audit
từ phép kiểm thực địa với cấu trúc:

```json
{
  "map_image_sha256": "SHA-256 của maps/map_r1.pgm",
  "robots": {
    "R1": {"passed": true}, "R2": {"passed": true},
    "R3": {"passed": true}, "R4": {"passed": true},
    "R5": {"passed": true}
  }
}
```

Lệnh chạy sau khi audit là kết quả đo thật, không tự đánh dấu PASS:

```bash
python3 tools/run_pi5_selective_live.py --run \
  --motion-audit /duong/dan/motion-audit.json \
  --duration-s 600
```

Bộ chạy triển khai mã vào thư mục project riêng trên robot, kiểm hash, đặt
token chung trong thư mục `state`, hẹn khôi phục Wi-Fi quản trị độc lập cho
mọi robot, rồi mới hẹn worker WFD và Pi5 gia nhập. Không đặt mật khẩu trong
log. Web được mở trên laptop tại `http://127.0.0.1:18088/` khi đường SSH
tunnel Pi5 hiện có đang hoạt động. Nhật ký từng robot ở
`/home/ubuntu/DPGR_TB4/logs/<run-id>/<robot-id>/`; Pi5 giữ ảnh chụp trong
`/home/pi5/DPGR_TB4/media/photos` và một frame video cuối trong
`/home/pi5/DPGR_TB4/media/video`.

**Trạng thái:** đường GO R3→Pi5 đã chạy WFD và đo live JPEG. Đường
Client→GO→Pi5 và việc dừng live trước MOVE vẫn cần xác minh trên mạng năm
robot. Trước lượt di chuyển năm robot, `--run` vẫn cần audit Nav2/AMCL mới
cho cả năm robot.

## Lượt kiểm tra camera tĩnh R3–Pi5

Lệnh dưới đây chỉ triển khai R3 làm GO và Pi5 làm Client; R1, R2, R4, R5
không tham gia. Robot đứng yên, không sinh nhu cầu DPGR. Camera R3 phát
ảnh JPEG từ topic `/robot3/oakd/rgb/preview/image_raw/compressed`.

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 tools/run_pi5_selective_live.py --run --pilot --manual-stop \
  --r3-only --run-id jpeg-r3-pi5-YYYYMMDD
```

Sau khi Pi5 gia nhập, chọn R3 trên web. Nút **Kết thúc thực nghiệm** ngừng
lượt thử và khôi phục Wi-Fi quản trị. Ảnh tĩnh nằm ở
`/home/pi5/DPGR_TB4/media/photos`; frame live mới nhất nằm ở
`/home/pi5/DPGR_TB4/media/video`.

Lượt `jpeg-r3-pi5-noscan-20261130` đo tại Pi5 được 151 frame/30,11 s =
**5,02 fps**, trung bình **30.647 byte/frame**. Đây là mẫu đo sau khi chặn
quét SD không cần thiết trong lượt camera thủ công. Lượt JPEG trước khi sửa
đạt 4,91 fps ở mẫu đầu 12 s nhưng giảm còn 2,8 fps ở mẫu 25 s sau khi GO
bắt đầu quét P2P tại mốc 60 s. Lượt RAW trước cùng R3/Pi5 nhận khoảng
2,3–3,2 fps với 187.500 byte/frame. Đây là phép thử chất lượng/nhịp video,
không phải số liệu hiệu năng của mạng DPGR năm robot.
