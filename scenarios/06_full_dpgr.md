# Lượt thực nghiệm DPGR năm TurtleBot 4 và trạm quan sát Pi5

Đây là **mã nguồn chuẩn bị**, chưa xác minh bằng lượt chạy phần cứng cho cấu hình này. Lệnh `06_full_dpgr.sh` mặc định chỉ in cấu hình; không đổi radio hay làm robot di chuyển. Mục tiêu của lượt chạy là kiểm tra một mạng phân tán đang hoạt động, không dùng đường quản trị để truyền dữ liệu nghiên cứu.

## Bố trí và giới hạn hiện tại

- Khởi tạo R1 và R2 làm GO. R3, R4 gia nhập R1; R5 gia nhập R2. Pi5 gia nhập cụm R2 để quan sát một phần mạng qua WFD; Pi5 chuyển dữ liệu nhận được bằng Ethernet qua uoc02 cho giao diện web ở máy chủ. Nếu robot đổi cụm, Pi5 chỉ hiển thị robot đang ở **cùng cụm WFD** với nó.
- Cả năm robot lấy vị trí từ AMCL trên `map_r1`, tự chọn waypoint ngẫu nhiên trong đa giác an toàn của `config/arena.yaml` qua Nav2; cơ chế dừng/giữ khi scan, odometry, pose hoặc vùng an toàn không đạt vẫn được dùng. Không dùng quỹ đạo định sẵn. Tốc độ tuyến tính mục tiêu 0,1 m/s nằm trong profile `config/nav2_full_experiment_r1.yaml` đến `r5.yaml` (giới hạn MPPI và velocity smoother); phải khởi động Nav2 bằng **đúng profile của từng robot** trước khi chạy. Chỉ đổi `arena.yaml` không làm Nav2 tự đổi tốc độ.
- Mỗi robot tự sinh tối đa một nhu cầu ảnh chính đang hoạt động tại một thời điểm. Ảnh được chụp khi sinh nhu cầu, có đích robot, hạn và log riêng. Cơ chế MOVE, giữ hộ/relay và HOLD đang có được bật.
- Các robot đang cùng cụm với Pi5 tự chụp và gửi **ảnh quan sát** sau các khoảng ngẫu nhiên. Trang web chỉ yêu cầu **video trực tiếp** khi chọn robot khả dụng; robot đang phát video ngừng sinh nhu cầu ảnh và ngừng gửi ảnh quan sát, nhưng vẫn báo vị trí và tham gia điều khiển mạng. Khi nó rời cụm Pi5 hoặc cần chuyển cụm, stream dừng và nút chọn trở nên không khả dụng.
- Ảnh/video quan sát được gắn `media_class=observer_photo` hoặc `observer_video`, tách khỏi `JOB_RELEASED` và `IMAGE_RX_VERIFIED` của nhu cầu chính. Việc đo FPS dựa vào **frame đến Pi5**; thông lượng ảnh từ lúc nguồn bắt đầu gửi đến khi Pi5 nhận đủ, ghép theo robot và thời điểm chụp. Chỉ tính chỉ số thời gian chéo thiết bị khi đồng hồ robot/Pi5 đã được đồng bộ và kiểm tra. Cả hai luồng vẫn chiếm airtime WFD và có thể ảnh hưởng hiệu năng nhu cầu chính; chỉ mẫu số thống kê được tách riêng.
- Bản triển khai phần cứng hiện **chưa có hành vi đổi vai GO/Client để tối ưu vùng phủ** (`role_change=false`). Đây là lượt chạy DPGR với MOVE/relay và di chuyển, chưa phải xác nhận toàn bộ cơ chế hai luồng như mô phỏng. Không dùng số liệu này để khẳng định nhánh đổi vai đã hoạt động trên TurtleBot.

Tham số lượt chạy nằm trong `config/full_experiment.yaml`: mặc định 600 s, khoảng sinh nhu cầu chính trung bình 80 s, hạn 230 s, ảnh quan sát mỗi 35–70 s, video cấu hình tối đa 10 FPS; công suất WFD 1 dBm. Có thể đổi thời lượng bằng `--duration-s`. Mỗi lượt cần `--run-id` duy nhất. Quá trình khởi tạo WFD sẽ có chờ lần lượt để không tranh chấp cùng radio; Pi5 được lên lịch gia nhập sau các robot. 10 FPS là giới hạn phát đặt trước, không phải FPS đã đạt; FPS nhận thực tế được đo tại Pi5.

## Kiểm trước và khởi chạy khi có người tại hiện trường

Máy chủ chạy `./scenarios/06_full_dpgr.sh` để xem cấu hình mà **không khởi động mạng**. Khi tiến hành thực tế, cần xác minh cả năm robot và Pi5 online, camera có frame mới, map/AMCL/Nav2/scan/odom ổn định, hồ sơ WFD và timer khôi phục đạt, robot đã rời dock, vùng chạy trống và có người dừng khẩn cấp. Kiểm trực tiếp hai tham số `FollowPath.vx_max` của controller và `max_velocity[0]` của velocity smoother đều là 0,1 m/s trên **từng robot**; profile cũ vẫn giới hạn 0,05 m/s. Bộ chạy yêu cầu báo cáo kiểm chuyển động mới cho đúng năm robot và SHA-256 của `map_r1.pgm`; với lượt này, mỗi robot còn phải có `nav2_profile_sha256` bằng hash của profile `nav2_full_experiment_rN.yaml` tương ứng và `nav2_speed_mps: 0.1` trong báo cáo. Nó từ chối chạy nếu báo cáo thiếu hoặc không đạt. Không tái sử dụng báo cáo cũ khi vị trí, map hay điều kiện sàn đã thay đổi.

```bash
cd /home/nguyenngocuoc/turtlebot4_ws/src/DPGR_TB4
./scenarios/06_full_dpgr.sh
./scenarios/06_full_dpgr.sh --run --run-id dpgr-YYYYMMDD-01 \
  --motion-audit /duong/dan/bao-cao-kiem-chuyen-dong.json
```

Lệnh thứ hai chỉ dùng **sau** khi đã kiểm tại hiện trường. Nó triển khai mã, kiểm hash/serial, chuẩn bị cấu hình riêng từng robot, hẹn khôi phục mạng quản trị và chạy chương trình trên robot. Web xem trực tiếp: `http://127.0.0.1:18088/` khi đường Ethernet Pi5–uoc02, kết nối uoc02–máy chủ và dịch vụ web đã sẵn sàng. Không sử dụng `--pilot` hoặc `--stationary` cho lượt này. Không chạy song song lượt khác trên cùng radio.

## Thu log và vẽ sau khi lượt chạy kết thúc

Mỗi robot ghi `~/DPGR_TB4/logs/<run-id>/<robot-id>/` gồm manifest, sự kiện và metric có thời gian/sequence; Pi5 ghi `/home/pi5/DPGR_TB4/media/media-events.jsonl`, ảnh gốc nhận được ở cây `media/photos`, video chỉ giữ frame mới nhất để xem. Nhật ký video giữ **metadata của từng frame đã nhận**, không lưu toàn bộ frame video. Sau khi mạng quản trị được khôi phục, thu bản sao về máy chủ và kiểm hash/restore:

```bash
python3 tools/full_experiment_offline.py collect --run-id dpgr-YYYYMMDD-01
python3 tools/full_experiment_offline.py analyze --run-id dpgr-YYYYMMDD-01
python3 tools/full_experiment_offline.py replay --run-id dpgr-YYYYMMDD-01 --window
```

Kết quả máy chủ ở `runs/pi5_selective_live/<run-id>/`: `collection-audit.json`, `analysis.json`, `observer-media.png` và log từng robot. Bộ phân tích báo số nhu cầu chính phát ra, số đã tới **đúng đích**, trễ giao, đồng thời báo riêng số ảnh tới Pi5, thông lượng ảnh quan sát và FPS video theo cửa sổ 5 s. `replay --gif` lưu `network-replay.gif` nếu cần xuất bản; cửa sổ `--window` dùng pose, thành viên cụm, waypoint sắp tới và nhu cầu lấy từ log thực. Chỉ phân tích khi báo cáo thu thập xác nhận đủ log và khôi phục cho năm robot; thiếu log Pi5 thì không kết luận chỉ số ảnh/video.

Việc thu thập ảnh JPEG nguồn/đích của **nhu cầu chính** và đối chiếu nội dung có thể thực hiện riêng theo công cụ thu ảnh hiện hành nếu cần kiểm mẫu ảnh; `analyze` dựa vào sự kiện `IMAGE_RX_VERIFIED` ở robot đích. Không dùng ACK của chặng giữ hộ để thay bằng chứng giao tới đích.
