# Lượt thực nghiệm DPGR năm TurtleBot 4 và trạm quan sát Pi5

Đây là **mã nguồn chuẩn bị**, chưa xác minh bằng lượt chạy phần cứng cho cấu hình này. Lệnh `06_full_dpgr.sh` mặc định chỉ in cấu hình; không đổi radio hay làm robot di chuyển. Mục tiêu của lượt chạy là kiểm tra một mạng phân tán đang hoạt động, không dùng đường quản trị để truyền dữ liệu nghiên cứu.

## Bố trí và giới hạn hiện tại

- Khởi tạo R1 và R2 làm GO. R3, R4 gia nhập R1; R5 gia nhập R2. Pi5 gia nhập cụm R2 để quan sát một phần mạng qua WFD; Pi5 chuyển dữ liệu nhận được bằng Ethernet qua uoc02 cho giao diện web ở máy chủ. Nếu robot đổi cụm, Pi5 chỉ hiển thị robot đang ở **cùng cụm WFD** với nó.
- Vị trí khởi tạo chuẩn từ lượt này: R1 `(-6; 7)`, R2 `(-4,5; 8)`, R3 `(-4,5; 6)`, R4 `(-4,5; 3)`, R5 `(-2,5; 4)` mét trên `map_r1`; hướng trong `config/arena.yaml` nhìn gần về `(-7; 12)`. Sau khi đặt thật, vẫn phải khởi tạo và kiểm định vị AMCL riêng từng robot. Vị trí này cũng áp dụng cho lượt ngắn [07_full_short.md](07_full_short.md).
- Mỗi robot bắt đầu hai luồng DPGR và di chuyển sau khi **liên kết WFD của chính nó** được xác nhận ổn định 1 giây. GO R1 phải ghi nhận R3 và R4; GO R2 phải ghi nhận R5. Mỗi Client cần có địa chỉ WFD và nhận STATUS từ GO ban đầu xác nhận chính nó trong cụm. Hai cụm bắt đầu độc lập, không chờ SD với GO kia và không chờ Pi5; Pi5 có thể gia nhập khi robot đã chạy. Robot chưa có liên kết vẫn đứng yên, tự thử gia nhập; sau 300 giây chưa đạt thì riêng robot đó dừng và giữ log lỗi. Client robot sử dụng invitation với hồ sơ WFD đã lưu; không tự hạ xuống PBC khi invitation hết hạn. GO vẫn có thể mở PBC để Pi5 gia nhập sau.
- Cả năm robot lấy vị trí từ AMCL trên `map_r1`, tự chọn waypoint ngẫu nhiên trong đa giác an toàn của `config/arena.yaml` qua Nav2; cơ chế dừng/giữ khi scan, odometry, pose hoặc vùng an toàn không đạt vẫn được dùng. Không dùng quỹ đạo định sẵn. Tốc độ tuyến tính mục tiêu 0,1 m/s nằm trong profile `config/nav2_full_experiment_r1.yaml` đến `r5.yaml` (giới hạn MPPI và velocity smoother); phải khởi động Nav2 bằng **đúng profile của từng robot** trước khi chạy. Chỉ đổi `arena.yaml` không làm Nav2 tự đổi tốc độ.
- Mỗi robot tự sinh tối đa một nhu cầu ảnh chính đang hoạt động tại một thời điểm. Ảnh được chụp khi sinh nhu cầu, có đích robot, hạn và log riêng. Cơ chế MOVE, giữ hộ/relay và HOLD đang có được bật.
- Các robot đang cùng cụm với Pi5 tự chụp và gửi **ảnh quan sát** sau các khoảng ngẫu nhiên. Trang web chỉ yêu cầu **video trực tiếp** khi chọn robot khả dụng; robot đang phát video ngừng sinh nhu cầu ảnh và ngừng gửi ảnh quan sát, nhưng vẫn báo vị trí và tham gia điều khiển mạng. Khi nó rời cụm Pi5 hoặc cần chuyển cụm, stream dừng và nút chọn trở nên không khả dụng.
- Ảnh/video quan sát được gắn `media_class=observer_photo` hoặc `observer_video`, tách khỏi `JOB_RELEASED` và `IMAGE_RX_VERIFIED` của nhu cầu chính. Việc đo FPS dựa vào **frame đến Pi5**; thông lượng ảnh từ lúc nguồn bắt đầu gửi đến khi Pi5 nhận đủ, ghép theo robot và thời điểm chụp. Chỉ tính chỉ số thời gian chéo thiết bị khi đồng hồ robot/Pi5 đã được đồng bộ và kiểm tra. Cả hai luồng vẫn chiếm airtime WFD và có thể ảnh hưởng hiệu năng nhu cầu chính; chỉ mẫu số thống kê được tách riêng.
- Hai luồng cùng hoạt động: nhu cầu dữ liệu ưu tiên KEEP/MOVE/RELAY/HOLD; luồng vùng phủ định kỳ xét REASSIGN, PROMOTE và MERGE từ vị trí cục bộ và GO_HELLO nhận qua SD. Mỗi đề xuất đều kiểm tra vị trí còn mới, ngưỡng phủ logic, sức chứa và trạng thái dữ liệu; Client chỉ tách sau khi GO đích chấp nhận, hoặc sau lệnh đổi vai hợp lệ. Sau PROMOTE, GO cũ theo dõi Client dự kiến chuyển sang GO mới và không tiếp tục tạo GO khác trong lúc bước này chưa được giải quyết. Đây là **mã đã tích hợp và kiểm thử ngoại tuyến**, chưa xác nhận ba hành vi đổi vai trên TurtleBot thật; không diễn giải số liệu phần cứng như bằng chứng đã xác nhận nhánh này cho tới khi có log.

Tham số lượt chạy nằm trong `config/full_experiment.yaml`: mặc định 300 s tính riêng từ khi cụm khởi tạo của robot đạt điều kiện, khoảng sinh nhu cầu chính trung bình 80 s, hạn 230 s, ảnh quan sát mỗi 35–70 s, video cấu hình tối đa 10 FPS. Radio WFD dùng chế độ công suất tự động của thiết bị, không ép 1 dBm; ngưỡng khoảng cách logic bên dưới quyết định khi nào Client phải ngắt nhóm. Có thể đổi thời lượng bằng `--duration-s`. Mỗi lượt cần `--run-id` duy nhất. Quá trình khởi tạo WFD sẽ có chờ lần lượt để không tranh chấp cùng radio; Pi5 được lên lịch gia nhập sau các robot. 10 FPS là giới hạn phát đặt trước, không phải FPS đã đạt; FPS nhận thực tế được đo tại Pi5.

Vì phòng nhỏ không tạo được ranh giới vô tuyến chính xác, lượt chính dùng **vùng phủ logic 10 m** (cấu hình `virtual_coverage_*`). Client nhận tọa độ GO qua phản hồi STATUS WFD và so sánh với tọa độ AMCL của chính mình mỗi 2 s. Khi có một mẫu hợp lệ vượt 10 m, Client phát lệnh `P2P_GROUP_REMOVE` để rời **nhóm WFD thật**; socket truyền cũ bị đóng bởi sự kiện nhóm bị gỡ. Sau đó Client `P2P_FIND` và thử gia nhập GO khác được khám phá, không tự quay lại GO cũ trong 30 s đầu trừ khi tọa độ còn mới cho thấy khoảng cách đã dưới 9,5 m. Một GO mới có thể được thử gia nhập trước khi Client biết tọa độ của nó; ảnh/luồng video và dữ liệu chính bị chặn đến khi vị trí hợp lệ xác nhận nằm trong 10 m. Sau phản hồi STATUS đầu tiên, Client kiểm ngay và rời nhóm nếu vẫn ngoài 10 m. GO mở lại cửa sổ WPS theo chu kỳ để tiếp nhận Client tự phục hồi. Mất kết nối này là **do ngưỡng hình học giả lập**, cần thống kê tách khỏi mất liên kết radio thật. Nếu AMCL hoặc tọa độ GO quá cũ/không đáng tin cậy, phần mềm không suy diễn một lần vượt ngưỡng và ghi rõ thiếu dữ liệu vị trí.

## Kiểm trước và khởi chạy khi có người tại hiện trường

Máy chủ chạy `./scenarios/06_full_dpgr.sh` để xem cấu hình mà **không khởi động mạng**. Khi tiến hành thực tế, cần xác minh cả năm robot và Pi5 online, camera có frame mới, map/AMCL/Nav2/scan/odom ổn định, hồ sơ WFD và timer khôi phục đạt, robot đã rời dock, vùng chạy trống và có người dừng khẩn cấp. Kiểm trực tiếp hai tham số `FollowPath.vx_max` của controller và `max_velocity[0]` của velocity smoother đều là 0,1 m/s trên **từng robot**. Bộ chạy yêu cầu báo cáo kiểm chuyển động mới cho đúng năm robot và SHA-256 của `map_r1.pgm`; với lượt này, mỗi robot còn phải có `nav2_profile_sha256` bằng hash của profile `nav2_full_experiment_rN.yaml` tương ứng và `nav2_speed_mps: 0.1` trong báo cáo. Nó từ chối chạy nếu báo cáo thiếu hoặc không đạt. Báo cáo dùng profile 0,05 m/s trước đây không còn hợp lệ; cũng không tái sử dụng báo cáo cũ khi vị trí, map hay điều kiện sàn đã thay đổi.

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
