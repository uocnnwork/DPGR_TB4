# F1.4 — Ảnh camera thật qua Wi‑Fi Direct trên TurtleBot 4 (21-11-2026)

## Phạm vi và điều kiện

Chỉ dùng R1 (`.171`), R2 (`.172`) và R5 (`.175`); không truy cập R3/R4. Robot đứng yên, không cần map. Mỗi run dùng private `wpa_supplicant` có bộ hẹn giờ khôi phục Wi‑Fi quản trị độc lập; dữ liệu ứng dụng chỉ đi qua `p2p-wlan0-0` và địa chỉ `10.77.1.x`, không đi qua IP quản trị. R5 là nguồn JPEG từ camera thật. Lúc kiểm tra ngắn, topic ảnh ROS của R1/R2 chưa phát frame; việc này không cản hai robot nhận ảnh.

## Kết quả đã đối chiếu

| Đường ảnh | Run ID | Job release | Job có `IMAGE_RX_VERIFIED` cùng SHA-256 và `IMAGE_ACK` tại nguồn | Tổng byte ACK | Median release→ACK |
|---|---|---:|---:|---:|---:|
| R5 Client → R2 GO | `f14-r2r5-20261121a` | 10 | 9 | 60.759 | 1,109 s |
| R5 Client → R2 GO → R1 Client | `f14-r2r1r5-20261121d` | 2 | 1 | 6.749 | 14,744 s |
| R5 GO → R1 Client | `f14-r5r1-20261121a` | 6 | 6 | 40.467 | 1,633 s |

Một job cuối trong hai run đầu được release sát khi run hết thời lượng nên bị kiểm duyệt thời gian quan sát, không tính là lỗi truyền. Ở run ba robot, R2 ghi `IMAGE_RELAY` cho đúng job `153342b72a7b430faa9c5524`; R1 ghi `IMAGE_RX_VERIFIED` 6.749 byte, SHA-256 `f06e01bf32853c207227d4e012a4b25952beec99f525b765d207626792941fa5`; R5 ghi `IMAGE_ACK` cùng job. Lần gửi đầu gặp roster tại R1 chưa cập nhật và bị từ chối `source not in group`; retry cùng job sau STATUS thành công. Đây là bằng chứng retry và kiểm soát thành viên, không phải bằng chứng fault injection chủ động.

Log đã thu và đối chiếu SHA-256 với bản gốc trên robot tại `evidence/f1_4_image_r2r5_20261121a/collected/`, `evidence/f1_4_image_r2r1r5_20261121d/collected/` và `evidence/f1_4_image_r5r1_20261121a/collected/`. Sau các run, R1/R2/R5 có lại IP quản trị tương ứng `.171/.172/.175`, UUID kết nối ban đầu, `private-wfd-active.json` không còn; tệp restore của từng robot ghi `verified=true`.

## Chẩn đoán và thay đổi kết nối nhiều Client

Lượt ba robot ban đầu cho R5 gia nhập rồi R1 thử gia nhập nhưng R1 không tới bước group. R1 và R2 ở gần nhau. Run đối chứng chỉ R2 GO + R1 Client (`f14-r2r1-20261121a`) đạt cùng group và 24 STATUS RX, nên liên kết R1–R2 hoạt động. GO trước đó chỉ gọi `WPS_PBC` khi lập group; mã hiện mở lại cửa sổ PBC sau lần association đầu để nhận Client kế tiếp. Run ba robot sau sửa đã nhận cả R1 và R5, rồi chuyển tiếp ảnh thành công. Hai lệnh mở lại PBC có control reply timeout, nhưng cả hai Client được association và admit; vì vậy timeout không được diễn giải thành thất bại radio. Mã hiện ghi `WFD_WPS_REARM_REPLY_TIMEOUT` cho trường hợp này thay vì `WFD_WPS_REARM_FAILED` (đổi nhãn sau run, chưa đo lại nhãn mới).

## Đối chiếu đường Pi và phần còn thiếu

Pilot Pi `protocol_v1/queue.py` và `protocol_p4/adapter.py` dùng job ID, hash, ACK ứng dụng, deadline/retry và `SO_BINDTODEVICE`; mã TB4 giữ các ràng buộc này nhưng đóng gói ảnh JPEG thật thành TCP stream thay cho UDP chunk mẫu Pi. Hai wire format không tương thích và không được tuyên bố là cùng một giao thức byte. Test `tests/test_f1_core.py` hiện kiểm client→client relay, từ chối khác group, ảnh lặp không tạo file thứ hai và ảnh sai hash không được lưu (13 test pass).

## Fault run F1.4c

- `f14-ackloss-20261121a`: R2 GO cố ý bỏ ACK ứng dụng đầu tiên *sau* `IMAGE_RX_VERIFIED` của job `a36fc9172f96217b74415ced`. R5 ghi `IMAGE_RETRY` cùng job và chỉ ghi `IMAGE_ACK` sau lần gửi lại; R2 nhận cùng job/hash hai lần và duplicate guard không tạo nội dung khác. Trong run có 7 job/7 ACK cuối cùng. Cờ `test_drop_first_app_ack` chỉ bật trong runtime của run này, mặc định tắt.
- `f14-disconnect-20261121b`: R2 GO kết thúc sau 45 s, R5 tiếp tục tới 90 s, deadline job 4 s và timeout socket 2 s. Trước khi mất cụm có 2 job `IMAGE_ACK` đúng; sau `WFD_GROUP_REMOVED` của R5 có 4 job tiếp theo `JOB_EXPIRED`, không có `IMAGE_ACK`. Một job cuối bị kiểm duyệt vì run kết thúc trước deadline. R2 có một `RADIO_STOP_CONTROL_ERROR` khi đóng điều khiển sau GO stop, nhưng bộ restore độc lập của cả R2/R5 ghi `verified=true`, IP/UUID quản trị trở lại, không còn marker private WFD. Lượt `f14-disconnect-20261121a` trước đó cũng không có ACK giả nhưng timeout TCP 15 s làm job cuối chưa kịp ghi EXPIRED; vì vậy dùng lượt b để chốt kiểm tra deadline.
- Test local `tests/test_f1_core.py` kiểm ảnh lặp chỉ có một file đích, ảnh sai hash bị từ chối không lưu và mất ACK khiến nguồn không chấp nhận thành công trước khi retry. 13 test pass.

Log fault run được đối chiếu SHA-256 với bản gốc trên robot tại `evidence/f1_4_ackloss_20261121a/collected/` và `evidence/f1_4_disconnect_20261121b/collected/`. Fault run không cố tình cắt giữa các byte của một ảnh; đó là bài thử tải ảnh lớn riêng nếu cần đánh giá khả năng phục hồi giữa luồng. Các số latency trên đây là smoke test, chưa phải số liệu hiệu năng thống kê; mẫu ba robot chỉ có một job ACK, chưa thể kết luận phân bố thời gian.
