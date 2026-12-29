# Một cụm WFD, hai Pi và web quan sát

Kịch bản này dùng R2 làm GO; R1, R3, R4, R5 và Pi5-white cùng gia nhập cụm WFD của R2. Cả năm robot đứng yên. Pi5 chỉ nhận dữ liệu quan sát, không sinh nhu cầu DPGR. uoc-02 nối trực tiếp Pi5 qua Ethernet (`192.168.250.1` ↔ `192.168.250.2`) và nối máy chủ qua Wi-Fi quản trị. Máy chủ mở đường chuyển tiếp web qua uoc-02 tại `http://127.0.0.1:18088/`; dữ liệu ảnh vẫn được lưu trên Pi5, uoc-02 chỉ chuyển tiếp kết nối web. Không đưa lưu lượng ảnh/video quan sát vào thống kê nhu cầu DPGR.

Robot không được chọn xem live sẽ lấy **frame camera mới** theo khoảng ngẫu nhiên 9–18 giây, mã hóa JPEG và gửi nội cụm về Pi5. Client gửi qua GO R2; GO gửi thẳng tới Pi5. Ảnh nhận được lưu lâu dài cùng nguồn và thời điểm chụp. Khi chọn một nút R1–R5 trên web, chỉ robot đó phát live frame JPEG liên tục, giới hạn tối đa 10 fps; ảnh định kỳ của nó tạm dừng. Nút chỉ sáng khi robot hiện diện trong roster của đúng cụm Pi5. Đổi nút hoặc đóng trang sẽ dừng luồng cũ bằng lệnh hoặc khi thời hạn 6 giây hết hiệu lực. Web giữ frame live mới nhất, còn ảnh tĩnh được bổ sung vào thư viện.

Kịch bản tắt di chuyển, nhu cầu dữ liệu ngẫu nhiên, chuyển cụm, relay và thay GO. WFD dùng 5200 MHz, công suất phát mặc định của radio, gia nhập ban đầu bằng PBC khi chưa có hồ sơ phù hợp. GO không quét SD liên cụm trong lượt một cụm. Các robot được phát lệnh khởi động cách nhau; Pi5 gia nhập sau khi GO bắt đầu, nên web có thể hiện nút từng robot dần dần. Lượt chạy không có thời hạn tự kết thúc; nút **Kết thúc thực nghiệm** trên web gửi lệnh dừng và khôi phục Wi-Fi quản trị. Bộ hẹn giờ khôi phục độc lập sau ba giờ chỉ là phương án dự phòng nếu đường điều khiển bị mất.

Trên **máy chủ**, mở web tunnel trong một terminal riêng (dịch vụ web trên Pi5 và cáp Pi5–uoc-02 cần sẵn sàng):

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 tools/open_pi5_web.py
```

Trong terminal khác, xem cấu hình mà **không khởi chạy mạng**:

```bash
./scenarios/08_one_group_wired_observer.sh
```

Khi muốn chạy sau này, thêm `--run` và một run ID riêng. Bộ chạy kiểm tra Pi5 rảnh, Ethernet và web sẵn sàng; triển khai mã, xác minh từng robot và đặt bộ hẹn giờ khôi phục trước khi phát WFD. Vì robot đứng yên nên không yêu cầu kiểm tra Nav2/map:

```bash
./scenarios/08_one_group_wired_observer.sh --run --run-id one-group-wired-01
```

Ảnh và frame live mới nhất trên Pi5 nằm ở `/home/pi5/DPGR_TB4/media/photos/` và `/home/pi5/DPGR_TB4/media/video/`. Sự kiện nhận ảnh/video ở `/home/pi5/DPGR_TB4/media/media-events.jsonl`. Cấu hình/nhật ký triển khai tại `runs/pi5_selective_live/<run-id>/` trên máy chủ, log agent robot tại `/home/ubuntu/DPGR_TB4/logs/<run-id>/<robot-id>/`. Đây là thiết kế đã chuẩn bị trong mã; lượt với đủ năm robot và hai Pi cần được kiểm chứng phần cứng khi thực sự chạy.
