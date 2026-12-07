# Kiểm tra tích hợp R1–R2–Pi5 không dùng camera

Chạy từ máy chủ: `./scenarios/08_pair_synthetic.sh` chỉ xem cấu hình; thêm `--run --run-id <ID-moi>` mới chạy. R1 là GO, R2 là Client, Pi5 gia nhập cụm của R1 và giữ đường Ethernet về máy chủ. R2 phát đúng một nhu cầu nhị phân 65.536 byte tới R1. Hai robot đứng yên; không dùng camera, đổi vai, chuyển cụm hoặc vùng phủ giả lập. Radio dùng công suất mặc định. Hai bộ hẹn khôi phục trên robot và bộ hẹn Pi5 bảo đảm trở lại mạng quản trị sau lượt 180 giây.

Chỉ tính lượt đạt khi log R2 có `JOB_RELEASED`, log R1 có `IMAGE_RX_VERIFIED` cùng `job_id`, kích thước và SHA-256; đồng thời báo cáo thu log xác nhận hash và khôi phục của cả hai robot. Dữ liệu Pi5 chỉ chứng minh tư cách Client WFD/đường quan sát, không tính là đích nhu cầu. Kết quả ở `runs/pi5_selective_live/<ID>/`.
