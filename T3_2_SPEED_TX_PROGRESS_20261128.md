# T3.2 — tốc độ, dừng và công suất phát (28/11/2026)

T3.2 **đã hoàn thành ở mức cổng an toàn cần thiết**: tốc độ/dừng đã được đo trên R2; R1–R2 tạo liên kết WFD và trao đổi UDP ở mức phát 24 dBm tại khoảng cách ước tính 11,15 m; mã chạy chính áp dụng/đọc lại 24 dBm trên giao diện WFD và tự khôi phục. Lỗi phản hồi SD GO–GO còn mở riêng cho T3.3/Gate 3, không được dùng phép đo GO–Client này để khẳng định SD GO–GO ổn định.

## Tốc độ và dừng trên R2

- Cấu hình Nav2 riêng từng robot giới hạn vận tốc tịnh tiến 0,05 m/s và góc 0,2 rad/s. Tham số controller và smoother **đang chạy** trên R2 được đọc lại đúng các mức này.
- R2 định vị trong `map_r1`, scan/odom/TF mới, AMCL covariance XY 0,4194 m² (< 0,5 m²). Goal dự kiến nằm trong arena và qua kiểm ô map. Sau khi robot bắt đầu chuyển động, phép thử gửi cancel sau 2 s: action trả `STATUS_CANCELED=5`, lệnh và vận tốc tịnh tiến odom về 0. Tốc độ đỉnh đo được: lệnh 0,02360 m/s, odom 0,03260 m/s; tốc độ góc đỉnh: lệnh 0,00766 rad/s, odom 0,07444 rad/s. Pose sau phép thử ổn định trong cửa sổ theo dõi; không còn tiến trình Nav2/localization thử nghiệm chạy nền.
- Bằng chứng: `runs/t32_r2_20261128/cancel-speed.json`, `nav2.log`, `localization.log`. Phép thử cancel qua Nav2 chứng minh nhánh dừng phần mềm trong điều kiện này; nút dừng khẩn cấp vật lý vẫn là trách nhiệm của người quan sát khi chạy thật.

## Công suất phát

Năm robot ban đầu cùng báo `wlan0` 31,00 dBm tại 5200 MHz. Mỗi robot được thử riêng, có bộ hẹn giờ tự khôi phục: đặt 24 dBm, đọc lại 24,00 dBm, trả về chế độ tự động, đọc lại 31,00 dBm và xác nhận IP/SSH quản trị. Cả R1–R5 đều đạt; hiện **đều đã khôi phục 31 dBm**. Chi tiết nằm trong `runs/t32_r2_20261128/radio_baseline.json` và `r1_tx_trial.json` đến `r5_tx_trial.json`.

Chênh lệch 7 dB tương đương công suất phát danh nghĩa khoảng 1/5, nhưng không thể suy thẳng ra bán kính phủ hoặc chất lượng liên kết. Phép đo sau đây chốt **một điểm liên kết** trong phòng, không đo bán kính tối đa hay xác suất thành công theo khoảng cách.

## Liên kết WFD R1–R2 tại khoảng 11,15 m

Người vận hành cung cấp vị trí ước tính R1 (−3; 0) và R2 (−7,5; 10,2) m trên `map_r1`; khoảng cách Euclid là 11,149 m. R1 hướng theo quy ước của thí nghiệm, R2 hướng về R1. Đây là tọa độ ước lượng, không phải đo bằng thước; tư thế/định hướng không được chứng minh chính xác bằng cảm biến trong lượt đo radio.

Lượt `tb4-t32-range-20261128-072226` dùng R1 là GO và R2 là Client, cùng 5200 MHz, TX 24 dBm trên một radio. Cả hai đọc lại 24,00 dBm sau khi giao radio cho supplicant riêng. R2 thấy GO, ghép nhóm và có địa chỉ `10.77.1.2`; GO có `10.77.1.1`. Mỗi bên đạt tiêu chí ba UDP liên tiếp; log ghi 70 bản tin thăm dò được R1 nhận và 70 ACK được R2 nhận. Thời gian từ bắt đầu lượt kết nối đến tiêu chí ổn định là khoảng 28,5 s (R1) và 27,8 s (R2); đây là **thời gian ghép nhóm từ supplicant lạnh**, không phải RTT hay thời gian chuyển cụm. Bộ hẹn giờ độc lập đã đưa cả hai về IP quản trị và TX 31 dBm, restore `verified=true` không lỗi. Xem `runs/t32_r1r2_range_20261128/tb4-t32-range-20261128-072226/range-audit.json` cùng log gốc trong hai thư mục robot.

## Đối chiếu mã DPGR chính và giới hạn SD

Đã thêm `radio.tx_power_dbm: 24` vào `config/runtime.yaml`; phiên private WFD đặt công suất **sau khi giao radio** và đọc lại trên `wlan0` lẫn giao diện nhóm, từ chối chạy nếu sai. `tools/wfd_private_restore.py` vẫn trả về mức gốc từ manifest. Mã được triển khai trong `~/DPGR_TB4/src/DPGR_TB4` trên R1–R5 và build; kiểm hash source/install cùng mức cấu hình 24 dBm PASS 5/5 (`runs/t32_r1r2_range_20261128/deploy-audit.json`). Không thay đổi file ngoài thư mục project trên robot, trừ trạng thái radio tạm thời trong phép thử có bộ tự khôi phục.

Hai lượt R1/R2 đứng yên bằng agent chính tại cùng bố trí so sánh 24 dBm (`t32-main-radio-r1r2-20261128a`) và công suất gốc 31 dBm (`...20261128b`). Ở 24 dBm, cả hai GO tạo nhóm và đọc lại công suất **24 dBm ngay trên `p2p-wlan0-0`**; restore/IP quản trị PASS cả hai. Cả hai mức công suất đều có hai `GO_HELLO` đến R2 và R2 phát phản hồi, nhưng **không có phản hồi SD khớp đến R1** trong các lượt hoàn tất. Do đó phép đối chứng này không chỉ ra giảm TX là nguyên nhân; cũng không chứng minh SD GO–GO hoạt động ở khoảng 11,15 m. Các báo cáo `f2-audit.json` trong `runs/t32_r1r2_range_20261128/main-smoke/` ghi rõ trạng thái FAIL của SD; đây là việc còn mở cho T3.3, không được tính là PASS mạng tích hợp.

Chọn **24 dBm** làm mức cấu hình cố định cho lượt kế tiếp, vì GO–Client/UDP đã đạt ở bố trí nêu trên và driver/restore đạt trên cả năm robot. Giới hạn dự đoán `relay.radio_range_m` giảm từ giả định 17 m xuống **10 m**, kèm `safety_margin_m: 2`, nên điều kiện hình học chỉ xét trong khoảng 8 m. Đây là ngưỡng quyết định bảo thủ để thử tiếp, **không phải bán kính phủ đã đo hoặc bảo đảm xác suất liên kết**. Trước Gate 3 phải kiểm SD GO–GO/hành vi ở vị trí thực tế; nếu SD còn không đáng tin, HOLD/không chuyển thay vì suy từ khoảng cách rằng có liên lạc.

**Số robot tối thiểu:** một robot cho kiểm tốc độ và cancel; hai robot cho liên kết WFD/cự ly. Năm robot chỉ cần ở bước kiểm mạng tích hợp toàn hệ sau đó, không cần cùng hoạt động để đóng riêng T3.2.
