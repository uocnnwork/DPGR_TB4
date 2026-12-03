#!/usr/bin/env python3
"""Experimental WFD live view: client ROS camera -> GO MJPEG -> browser.

Run only after the R2/R5 WFD group has been formed. This program never owns
the radio, changes NetworkManager, or restores a management connection.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
from pathlib import Path
import threading
import time


class LatestFrame:
    def __init__(self):
        self.condition = threading.Condition()
        self.jpeg = None
        self.seq = 0
        self.capture_ns = 0
        self.received_ns = 0
        self.bytes_received = 0

    def update(self, jpeg, capture_ns):
        with self.condition:
            self.jpeg = jpeg
            self.seq += 1
            self.capture_ns = capture_ns
            self.received_ns = time.time_ns()
            self.bytes_received += len(jpeg)
            self.condition.notify_all()

    def wait_after(self, seq, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.seq > seq, timeout=timeout)
            return self.seq, self.jpeg, self.capture_ns, self.received_ns

    def status(self):
        with self.condition:
            age = (time.time_ns() - self.capture_ns) / 1e9 if self.capture_ns else None
            return {'frames_received': self.seq, 'bytes_received': self.bytes_received,
                    'last_frame_age_s': round(age, 3) if age is not None else None}


def serve_go(bind, port, token):
    frames = LatestFrame()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_POST(self):
            if self.path != '/frame' or self.headers.get('X-DPGR-Token') != token:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                stamp = int(self.headers.get('X-Capture-Ns', '0'))
            except ValueError:
                self.send_error(400)
                return
            if not 4 <= size <= 1_000_000 or stamp <= 0:
                self.send_error(413)
                return
            jpeg = self.rfile.read(size)
            if len(jpeg) != size or not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):
                self.send_error(400)
                return
            frames.update(jpeg, stamp)
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            if self.path == '/status':
                data = json.dumps(frames.status()).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == '/':
                data = (b'<!doctype html><meta charset="utf-8"><title>DPGR WFD live view</title>'
                        b'<h1>DPGR WFD camera stream</h1><img src="/stream" alt="live camera">'
                        b'<p>Refresh /status for frame count and age.</p>')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == '/stream':
                self.send_response(200)
                self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=dpgr')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                seq = 0
                try:
                    while True:
                        new_seq, jpeg, stamp, received = frames.wait_after(seq, 10)
                        if new_seq <= seq or jpeg is None:
                            continue
                        seq = new_seq
                        header = (f'--dpgr\r\nContent-Type: image/jpeg\r\n'
                                  f'Content-Length: {len(jpeg)}\r\n'
                                  f'X-Frame-Sequence: {seq}\r\n'
                                  f'X-Capture-Ns: {stamp}\r\n'
                                  f'X-GO-Received-Ns: {received}\r\n\r\n').encode()
                        self.wfile.write(header + jpeg + b'\r\n')
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
            else:
                self.send_error(404)

        def log_message(self, fmt, *args):
            print(json.dumps({'utc_ns': time.time_ns(), 'http': fmt % args}), flush=True)

    server = ThreadingHTTPServer((bind, port), Handler)
    print(json.dumps({'event': 'LISTENING', 'bind': bind, 'port': port}), flush=True)
    server.serve_forever()


def send_camera(go, port, token, topic, fps, quality, width):
    import cv2
    import rclpy
    from cv_bridge import CvBridge
    from sensor_msgs.msg import Image
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy

    class Camera(Node):
        def __init__(self):
            super().__init__('dpgr_wfd_live_view_client')
            self.bridge = CvBridge()
            self.last_capture = 0.0
            self.cv = threading.Condition()
            self.latest = None
            self.frames_seen = 0
            self.frames_sent = 0
            qos = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1,
                             reliability=ReliabilityPolicy.RELIABLE)
            self.create_subscription(Image, topic, self.on_image, qos)

        def on_image(self, msg):
            self.frames_seen += 1
            now = time.monotonic()
            if now - self.last_capture < 1 / fps:
                return
            self.last_capture = now
            image = self.bridge.imgmsg_to_cv2(msg, desired_encoding='bgr8')
            if image.shape[1] > width:
                scale = width / image.shape[1]
                image = cv2.resize(image, None, fx=scale, fy=scale)
            ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, quality])
            if not ok:
                return
            stamp = msg.header.stamp
            capture_ns = int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)
            with self.cv:
                self.latest = (encoded.tobytes(), capture_ns)
                self.cv.notify_all()

    rclpy.init()
    node = Camera()

    def sender():
        last = None
        while rclpy.ok():
            with node.cv:
                node.cv.wait_for(lambda: node.latest is not None and node.latest is not last,
                                 timeout=1)
                item = node.latest
            if item is None or item is last:
                continue
            last = item
            jpeg, stamp = item
            conn = http.client.HTTPConnection(go, port, timeout=3)
            try:
                conn.request('POST', '/frame', body=jpeg,
                             headers={'Content-Type': 'image/jpeg',
                                      'X-DPGR-Token': token,
                                      'X-Capture-Ns': str(stamp)})
                response = conn.getresponse()
                response.read()
                if response.status == 204:
                    node.frames_sent += 1
                else:
                    print(json.dumps({'event': 'POST_REJECTED', 'status': response.status}),
                          flush=True)
            except OSError as exc:
                print(json.dumps({'event': 'POST_FAILED', 'error': str(exc)}), flush=True)
            finally:
                conn.close()

    threading.Thread(target=sender, daemon=True).start()
    try:
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=1)
            print(json.dumps({'event': 'CAMERA_COUNTS', 'seen': node.frames_seen,
                              'sent': node.frames_sent, 'utc_ns': time.time_ns()}), flush=True)
    finally:
        node.destroy_node()
        rclpy.shutdown()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('role', choices=('server', 'go', 'client'))
    p.add_argument('--bind', default='10.77.1.1')
    p.add_argument('--go', '--destination', dest='go', default='10.77.1.1',
                   help='IP of the frame receiver; --go is a legacy alias')
    p.add_argument('--port', type=int, default=8088)
    token = p.add_mutually_exclusive_group(required=True)
    token.add_argument('--token', help='shared random token (legacy trials)')
    token.add_argument('--token-file', type=Path,
                       help='file containing the shared token; keeps it out of process arguments')
    p.add_argument('--topic', default='/robot5/oakd/rgb/preview/image_raw')
    p.add_argument('--fps', type=float, default=3)
    p.add_argument('--quality', type=int, default=70)
    p.add_argument('--width', type=int, default=320)
    a = p.parse_args()
    if a.token_file is not None:
        a.token = a.token_file.read_text(encoding='utf-8').strip()
    if len(a.token) < 16:
        p.error('token must contain at least 16 characters')
    if not 0 < a.fps <= 15 or not 1 <= a.quality <= 95 or not 64 <= a.width <= 1920:
        p.error('invalid camera rate, quality or width')
    if a.role in ('server', 'go'):
        serve_go(a.bind, a.port, a.token)
    else:
        send_camera(a.go, a.port, a.token, a.topic, a.fps, a.quality, a.width)


if __name__ == '__main__':
    main()
