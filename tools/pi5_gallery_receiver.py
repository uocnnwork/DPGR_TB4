#!/usr/bin/env python3
"""Pi5-only WFD receiver: persistent photos plus the latest live video frame.

POST /frame accepts X-DPGR-Media-Type: photo or video-frame. Old senders
without that header remain video-frame senders. Photos are never overwritten;
only the latest video frame is retained, including across service restarts.
This is intentionally separate from the
TurtleBot receiver so that the Pi pilot does not change robot behavior.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import struct
import threading
import time
from urllib.parse import parse_qs, urlsplit
import zlib
from pi5_live_control import LiveSelection, ROBOTS


PAGE = """<!doctype html><html lang="vi"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DPGR WFD — ảnh và live video</title>
<style>body{font:16px "DejaVu Sans",Arial,sans-serif;background:#f5f7fb;color:#182536;max-width:1120px;
margin:20px auto;padding:0 16px}h1{font-size:1.6rem;text-align:center}h2{margin-top:0}
.panel{background:#fff;border:1px solid #d7e0e9;
border-radius:12px;padding:15px;box-shadow:0 2px 10px #1825360a}
#live-screen{width:100%;max-width:800px;aspect-ratio:16/9;background:#000;
border-radius:8px;overflow:hidden;margin:0 auto}#live-image{display:none;width:100%;height:100%;object-fit:contain}
#robots{display:flex;justify-content:center;gap:9px;flex-wrap:wrap;
max-width:800px;margin:0 auto 16px}
#robots button{min-width:68px;padding:9px 15px;border:1px solid #3b6695;
border-radius:8px;background:#fff;color:#244c78;font:600 15px "DejaVu Sans",Arial,sans-serif;cursor:pointer}
#robots button.active{background:#2765a8;color:#fff;border-color:#2765a8}
#robots button:disabled{opacity:.36;cursor:not-allowed;border-color:#aeb8c4;color:#677786}
#photos{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px}
@media(max-width:800px){#photos{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:520px){#photos{grid-template-columns:repeat(2,minmax(0,1fr))}}
figure{margin:0;background:#fff;border:1px solid #d7e0e9;border-radius:9px;
overflow:hidden;box-shadow:0 2px 8px #1825360a}
figure img{width:100%;height:185px;object-fit:contain;background:#f0f4f8;cursor:zoom-in}
figure img:focus-visible{outline:3px solid #2765a8;outline-offset:-3px}
figcaption{padding:9px 11px;color:#435467;font-size:.86rem}
#photos-title{margin-top:28px}
#more-photos{display:block;margin:18px auto 0;padding:9px 20px;border:1px solid #3b6695;
border-radius:8px;background:#fff;color:#244c78;font:600 15px "DejaVu Sans",Arial,sans-serif;cursor:pointer}
#more-photos[hidden]{display:none}#more-photos:disabled{opacity:.5;cursor:wait}
#stop-pilot{position:fixed;right:18px;top:18px;z-index:5;padding:9px 14px;
border:1px solid #ad4444;border-radius:8px;background:#fff;color:#902b2b;
font:600 14px "DejaVu Sans",Arial,sans-serif;cursor:pointer}
#photo-viewer{border:0;border-radius:10px;padding:12px;background:#fff;color:#182536;
max-width:min(94vw,1200px);max-height:94vh;box-shadow:0 12px 45px #18253655}
#photo-viewer::backdrop{background:#101a2bcc}
#photo-viewer img{display:block;height:min(450px,calc(94vh - 95px));width:auto;
max-width:calc(94vw - 24px);object-fit:contain;margin:auto}
#photo-viewer figcaption{max-width:1100px;overflow-wrap:anywhere}
#close-photo{display:block;margin:0 0 8px auto;border:1px solid #aeb8c4;border-radius:6px;
background:#fff;color:#182536;padding:5px 11px;cursor:pointer;font:inherit}</style>
<section id="live" class="panel"><h2>Video trực tiếp</h2>
<button id="stop-pilot" type="button" hidden>Kết thúc thực nghiệm</button>
<div id="robots" aria-label="Chọn camera trong cụm"></div>
<div id="live-screen"><img id="live-image" alt="Frame video mới nhất"></div></section>
<h2 id="photos-title">Ảnh đã nhận</h2>
<div id="photos"></div>
<button id="more-photos" type="button" hidden>Xem thêm</button>
<dialog id="photo-viewer" aria-label="Xem ảnh kích thước lớn">
<button id="close-photo" type="button" aria-label="Đóng ảnh">Đóng ×</button>
<img id="large-photo" alt=""><figcaption id="large-caption"></figcaption></dialog>
<script>
let lastId='0', oldestId=null, initialPhotosLoaded=false, refreshing=false;
let liveStarted=false, selected=null;
const knownPhotos=new Set();
const photos=document.getElementById('photos');
const morePhotos=document.getElementById('more-photos');
const stopButton=document.getElementById('stop-pilot');
stopButton.onclick=async()=>{
  if(!confirm('Kết thúc lượt thử và khôi phục mạng quản trị cho các thiết bị?'))return;
  stopButton.disabled=true;
  try{
    const response=await fetch('/pilot/stop',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({confirm:true})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Không gửi được lệnh dừng');
    stopButton.textContent='Đang khôi phục mạng…';
  }catch(e){alert(e.message);stopButton.disabled=false}
};
const liveImage=document.getElementById('live-image');
liveImage.onerror=()=>{liveStarted=false;liveImage.style.display='none'};
const viewer=document.getElementById('photo-viewer');
const largePhoto=document.getElementById('large-photo');
document.getElementById('close-photo').onclick=()=>viewer.close();
viewer.onclick=e=>{if(e.target===viewer)viewer.close()};
viewer.onclose=()=>{largePhoto.removeAttribute('src')};
function showPhoto(img,caption){
  largePhoto.src=img.src;largePhoto.alt=img.alt;
  document.getElementById('large-caption').textContent=caption;
  viewer.showModal();
}
const robotButtons={};
for(let n=1;n<=5;n++){
  const id='R'+n,button=document.createElement('button');
  button.textContent=id;button.disabled=true;button.type='button';
  button.onclick=async()=>{
    button.disabled=true;
    try{
      const result=await fetch('/select',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({robot_id:selected===id?null:id})});
      if(!result.ok)throw Error('Robot không còn trong cụm hoặc chưa sẵn sàng');
      await refresh();
    }catch(e){alert(e.message);await refresh();}
  };
  document.getElementById('robots').append(button);robotButtons[id]=button;
}
function addPhoto(item,atStart){
  if(knownPhotos.has(item.id))return;
  knownPhotos.add(item.id);
  const fig=document.createElement('figure'),img=document.createElement('img');
  img.src='/photo/'+item.id+'.'+item.ext; img.alt=item.filename||('Ảnh '+item.id);
  img.tabIndex=0;img.setAttribute('role','button');
  img.setAttribute('aria-label','Xem ảnh lớn: '+img.alt);
  const cap=document.createElement('figcaption');
  cap.textContent='Nguồn: '+item.source+' · '+(item.filename||('Ảnh #'+item.number))+' · '+new Date(item.received_ns/1e6)
    .toLocaleString('vi-VN')+' · '+Math.round(item.bytes/1024)+' KiB';
  img.onclick=()=>showPhoto(img,cap.textContent);
  img.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();showPhoto(img,cap.textContent)}};
  fig.append(img,cap);
  if(atStart)photos.prepend(fig);else photos.append(fig);
  if(oldestId===null||item.id<oldestId)oldestId=item.id;
  if(item.id>lastId)lastId=item.id;
}
morePhotos.onclick=async()=>{
  if(!oldestId||morePhotos.disabled)return;
  morePhotos.disabled=true;
  try{
    const response=await fetch('/photos?before='+oldestId+'&limit=50',{cache:'no-store'});
    if(!response.ok)throw Error('Không tải được ảnh cũ');
    const listing=await response.json();
    for(const item of listing.photos)addPhoto(item,false);
    morePhotos.hidden=!listing.has_older;
  }catch(e){console.error(e);alert(e.message)}
  finally{morePhotos.disabled=false}
};
async function refresh(){
  if(refreshing)return;
  refreshing=true;
  try {
    const [status, listing, peers]=await Promise.all([
      fetch('/status',{cache:'no-store'}).then(r=>r.json()),
      fetch(initialPhotosLoaded?'/photos?after='+lastId:'/photos?limit=50',
        {cache:'no-store'}).then(r=>r.json()),
      fetch('/peers',{cache:'no-store'}).then(r=>r.json())]);
    const available=new Set(peers.available);
    stopButton.hidden=!peers.group_id;
    for(const [id,button] of Object.entries(robotButtons)){
      button.disabled=!available.has(id);
      button.classList.toggle('active',peers.selected===id);
      button.setAttribute('aria-pressed',peers.selected===id?'true':'false');
    }
    if(selected!==peers.selected){
      selected=peers.selected;liveImage.src='';liveImage.style.display='none';liveStarted=false;
    }
    if(selected && status.video_ready && status.video_source===selected && !liveStarted){
      liveImage.src='/stream'; liveImage.style.display='block'; liveStarted=true;
    }
    for(const item of listing.photos)addPhoto(item,initialPhotosLoaded);
    if(!initialPhotosLoaded){
      initialPhotosLoaded=true;
      morePhotos.hidden=!listing.has_older;
    }
  } catch(e) {
    for(const button of Object.values(robotButtons))button.disabled=true;
    console.error('Không thể cập nhật nội dung:',e);
  } finally {
    refreshing=false;
  }
}
refresh();setInterval(refresh,1500);
</script></html>""".encode()


def raw_bgr8_to_png(data, width, height, step):
    """Lossless browser preview; the received WFD payload is retained unchanged."""
    scanlines = bytearray()
    for y in range(height):
        row = data[y * step:y * step + width * 3]
        scanlines.append(0)
        for i in range(0, len(row), 3):
            scanlines.extend((row[i + 2], row[i + 1], row[i]))
    def chunk(kind, payload):
        return (struct.pack('!I', len(payload)) + kind + payload +
                struct.pack('!I', zlib.crc32(kind + payload) & 0xffffffff))
    return (b'\x89PNG\r\n\x1a\n' +
            chunk(b'IHDR', struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(bytes(scanlines), 3)) +
            chunk(b'IEND', b''))


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.video_directory = self.directory.parent / 'video'
        self.video_directory.mkdir(parents=True, exist_ok=True)
        self.media_log = self.directory.parent / 'media-events.jsonl'
        self.lock = threading.Condition()
        self.photos = []
        for meta in sorted(self.directory.glob('*.json')):
            try:
                item = json.loads(meta.read_text())
                item.setdefault('ext', 'jpg')
                item.setdefault('filename', '')
                if (self.directory / (item['id'] + '.' + item['ext'])).is_file():
                    self.photos.append(item)
            except (OSError, ValueError, KeyError):
                pass
        self.video = None
        self.video_seq = 0
        self.video_bytes = 0
        self.last_video_ns = 0
        self.video_source = None
        meta_path = self.video_directory / 'latest.json'
        try:
            meta = json.loads(meta_path.read_text())
            is_raw = meta.get('format') == 'raw-bgr8'
            image_path = self.video_directory / ('latest.png' if is_raw else 'latest.jpg')
            data = image_path.read_bytes()
            if not (data.startswith(b'\x89PNG\r\n\x1a\n') if is_raw else
                    data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9')):
                raise ValueError('invalid cached video frame')
            stamp = int(meta['capture_ns'])
            received = int(meta['received_ns'])
            self.video = (data, stamp, received, 'image/png' if is_raw else 'image/jpeg')
            self.video_seq = max(1, int(meta.get('video_frames', 1)))
            self.video_bytes = int(meta.get('video_bytes', len(data)))
            self.last_video_ns = received
            self.video_source = meta.get('source')
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _log_media(self, media_type, source, size, stamp, received, run_id, group_id):
        row = {'event': 'OBSERVER_MEDIA_RX', 'media_type': media_type,
               'media_class': 'observer_photo' if media_type == 'photo' else 'observer_video',
               'source': source, 'bytes': size, 'capture_ns': stamp,
               'received_ns': received, 'run_id': run_id, 'group_id': group_id}
        with self.media_log.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row, separators=(',', ':')) + '\n')

    def add(self, data, stamp, media_type, source, ext, filename,
            run_id=None, group_id=None):
        with self.lock:
            now = time.time_ns()
            if media_type == 'photo':
                identity = str(now)
                while (self.directory / (identity + '.' + ext)).exists():
                    identity = str(int(identity) + 1)
                image_path = self.directory / (identity + '.' + ext)
                temp_path = self.directory / (identity + '.' + ext + '.part')
                temp_path.write_bytes(data)
                temp_path.replace(image_path)
                item = {'id': identity, 'number': len(self.photos) + 1,
                        'source': source, 'ext': ext, 'filename': filename,
                        'capture_ns': stamp, 'received_ns': now, 'bytes': len(data),
                        'run_id': run_id, 'group_id': group_id}
                (self.directory / (identity + '.json')).write_text(json.dumps(item) + '\n')
                self.photos.append(item)
            else:
                image_path = self.video_directory / 'latest.jpg'
                for stale in ('latest.raw', 'latest.png'):
                    (self.video_directory / stale).unlink(missing_ok=True)
                temp_image = self.video_directory / 'latest.jpg.part'
                temp_image.write_bytes(data)
                temp_image.replace(image_path)
                meta_path = self.video_directory / 'latest.json'
                temp_meta = self.video_directory / 'latest.json.part'
                temp_meta.write_text(json.dumps({
                    'capture_ns': stamp, 'received_ns': now,
                    'video_frames': self.video_seq + 1,
                    'video_bytes': self.video_bytes + len(data),
                    'source': source}) + '\n')
                temp_meta.replace(meta_path)
                self.video = (data, stamp, now, 'image/jpeg')
                self.video_seq += 1
                self.video_bytes += len(data)
                self.last_video_ns = now
                self.video_source = source
                self.lock.notify_all()
            self._log_media(media_type, source, len(data), stamp, now,
                            run_id, group_id)

    def add_raw(self, data, stamp, media_type, source, filename, width, height, step,
                run_id=None, group_id=None):
        png = raw_bgr8_to_png(data, width, height, step)
        with self.lock:
            now = time.time_ns()
            if media_type == 'photo':
                identity = str(now)
                while (self.directory / (identity + '.raw')).exists():
                    identity = str(int(identity) + 1)
                (self.directory / (identity + '.raw')).write_bytes(data)
                (self.directory / (identity + '.png')).write_bytes(png)
                item = {'id': identity, 'number': len(self.photos) + 1,
                        'source': source, 'ext': 'png', 'filename': filename,
                        'capture_ns': stamp, 'received_ns': now, 'bytes': len(data),
                        'run_id': run_id, 'group_id': group_id,
                        'format': 'raw-bgr8', 'width': width, 'height': height,
                        'step': step, 'sha256': hashlib.sha256(data).hexdigest()}
                (self.directory / (identity + '.json')).write_text(json.dumps(item) + '\n')
                self.photos.append(item)
            else:
                (self.video_directory / 'latest.raw').write_bytes(data)
                (self.video_directory / 'latest.png').write_bytes(png)
                (self.video_directory / 'latest.jpg').unlink(missing_ok=True)
                (self.video_directory / 'latest.json').write_text(json.dumps({
                    'capture_ns': stamp, 'received_ns': now,
                    'video_frames': self.video_seq + 1,
                    'video_bytes': self.video_bytes + len(data),
                    'source': source, 'format': 'raw-bgr8',
                    'width': width, 'height': height, 'step': step,
                    'sha256': hashlib.sha256(data).hexdigest()}) + '\n')
                self.video = (png, stamp, now, 'image/png')
                self.video_seq += 1
                self.video_bytes += len(data)
                self.last_video_ns = now
                self.video_source = source
                self.lock.notify_all()
            self._log_media(media_type, source, len(data), stamp, now,
                            run_id, group_id)

    def clear_video(self):
        with self.lock:
            self.video = None
            self.video_source = None
            self.video_seq += 1
            for name in ('latest.jpg', 'latest.png', 'latest.raw', 'latest.json'):
                (self.video_directory / name).unlink(missing_ok=True)
            self.lock.notify_all()

    def status(self):
        with self.lock:
            age = ((time.time_ns() - self.last_video_ns) / 1e9
                   if self.last_video_ns else None)
            return {'photos': len(self.photos), 'video_frames': self.video_seq,
                    'video_bytes': self.video_bytes,
                    'video_ready': self.video is not None,
                    'video_source': self.video_source,
                    'last_video_age_s': round(age, 3) if age is not None else None}

    def list_photos(self, after=None, before=None, limit=50):
        with self.lock:
            if after is not None:
                return {'photos': [item for item in self.photos if item['id'] > after],
                        'has_older': False}
            eligible = (item for item in reversed(self.photos)
                        if before is None or item['id'] < before)
            page = []
            for item in eligible:
                page.append(item)
                if len(page) > limit:
                    break
            return {'photos': page[:limit], 'has_older': len(page) > limit}

    def wait_video(self, seq):
        with self.lock:
            self.lock.wait_for(lambda: self.video_seq > seq, timeout=10)
            return self.video_seq, self.video


def serve(bind, port, token, directory, gateway_state):
    store = Store(directory)
    selection = LiveSelection(gateway_state, token)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def reply(self, content, mime, code=200):
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            if self.path == '/pilot/stop':
                if self.client_address[0] not in ('192.168.250.1', '127.0.0.1'):
                    self.send_error(403, 'wired control only')
                    return
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if self.headers.get('Content-Type') != 'application/json' or not 2 <= size <= 80:
                        raise ValueError('invalid request')
                    if json.loads(self.rfile.read(size)) != {'confirm': True}:
                        raise ValueError('confirmation missing')
                    state = json.loads(Path(gateway_state).read_text())
                    run_id = state.get('run_id')
                    if (not state.get('manual_stop') or not state.get('group_interface') or
                            not isinstance(run_id, str) or
                            not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id)):
                        raise ValueError('no active manual-stop pilot')
                    request_path = Path(gateway_state).parent / 'pi5-stop-request.json'
                    temp_path = request_path.with_suffix('.part')
                    temp_path.write_text(json.dumps({'run_id': run_id}) + '\n')
                    temp_path.replace(request_path)
                except (OSError, ValueError, TypeError) as exc:
                    self.reply(json.dumps({'error': str(exc)}).encode(), 'application/json', 409)
                    return
                self.reply(json.dumps({'stopping': True, 'run_id': run_id}).encode(),
                           'application/json')
                return
            if self.path == '/select':
                try:
                    size = int(self.headers.get('Content-Length', '0'))
                    if self.headers.get('Content-Type') != 'application/json' or not 2 <= size <= 100:
                        raise ValueError('invalid selection body')
                    rid = json.loads(self.rfile.read(size)).get('robot_id')
                    if rid is not None and rid not in ROBOTS:
                        raise ValueError('unknown robot')
                    result = selection.select(rid)
                    store.clear_video()
                except (ValueError, OSError) as exc:
                    self.reply(json.dumps({'error': str(exc)}).encode(), 'application/json', 409)
                    return
                self.reply(json.dumps(result).encode(), 'application/json')
                return
            if self.path not in ('/frame', '/raw-frame') or self.headers.get('X-DPGR-Token') != token:
                self.send_error(403)
                return
            media_type = self.headers.get('X-DPGR-Media-Type', 'video-frame')
            source = self.headers.get('X-DPGR-Source', 'unknown')
            if media_type == 'video-frame' and source in ROBOTS and not selection.accepts(
                    source, self.headers.get('X-DPGR-Run-Id'),
                    self.headers.get('X-DPGR-Group-Id')):
                self.send_error(403, 'robot is not the selected in-group camera')
                return
            if (media_type == 'photo' and source in ROBOTS and
                    self.headers.get('X-DPGR-Run-Id') and
                    self.headers.get('X-DPGR-Group-Id')):
                roster = selection.roster()
                if (not roster or roster['run_id'] != self.headers['X-DPGR-Run-Id'] or
                        roster['group_id'] != self.headers['X-DPGR-Group-Id'] or
                        source not in roster['members']):
                    self.send_error(403, 'photo source is outside observer group')
                    return
            content_type = self.headers.get('Content-Type', '')
            filename = self.headers.get('X-DPGR-Filename', '')
            raw = self.path == '/raw-frame'
            if media_type not in ('photo', 'video-frame'):
                self.send_error(400, 'unknown media type')
                return
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', source):
                self.send_error(400, 'invalid source')
                return
            if filename and not re.fullmatch(r'[A-Za-z0-9_.-]{1,120}', filename):
                self.send_error(400, 'invalid filename')
                return
            if (raw and content_type != 'application/octet-stream' or
                    not raw and (content_type not in ('image/jpeg', 'image/png') or
                                 media_type == 'video-frame' and content_type != 'image/jpeg')):
                self.send_error(415, 'unsupported image type')
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                stamp = int(self.headers.get('X-Capture-Ns', '0'))
            except ValueError:
                self.send_error(400)
                return
            if not 4 <= size <= (4_000_000 if raw else 1_000_000) or stamp <= 0:
                self.send_error(413)
                return
            if raw:
                try:
                    width = int(self.headers['X-Frame-Width'])
                    height = int(self.headers['X-Frame-Height'])
                    step = int(self.headers['X-Frame-Step'])
                    if (self.headers.get('X-Frame-Encoding') != 'bgr8' or
                            not 1 <= width <= 2048 or not 1 <= height <= 2048 or
                            not width * 3 <= step <= width * 3 + 1024 or
                            size != step * height):
                        raise ValueError('invalid RAW dimensions')
                except (ValueError, TypeError, KeyError):
                    self.send_error(400, 'invalid RAW metadata')
                    return
            data = self.rfile.read(size)
            if len(data) != size or not raw and not (
                    content_type == 'image/jpeg' and data.startswith(b'\xff\xd8')
                    and data.endswith(b'\xff\xd9') or
                    content_type == 'image/png' and data.startswith(b'\x89PNG\r\n\x1a\n')
                    and data.endswith(b'\x00\x00\x00\x00IEND\xaeB`\x82')):
                self.send_error(400)
                return
            ext = 'png' if content_type == 'image/png' else 'jpg'
            if media_type == 'video-frame' and source in ROBOTS and not selection.accepts(
                    source, self.headers.get('X-DPGR-Run-Id'),
                    self.headers.get('X-DPGR-Group-Id')):
                self.send_error(403, 'camera selection changed')
                return
            if raw:
                store.add_raw(data, stamp, media_type, source, filename,
                              width, height, step,
                              self.headers.get('X-DPGR-Run-Id'),
                              self.headers.get('X-DPGR-Group-Id'))
            else:
                store.add(data, stamp, media_type, source, ext, filename,
                          self.headers.get('X-DPGR-Run-Id'),
                          self.headers.get('X-DPGR-Group-Id'))
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == '/':
                self.reply(PAGE, 'text/html; charset=utf-8')
            elif url.path == '/observer':
                try:
                    observer_state = json.loads(Path(gateway_state).read_text())
                    go_address = (observer_state.get('go_address', '10.77.1.1')
                                  if observer_state.get('transport') == 'ethernet'
                                  else '10.77.1.1')
                except (OSError, ValueError):
                    go_address = '10.77.1.1'
                if (self.client_address[0] != go_address or
                        self.headers.get('X-DPGR-Token') != token):
                    self.send_error(403)
                    return
                row = selection.roster()
                self.reply(json.dumps({key: row[key] for key in
                                      ('run_id', 'go_id', 'group_id')}).encode()
                           if row else b'{}', 'application/json', 200 if row else 409)
            elif url.path == '/status':
                self.reply(json.dumps(store.status()).encode(), 'application/json')
            elif url.path == '/peers':
                before = selection.selected
                peers = selection.peers()
                if before and not peers['selected']:
                    store.clear_video()
                self.reply(json.dumps(peers).encode(), 'application/json')
            elif url.path == '/photos':
                query = parse_qs(url.query)
                after = query.get('after', [None])[0]
                before = query.get('before', [None])[0]
                limit = query.get('limit', ['50'])[0]
                if (after is not None and before is not None or
                        any(value is not None and not re.fullmatch(r'[0-9]{1,20}', value)
                            for value in (after, before)) or
                        not re.fullmatch(r'[0-9]{1,3}', limit) or
                        not 1 <= int(limit) <= 100):
                    self.send_error(400)
                    return
                self.reply(json.dumps(store.list_photos(after, before, int(limit))).encode(),
                           'application/json')
            elif re.fullmatch(r'/photo/[0-9]{18,20}\.(jpg|png)', url.path):
                image = store.directory / url.path.rsplit('/', 1)[-1]
                if not image.is_file():
                    self.send_error(404)
                    return
                self.reply(image.read_bytes(),
                           'image/png' if image.suffix == '.png' else 'image/jpeg')
            elif url.path == '/stream':
                self.send_response(200)
                self.send_header('Content-Type',
                                 'multipart/x-mixed-replace; boundary=dpgr')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                seq = 0
                try:
                    while True:
                        new_seq, video = store.wait_video(seq)
                        if new_seq <= seq:
                            continue
                        seq = new_seq
                        if video is None:
                            continue
                        frame, stamp, received, mime = video
                        header = (f'--dpgr\r\nContent-Type: {mime}\r\n'
                                  f'Content-Length: {len(frame)}\r\n'
                                  f'X-Frame-Sequence: {seq}\r\n'
                                  f'X-Capture-Ns: {stamp}\r\n'
                                  f'X-GO-Received-Ns: {received}\r\n\r\n').encode()
                        self.wfile.write(header + frame + b'\r\n')
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
            else:
                self.send_error(404)

        def log_message(self, fmt, *args):
            print(json.dumps({'utc_ns': time.time_ns(), 'http': fmt % args}), flush=True)

    server = ThreadingHTTPServer((bind, port), Handler)
    print(json.dumps({'event': 'LISTENING', 'bind': bind, 'port': port,
                      'photo_directory': str(directory)}), flush=True)
    server.serve_forever()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--bind', default='0.0.0.0')
    p.add_argument('--port', type=int, default=8088)
    p.add_argument('--token-file', type=Path, required=True)
    p.add_argument('--photo-dir', type=Path,
                   default=Path('/home/pi5/DPGR_TB4/media/photos'))
    p.add_argument('--gateway-state', type=Path,
                   default=Path('/home/pi5/DPGR_TB4/state/pi5-wfd-gateway.json'))
    a = p.parse_args()
    token = a.token_file.read_text().strip()
    if len(token) < 16:
        p.error('token must contain at least 16 characters')
    serve(a.bind, a.port, token, a.photo_dir, a.gateway_state)


if __name__ == '__main__':
    main()
