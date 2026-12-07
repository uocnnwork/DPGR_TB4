# Kiểm tra trước thực nghiệm khi R1–R5 ở dock — 04/12/2026

## Kết quả đã xác nhận

- Cả năm robot truy cập được qua mạng quản trị tại `10.11.57.171`–`.175`; không có phiên WFD riêng đang hoạt động. Không robot nào được lệnh di chuyển hoặc ngắt mạng quản trị trong lần kiểm tra này.
- Mã DPGR đã cài trên cả năm robot có cùng SHA-256 của gói nguồn `5d81d1c534eb06f732574c2f2a354831132367290da441d70ac2aa4fc540ac51`. R3–R5 đã được đồng bộ và biên dịch; R1–R2 khớp từ trước. 35 phép thử phần mềm liên quan đạt.
- Hồ sơ WFD/invitation của R1–R5 còn đầy đủ, mỗi robot lưu một hồ sơ cho từng robot trong mạng; quyền tệp là `0600`. Đồng hồ của năm robot đều báo NTP đã đồng bộ. Mỗi robot còn khoảng 19–21 GB dung lượng trống.
- Sau khi khởi động lại R1–R3 để khôi phục khám phá ROS, cả năm có các topic pin, trạng thái dock, odometry, LiDAR và ảnh camera. Mẫu odometry thực nhận liên tục khoảng 18–20 Hz; cả năm đứng yên và báo đang ở dock.
- Camera OAK-D có USB trên cả năm; sau khi bật dịch vụ, đều nhận được các frame JPEG mới liên tiếp. R1 phát khoảng 39 frame/s ở 250×250; R2–R3 khoảng 5 frame/s ở 250×250; R4–R5 khoảng 5 frame/s ở 320×320. Cấu hình web 10 FPS là giới hạn trên, không bảo đảm nguồn camera của R2–R5 đạt 10 FPS.
- LiDAR R3 có mẫu quét thực. Log R1, R2, R4 và R5 cho thấy LiDAR khởi động/kiểm tra sức khỏe bình thường rồi được dừng khi robot ở dock. Theo xác nhận của người vận hành, sẽ kiểm mẫu LiDAR sau khi đưa robot ra khu vực chạy; không coi việc không có mẫu trong dock là lỗi.
- Pi5 và đường Ethernet qua uoc02 hoạt động; dịch vụ nhận ảnh/video trên Pi5 trả trạng thái bình thường. Đường web nội bộ `http://127.0.0.1:18088/` đã được khôi phục và trả HTTP 200. Đây là kiểm tra đường quan sát, chưa phải một lượt truyền WFD mới.

## Cần kiểm ngay trước lượt chạy di chuyển

1. Sạc thêm trước khi mang robot ra sàn. Lúc lấy mẫu: R1 38%, R2 43%, R3 56%, R4 99%, R5 61%; tất cả báo đang ở dock. Nên đợi các robot pin thấp đạt mức đủ cho thời lượng thực nghiệm 600 giây và dự phòng khôi phục.
2. Sau khi đặt robot trong khu vực `map_r1`, kiểm lại vị trí/hướng, AMCL, sai số định vị, Nav2 và đa giác chạy an toàn trên từng robot. Tạo lại motion audit cho đúng vị trí thực tế; kiểm tra tại dock không thể thay thế bước này.
3. Khi rời dock, xác nhận `/robotN/scan` trên cả năm có mẫu mới và odometry tiếp tục cập nhật. Xác nhận người quan sát/dừng khẩn cấp trước khi bật di chuyển tự động.
4. Kiểm lại camera ngay trước khi chạy nếu robot bị khởi động lại hoặc cáp camera thay đổi; nhánh ảnh/video web cần frame mới, không chỉ cần tên topic.

Không chạy lượt WFD ngắn trong dock lần này: các phép thử WFD/invitation trên phần cứng đã thực hiện trước đó, mã và hồ sơ hiện đã đồng bộ, còn phép kiểm bổ sung này sẽ ngắt mạng quản trị và không xác minh được định vị/di chuyển. Có thể chạy lượt ngắn tại chỗ sau này nếu phát hiện lỗi WFD khi chuẩn bị lượt chính.
