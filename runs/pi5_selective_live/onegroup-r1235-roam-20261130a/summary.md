# Lượt thử một cụm R1/R2/R3/R5 + Pi5

- Run ID: `onegroup-r1235-roam-20261130a`.
- R3 là GO; R1, R2, R5 và Pi5 là Client. R4 không tham gia và không được triển khai mã.
- Chỉ lượt này dùng công suất radio mặc định. R1/R2 chạy controller LiDAR độc lập với tốc độ tiến tối đa 0,04 m/s và quay 0,20 rad/s trong 210 s; R3/R5 đứng yên. Controller chỉ phát lệnh khác 0 khi scan, odometry và địa chỉ WFD của đúng lượt chạy còn mới. Đây là pilot camera/mạng, chưa bật thuật toán DPGR sinh nhu cầu/chuyển cụm.
- Web xác nhận roster cùng cụm gồm R1, R2, R3, R5. Pi5 nhận 71 ảnh mới: R1 10, R2 9, R3 27, R5 25. Số `PILOT_PHOTO_SENT` trong log robot trùng khớp các số này. R3 có một lần gửi ảnh thất bại trước khi các ảnh tiếp theo đến thành công.
- Khi chọn R1 trên web, `video_source=R1`, `video_ready=true` và tuổi frame khoảng 0,1 s. Đường live Client R1 → GO R3 → Pi5 đã hoạt động. Bộ đếm video của Pi5 tăng từ 1075 lên 3134 frame trong lượt thử, nhưng là bộ đếm tích lũy của web, không phải số frame gắn run ID; dùng log trước/sau để diễn giải. R1 có ba phản hồi live 409 lúc chuyển chọn/lease; R2 có một timeout live. Chưa xác nhận chất lượng liên tục của từng nút R2/R3/R5 trong chính lượt này.
- Log LiDAR R1 có 70 mẫu: 34 tiến, 35 xoay, 1 giữ; R2 có 70 mẫu: 31 tiến, 38 xoay, 1 giữ. Mỗi robot có 69/70 mẫu báo cảm biến còn mới. Phép đo odometry độc lập trong 8 s khi đang chạy ghi quãng đường R1 khoảng 0,136 m và R2 khoảng 0,183 m; đây là quãng đường của cửa sổ ngắn, không phải tổng hành trình.
- Hai service di chuyển đã kết thúc ở trạng thái `inactive` với `Result=success`; controller phát lệnh vận tốc 0 khi thoát.
- Đã gửi lệnh kết thúc từ web. R1/R2/R3/R5 trở lại các IP quản trị `10.11.57.171/.172/.173/.175`; Pi5 không còn giao diện nhóm hay reservation WFD. Kiểm tra restore riêng cho cả bốn robot đều `passed=true`; timer khôi phục của lượt chạy đã tắt sau khi xác minh.

Log chi tiết từng robot nằm trong thư mục này (`R1/`, `R2/`, `R3/`, `R5/`, các file `*.worker.log`, `R1.roam.log`, `R2.roam.log`, `*.restore.json`). Ảnh nhận nằm tại `/home/pi5/DPGR_TB4/media/photos/` trên Pi5, mỗi ảnh có JSON metadata cùng ID.
