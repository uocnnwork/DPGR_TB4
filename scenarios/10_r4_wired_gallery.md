# Một cụm WFD với R4 làm cầu Ethernet tới Pi5

R4 làm GO; R1, R2 và R5 gia nhập cùng một cụm WFD. R3 không tham gia lượt này. R4 nhận ảnh và live frame của các Client trong cụm, chuyển tiếp qua cáp Ethernet tới Pi5 (`R4 eth0: 192.168.250.1`, `Pi5 eth0: 192.168.250.2`). Pi5 giữ Wi-Fi quản trị để máy chủ mở web tại `http://127.0.0.1:18088/`. Pi5 không gia nhập WFD. Tất cả robot đứng yên; không sinh nhu cầu DPGR ngẫu nhiên hay chuyển cụm.

R1, R2, R4 và R5 gửi ảnh camera mới sau mỗi khoảng ngẫu nhiên 9–18 giây. Web chỉ cho chọn robot đang là thành viên của R4. Khi chọn một robot, nó gửi live frame JPEG qua R4 về Pi5, tối đa 10 fps; ảnh định kỳ của robot đó tạm dừng. Ảnh tĩnh được lưu trên Pi5, video giữ frame mới nhất. Nút **Kết thúc thực nghiệm** gửi lệnh dừng cho R4 và các Client; bộ hẹn giờ 3 giờ bảo vệ khi mất điều khiển.

Trên máy chủ, mở web trong một terminal:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
python3 tools/open_pi5_web.py --pi5-direct
```

Trong terminal khác, kiểm tra cấu hình mà không phát WFD:

```bash
./scenarios/10_r4_wired_gallery.sh
```

Chỉ khi cần chạy mới thêm `--run` và run ID mới:

```bash
./scenarios/10_r4_wired_gallery.sh --run --run-id r4-wired-gallery-01
```

Bộ chạy thêm địa chỉ phụ cho R4 nhưng giữ nguyên địa chỉ Ethernet hiện có, kiểm tra cáp tới Pi5, triển khai mã và đặt bộ hẹn giờ khôi phục trước khi phát WFD. Robot trở lại mạng quản trị sau khi bấm nút dừng hoặc khi bộ hẹn giờ dự phòng kích hoạt. Ảnh nhận được nằm tại `/home/pi5/DPGR_TB4/media/photos/`; live frame mới nhất tại `/home/pi5/DPGR_TB4/media/video/`.
