#!/usr/bin/env python3
"""Capture one OAK-D RGB frame directly; save size metadata only."""
import argparse
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,time
try:
 import depthai as dai
 import cv2
 out={'depthai_version':dai.__version__,
      'available_devices':[str(d) for d in dai.Device.getAllAvailableDevices()]}
 pipeline=dai.Pipeline()
 cam=pipeline.create(dai.node.ColorCamera)
 cam.setPreviewSize(640,480)
 cam.setInterleaved(False)
 cam.setColorOrder(dai.ColorCameraProperties.ColorOrder.BGR)
 xout=pipeline.create(dai.node.XLinkOut)
 xout.setStreamName('rgb')
 cam.preview.link(xout.input)
 with dai.Device(pipeline) as device:
  q=device.getOutputQueue('rgb',maxSize=1,blocking=False)
  frame=q.get()
  image=frame.getCvFrame()
  ok,jpeg=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,80])
  if not ok:raise ValueError('JPEG encode failed')
  out['frame']={'width':int(image.shape[1]),'height':int(image.shape[0]),
                'channels':int(image.shape[2]),'raw_bytes':int(image.nbytes),
                'jpeg_quality':80,'jpeg_bytes':int(jpeg.nbytes),
                'capture_utc_ns':time.time_ns(),'method':'direct_depthai_preview'}
 print(json.dumps(out))
except Exception as e:
 print(json.dumps({'error':type(e).__name__,'detail':str(e)[:500]}))
'''

def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--out',type=Path,required=True)
 p.add_argument('--ip',default='10.11.57.175')
 a=p.parse_args();a.out.parent.mkdir(parents=True,exist_ok=True)
 password=getpass.getpass('SSH password: ')
 result=ssh_probe.probe(a.ip,'ubuntu',password,ROOT/'known_hosts')
 a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
