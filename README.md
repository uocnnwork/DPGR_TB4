# DPGR_TB4 — kiến trúc triển khai F1

Map chính cho các lượt chạy tiếp theo là `maps/map_r1.yaml`; vùng chọn waypoint
là đa giác bốn đỉnh trong `config/arena.yaml`, xem
`evidence/map_r1_arena_20261127.png`. Agent loại các vị trí quá gần mép hoặc
ô occupied/unknown, đồng thời HOLD và hủy goal nếu pose hiện tại không còn ở
vùng an toàn. Cấu hình và mã đã được xây dựng trên R1–R5 ngày 27/11/2026;
kiểm đường Nav2 thực tế dọc biên vẫn thuộc Gate 3 trong `task.md`.

Đây là **một ROS 2 package** `dpgr_tb4`, mỗi robot chạy một agent và tự quyết
định từ cảm biến, nhu cầu ảnh và thông điệp nhận được. Agent hạ tầng và đường
camera → job đã chạy trên năm TurtleBot 4; xem `F1_LIVE_STATUS_20261119.md`.
Đường WFD/SD/ảnh liên robot và chuyển cụm đã có các lượt smoke được ghi trong
`F2_STATUS.md` và `GATE2_FOUR_ROBOT_RESULT_20261127.md`. Các cờ radio, truyền ảnh,
job và di chuyển mặc định tắt; các kịch bản đứng yên có cấu hình riêng.
Ba lệnh chạy gọn cùng cách lưu toàn bộ frame nằm ở `scenarios/README.md`.

## Phân chia trách nhiệm

| Thành phần | Trách nhiệm duy nhất |
| --- | --- |
| `config.py` | Nạp/kiểm YAML và đóng dấu cấu hình, mã cho một run |
| `agent.py` | Kết nối ROS 2 camera, pose, pin, Nav2 với các thành phần thuần Python |
| `jobs.py` | Đợi frame mới sau trigger, lưu JPEG bất biến và SHA-256 |
| `protocol.py` | Envelope, seq/lease/epoch/replay và roster học qua SD đã nhận |
| `radio.py` | Chủ sở hữu duy nhất của socket điều khiển P2P và SD trực tiếp GO–GO |
| `transport.py` | TCP gắn vào interface WFD, STATUS, ảnh, relay trong cụm, APP_ACK |
| `policy.py` | Quyết định KEEP/HOLD/MOVE_CANDIDATE không có tác dụng phụ |
| `transactions.py` | Rào trạng thái cho giao dịch chuyển cụm; F2 mới nối với radio thật |
| `motion.py` | Kiểm arena, pose và chọn waypoint |
| `telemetry.py` | Log JSONL tuần tự, manifest và kiểm dung lượng |
| `ops.py` | Preflight, start/stop/status, thu và kiểm log đủ năm robot |

`config/robots.yaml` là danh sách định danh, **không** là kịch bản nhu cầu.
Mỗi agent tự gieo lịch nhu cầu và waypoint theo run/robot ID. Run chính không
phát traffic nền tổng hợp; mỗi robot chỉ tạo job ảnh mới khi job trước đã
ACK hoặc hết hạn. Bài đo tải dùng run ID và cấu hình riêng, không trộn vào
KPI run chính. Chỉ có GO phát
SD; Client gửi STATUS/job qua WFD IP trong cụm. GO đánh giá nhu cầu Client
bằng roster SD do chính GO nhận được; kết quả F1 chỉ là ứng viên/HOLD, chưa
cho phép ngắt cụm. Ảnh chỉ đi qua WFD IP cùng
cụm, Client→Client qua GO, xác nhận cuối là hash và APP_ACK của đích. SD không
chở JPEG và không được coi là đường dữ liệu liên cụm. Một GO không nhận SD
thực thì không học roster từ handle lệnh. Chuyển cụm hiện chỉ được ghi là
`MOVE_CANDIDATE`/HOLD; không có thao tác detach âm thầm.

Có thể mở `radio.enabled` và giữ `transport.enabled=false` để đo SD GO–GO
trước khi thử ảnh. GO được ghi nhận từ group event mà không cần WFD IP; khi
mở transport, listener chỉ khởi tạo sau khi interface nhóm có địa chỉ thật.

## Pilot chuyển sớm khi không có tải nội cụm

Ba Pi đã cho một cặp PASS cùng vai/tải: một SD + chuyển sớm hoàn tất 50 KiB trong 84,190 s từ lúc sinh nhu cầu, đối chứng ba SD + khe ≥60 s là 111,462 s. Hai lượt một-SD trước đó thất bại vì Client vào cụm B muộn. Vì vậy `EarlyIdleMoveGuard` là nhánh **thử nghiệm chưa nối radio**, mặc định không chạy; nó buộc ledger ảnh xác nhận không có phiên nhận/gửi liên quan Client và 0 byte chưa ACK, báo cáo mới, lease/epoch đúng trước detach. Bảng giữ chỗ thật tại GO B, rollback và thử nghiệm TurtleBot 4 vẫn thuộc F2.3. Báo cáo thô/audit ở `DPGR/calibration/three_pi/C3_MINIMAL_IDLE_RESULT.md`.

## Bài học từ các lượt đo Pi đã đưa vào F1

- `P2P_SERV_DISC_REQ` trả handle chỉ chứng minh lệnh đã xếp lịch. Log tách
  `SD_REQUEST_SCHEDULED`, `SD_RX`, `SD_RESPONSE_MATCHED` và timeout; không
  ghi peer đã nhận trước khi có event RX.
- Cache peer có thể mất sau ngắt nhóm. Khi Client vào nhóm, `go_dev_addr`
  phải được kiểm lại bằng `P2P_PEER <MAC>` và device name đúng run/robot;
  không suy GO từ DHCP hay IP quản trị. Cache bị xóa ở `P2P-DEVICE-LOST`.
- Thử Pi đã gặp quét P2P chen vào lúc join. F1 chỉ chạy `P2P_FIND` định kỳ
  khi đã quan sát vai GO. F2 phải khóa radio trong toàn bộ giao dịch join.
- Event `P2P-GROUP-STARTED` có thể chứa passphrase; log chỉ lưu vai/interface
  và GO MAC, không lưu raw event hay bí mật.
- GO còn theo dõi socket sự kiện trên interface nhóm để nhận
  `AP-STA-CONNECTED/DISCONNECTED`. Khi khởi động muộn, admission kiểm trực
  tiếp danh sách station hiện tại (`iw station dump`) và bảng neighbor WFD;
  thiếu chứng cứ ở một trong hai nguồn thì không chấp nhận địa chỉ Client.
  Thành viên mất chứng cứ qua ba lượt kiểm bị loại khỏi roster.
- Job ảnh bị HOLD vẫn giữ trong spool và được xét lại định kỳ cho tới deadline;
  socket TCP đang chờ không chặn ROS callbacks hoặc Nav2. Tick nhu cầu mới
  bị bỏ qua khi robot còn job pending, bảo đảm tối đa một nhu cầu chưa kết thúc
  trên mỗi nguồn.
- Trạng thái mới phải khớp **nhóm đích và phiên giao dịch**. F1 xóa membership
  cũ ngay khi có group event mới. F2 vẫn phải bổ sung chứng cứ target GO,
  association, IP và APP_VERIFY trước khi tuyên bố thành công; timeout sau
  detach phải rollback hoặc báo DISCONNECTED, không báo thành công giả.
- Trước khi điều khiển WFD phải có restore watchdog độc lập SSH. Preflight
  radio yêu cầu audit restore của chính robot. Việc cài và thử watchdog trên
  TurtleBot là Gate F0, chưa được phần mềm này tự hoàn tất.

## Chạy thử phần mềm tại máy phát triển

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 -m unittest discover -s tests -v
colcon --log-base /tmp/dpgr-colcon-log build \
  --base-paths /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4 \
  --packages-select dpgr_tb4 --build-base /tmp/dpgr-colcon-build \
  --install-base /tmp/dpgr-colcon-install
```

Trên robot, sau khi cài package và xác minh F0, dùng `ros2 run dpgr_tb4 dpgr_ops preflight`
với `--robot-id`, `--run-id` và ba đường dẫn YAML để biết rõ điều kiện nào
chưa đạt. `start` sẽ từ chối khi preflight thất bại. `collect` dùng SSH chỉ
để tải log; phải kiểm `complete=true` và báo cáo hash trước khi lưu trữ run.
Không dùng Tailscale/SSH làm đường truyền DPGR. `audit` chỉ báo `complete=true`
khi cả năm log đã được `collect` kiểm hash, không có bản tin JSON hỏng, thiếu
sequence hoặc sai định danh; file đổi sau khi thu cũng làm audit thất bại.

Trên R4–R5 đã quan sát thấy shell nạp `install/setup.bash` nhưng thiếu prefix
resource index của package. Trước khi dùng `ros2 run`/`ros2 launch`, chạy
`export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}"`
trong cùng shell. Đây là điều chỉnh môi trường phiên làm việc, không sửa ROS
hay project khác của robot.

Giới hạn hiện tại: GO/Client cần có nhóm WFD hình thành bên ngoài agent F1;
khởi tạo nhóm, join, đổi vai, thương lượng slot, recheck và rollback là F2.
Kết quả loopback trong unit test chứng minh logic giao thức, không chứng minh
được driver WFD, camera, Nav2 hay độ an toàn trên robot.

## Pilot ba Pi không có ROS

Xem `PI_PILOT_STATUS.md` và `evidence/pi-f1-20261116c/pi-pilot-summary.json`.
`config/pi_pilot.yaml` tách khỏi manifest năm robot; `tools/f0.py` hỗ trợ
`--robots-config` để kiểm kê Pi. `tools/pi_f1_smoke.py` chạy một luồng
frame mẫu → spool → STATUS/ảnh → APP_ACK trên loopback của **mỗi Pi**;
`tools/pi_pilot_audit.py` đối chiếu log và hash thu từ ba máy. Pilot này
không khởi tạo nhóm WFD, không chạy `dpgr_agent` ROS và không xác nhận ảnh
camera thật. Chứng cứ ROS/camera trên năm robot hiện ở `F1_LIVE_STATUS_20261119.md`;
Gate F0/F1 toàn phần vẫn mở cho WFD, pose map và di chuyển.
