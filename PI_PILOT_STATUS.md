# F0–F1 trên ba Pi — kiểm tra ngày 2026-11-16

Phạm vi: kiểm kê ba Pi đang có và chạy phần thuần Python của **chính project
`DPGR_TB4`**. Đây không phải Gate F0/F1 của năm TurtleBot 4. Ba Pi chưa cài
ROS 2; lượt F1 dưới đây chạy qua `lo` trên từng Pi, **không phải** ảnh qua WFD
giữa ba Pi. Kết quả WFD của project `turtlebot4ComVerify` và C1–C3 là bằng
chứng khả thi trước đó, không được gộp vào run F1 này.

## F0 — phần hoàn thành được trên Pi

- [x] Tạo manifest độc lập `config/pi_pilot.yaml`, không điền Pi vào năm slot
  TurtleBot 4 của `config/robots.yaml`.
- [x] Kiểm kê trực tiếp hostname, serial, model, OS/kernel, radio driver,
  interface quản trị, backend mạng, dung lượng đĩa và tình trạng ROS trên cả ba
  Pi. Snapshot cuối: `evidence/pi_f0_20261116/P1-final.json`, `P2-final.json`,
  `P3-final.json`. Mỗi `inventory_complete=true`.
- [x] Phân biệt backend: P1/P2 dùng NetworkManager và có UUID quản trị;
  P3 dùng systemd-networkd nên không được gọi thiếu `nmcli` là lỗi radio.
- [x] Cả ba snapshot cuối đều có `ready_for_radio_trial=false`; snapshot
  quản trị không được phép thay bằng chứng watchdog.
- [x] Kiểm trên ba Pi rằng ROS 2, camera/pose/Nav2 của TurtleBot không hiện
  diện; các trường này để `null`, không suy ra từ model Pi.
- [ ] Chưa chạy watchdog/restore mới bằng **project này** trên cả ba Pi.
  `tools/f0.py restore-radio` chỉ hỗ trợ NetworkManager, không hỗ trợ P3
  systemd-networkd. Không đổi WFD trong lượt này vì không có watchdog đang
  chạy trên ba máy và Pi5 từng khôi phục quản trị chậm trong các lượt C3.
- [ ] Arena, pose chung, E-stop và an toàn Nav2 chỉ xác minh được trên robot.

| ID | Thiết bị | OS/kernel | Backend quản trị | Đĩa trống gần đúng |
|---|---|---|---|---:|
| P1 | uoc02, Pi 4B Rev 1.2 | Ubuntu 24.04.5 / 6.8.0-1065-raspi | NetworkManager | 46 GiB |
| P2 | uoc03, Pi 5 Rev 1.0 | Ubuntu 24.04.5 / 6.8.0-1064-raspi | NetworkManager | 4.5 GiB |
| P3 | pi5-white, Pi 5 Rev 1.0 | Ubuntu 24.04.4 / 6.8.0-1068-raspi | systemd-networkd | 3.6 GiB |

## F1 — phần hoàn thành được trên Pi

- [x] `colcon build` package ROS 2 trên máy chủ; 12/12 unit test qua trên máy
  chủ và **mỗi Pi**. Pi không chạy ROS node vì chưa cài ROS 2.
- [x] Trên mỗi Pi, `tools/pi_f1_smoke.py` dùng frame JPEG mẫu hợp lệ, từ chối
  frame trước trigger, spool ảnh bất biến, gửi STATUS và ảnh qua ba endpoint
  loopback giả lập một GO/hai Client, kiểm SHA-256 và APP_ACK. Không đổi radio.
- [x] Lượt `pi-f1-20261116c`: ba Pi cùng `source_sha256` và `config_sha256`;
  log cục bộ gồm manifest, events/metrics JSONL, UTC/monotonic/seq. Thu về
  `evidence/pi-f1-20261116c/`, đối chiếu SHA-256 do **từng Pi** tính trước khi
  thu. `collection_complete=true`, `event_audit_complete=true`,
  `version_consistent=true` trong `pi-pilot-summary.json`.
- [ ] Mã F1 `ImageTransport` và `RadioOwner` **chưa** chạy end-to-end qua WFD
  thực giữa ba Pi ở lượt này. Không suy PASS WFD từ loopback hoặc từ run C2/C3
  dùng code khác. Cần watchdog độc lập cho từng backend trước khi thử radio.
- [ ] Topic/QoS camera, frame ảnh TurtleBot thật, TF/pose, Nav2, an toàn di
  chuyển và một run đủ năm log chỉ có thể chốt khi có robot.

`pi-f1-20261116c` là checkpoint **phần mềm/ghi log trên ba Pi**, không là
checkpoint agent ROS/hệ thống WFD hoàn chỉnh. F0/F1 của `task.md` giữ mở.

## Tái chạy Pi-only

Trên từng Pi đã có source trong `~/DPGR_TB4`, dùng ID tương ứng P1/P2/P3 và
run ID mới, ví dụ:

```bash
cd ~/DPGR_TB4
python3 tools/f0.py --robots-config config/pi_pilot.yaml inventory \
  --robot-id P1 --output logs/f0-new/P1-before.json
python3 -m unittest discover -s tests -q
python3 tools/pi_f1_smoke.py --robot-id P1 --run-id pi-f1-new
```

Sau khi thu ba thư mục log vào `evidence/pi-f1-new/P1..P3/`, lưu kết quả
`sha256sum manifest.json events.jsonl metrics.jsonl` thực hiện **tại mỗi Pi**
vào `P1-remote-sha256.txt` tương ứng. Trên máy chủ chạy
`python3 tools/pi_pilot_audit.py --run-id pi-f1-new`. Không dùng Tailscale/SSH
làm đường dữ liệu của thuật toán; SSH ở đây chỉ sao chép và kiểm bằng chứng.
