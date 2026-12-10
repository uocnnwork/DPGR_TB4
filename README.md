# DPGR trên TurtleBot 4

DPGR_TB4 là chương trình ROS 2 triển khai cơ chế tổ chức mạng đa robot bằng Wi‑Fi Direct. Mỗi TurtleBot 4 chạy một agent, có thể giữ vai trò Group Owner (GO) hoặc Client. Các robot trao đổi trạng thái và dữ liệu trong cụm qua liên kết WFD; các GO trao đổi thông tin điều khiển với nhau qua Service Discovery (SD). Mục tiêu là duy trì kết nối và phục vụ nhu cầu truyền dữ liệu khi vị trí, thành viên cụm và nhu cầu thay đổi.

Đây là **mã triển khai và khảo sát trên phần cứng**, tách khỏi chương trình mô phỏng ns-3. Camera là một nguồn dữ liệu thử nghiệm; đường truyền chính cũng hỗ trợ dữ liệu nhị phân tổng hợp để kiểm tra mạng mà không cần camera. Các luồng ảnh quan sát và video trực tiếp tới Pi5 được ghi nhãn riêng, không cộng vào thống kê nhu cầu truyền chính.

## Cơ chế hoạt động

1. GO tạo nhóm WFD; Client gia nhập bằng PBC trong lần đầu hoặc thử dùng hồ sơ kết nối đã lưu và invitation khi đủ điều kiện. Một lượt invitation chỉ được tính thành công khi liên kết WFD và tư cách thành viên đã hình thành, không chỉ dựa vào phản hồi của lệnh mời.
2. Client gửi trạng thái, vị trí và nhu cầu cho GO của mình. Các GO dùng SD để trao đổi thông tin về cụm lân cận. Dữ liệu dung lượng lớn không đi qua SD.
3. Nhu cầu nội cụm được truyền qua WFD IP. Với nhu cầu ngoại cụm, GO cân nhắc chuyển Client nguồn, Client đích hoặc một Client rảnh mang dữ liệu, tùy vị trí và điều kiện hiện tại. Nếu chưa có phương án an toàn, nhu cầu được giữ lại để xét tiếp khi còn hạn.
4. Trước khi chuyển cụm, GO đích xác nhận khả năng tiếp nhận; GO nguồn chờ chặng dữ liệu đang hoạt động kết thúc rồi mới cho Client tách. Client gia nhập cụm mới và chỉ được coi là giao dữ liệu thành công khi đích xác minh nhận đủ. Cơ chế khôi phục xử lý trường hợp chuyển cụm không hoàn tất.
5. Luồng tối ưu vùng phủ xét riêng các thay đổi thành viên và vai trò khi có thông tin vị trí đủ mới. Các hành vi vùng phủ và nhu cầu dùng chung các ràng buộc về tư cách thành viên, sức chứa, thời hạn và trạng thái truyền dữ liệu.

Mỗi robot chỉ dùng một radio cho WFD. Chương trình có bộ khôi phục độc lập để đưa radio trở lại mạng quản trị sau một lượt chạy có giới hạn. Việc chuyển cụm là đổi liên kết WFD; robot chỉ **di chuyển vật lý** khi cấu hình mobility được bật và điều kiện bản đồ, định vị, Nav2 và an toàn được đáp ứng.

## Thành phần chính

| Đường dẫn | Vai trò |
| --- | --- |
| [`dpgr_tb4/agent.py`](dpgr_tb4/agent.py) | Điều phối ROS 2, nhu cầu, sự kiện mạng và giao dịch |
| [`dpgr_tb4/radio.py`](dpgr_tb4/radio.py), [`private_wfd.py`](dpgr_tb4/private_wfd.py) | Điều khiển WFD/SD và sở hữu radio trong phiên thử |
| [`dpgr_tb4/transport.py`](dpgr_tb4/transport.py), [`jobs.py`](dpgr_tb4/jobs.py), [`relay.py`](dpgr_tb4/relay.py) | Truyền, lưu và xác minh dữ liệu trong cụm; Client mang dữ liệu |
| [`dpgr_tb4/policy.py`](dpgr_tb4/policy.py), [`coverage.py`](dpgr_tb4/coverage.py), [`transactions.py`](dpgr_tb4/transactions.py) | Chọn hành vi và bảo vệ giao dịch chuyển cụm |
| [`dpgr_tb4/motion.py`](dpgr_tb4/motion.py) | Kiểm vùng chạy và gửi goal Nav2 khi có di chuyển |
| [`dpgr_tb4/live.py`](dpgr_tb4/live.py) | Điều khiển luồng camera nội cụm theo lựa chọn từ trạm quan sát |
| [`dpgr_tb4/telemetry.py`](dpgr_tb4/telemetry.py), [`ops.py`](dpgr_tb4/ops.py) | Log, kiểm tra trước lượt chạy và kiểm chứng kết quả |

[`config/robots.yaml`](config/robots.yaml) khai báo từng robot, ROS domain, middleware và topic riêng; không dùng một cấu hình chung cho mọi robot. [`config/runtime.yaml`](config/runtime.yaml) chứa tham số mặc định và **tắt** radio, truyền dữ liệu, di chuyển để tránh khởi chạy ngoài ý muốn. Mỗi kịch bản tạo cấu hình riêng cho từng lượt. Bản đồ [`maps/map_r1.yaml`](maps/map_r1.yaml) và vùng chạy [`config/arena.yaml`](config/arena.yaml) chỉ áp dụng cho lượt có Nav2.

## Chạy và kiểm chứng

Chạy các lệnh dưới đây trên máy phát triển có ROS 2 Jazzy và workspace TurtleBot 4:

```bash
cd /home/nguyenngocuoc/turtlebot4_ws
colcon build --packages-select dpgr_tb4
source install/setup.bash
python3 -m pytest -q src/DPGR_TB4/tests
```

Trước một lượt trên robot, kiểm serial/IP, topic cần dùng, bản mã và cấu hình, hồ sơ WFD, vùng chạy nếu có di chuyển, cùng bộ hẹn giờ khôi phục mạng quản trị. Công cụ `dpgr_ops preflight` nhận `--robot-id`, `--run-id`, `--robots-config`, `--arena-config` và `--runtime-config`; lượt chạy chỉ nên bắt đầu khi các kiểm tra liên quan đã đạt. Mỗi lượt cần một `run-id` riêng để tách log, cấu hình và dữ liệu.

Các kịch bản ngắn về truyền nội cụm, chuyển cụm và relay nằm trong [`scenarios/README.md`](scenarios/README.md). Kịch bản thực nghiệm năm robot và Pi5, cùng điều kiện an toàn và cách thu kết quả, nằm trong [`scenarios/06_full_dpgr.md`](scenarios/06_full_dpgr.md). Bộ mã thu log và phân tích sau lượt chạy ở [`tools/full_experiment_offline.py`](tools/full_experiment_offline.py). Chỉ coi một lượt là đạt khi log xác nhận liên kết, nhận đủ dữ liệu tại đích và khôi phục mạng quản trị; phản hồi SD hoặc ACK của một chặng riêng lẻ chưa đủ chứng minh giao hàng cuối cùng.

## Trạng thái kiểm chứng

Các kịch bản ngắn đã kiểm tra truyền ảnh nội cụm, chuyển cụm và relay trên TurtleBot 4; xem [`scenarios/README.md`](scenarios/README.md). Lượt gần đây với R1/R2/R4/R5 đứng yên đã xác nhận hai cụm đồng thời, truyền dữ liệu tổng hợp nội cụm và SD giữa GO; xem [`runs/reimage_smoke/four-smoke-20261209-184308/README.md`](runs/reimage_smoke/four-smoke-20261209-184308/README.md). Lượt này **không** chứng minh invitation hay chuyển cụm sau khi R1/R2 được cài lại. Cần đánh giá các tính năng đó bằng log của lượt riêng trước khi dùng làm kết quả thực nghiệm chính.

Mã, log và dữ liệu đo được lưu theo từng lượt; không dùng kết quả unit test hoặc phản hồi lệnh WFD làm bằng chứng thay cho việc truyền thực tế trên radio.
