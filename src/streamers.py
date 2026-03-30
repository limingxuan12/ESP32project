import cv2
import numpy as np
import requests
import serial
import time

def send_wifi_command(ip, command):
    """发送 WiFi 控制命令 (如开灯关灯)"""
    try:
        url = f"http://{ip}/control?cmd={command}"
        requests.get(url, timeout=1)
        print(f"WiFi Command: {url}")
    except Exception as e:
        print(f"WiFi Control Error: {e}")

def stream_wifi_frames(ip, check_running_func):
    """
    WiFi 视频流生成器。
    yield: cv2 image frame
    """
    stream_url = f"http://{ip}/stream"
    try:
        print(f"Connecting to {stream_url}...")
        res = requests.get(stream_url, stream=True, timeout=5)
        
        if res.status_code == 200:
            print("Stream connected.")
            bytes_data = b''
            for chunk in res.iter_content(chunk_size=1024):
                if not check_running_func():
                    break
                bytes_data += chunk
                # MJPEG 寻找帧头帧尾
                a = bytes_data.find(b'\xff\xd8')
                b = bytes_data.find(b'\xff\xd9')
                
                if a != -1 and b != -1:
                    jpg = bytes_data[a:b+2]
                    bytes_data = bytes_data[b+2:]
                    
                    try:
                        frame = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
                        if frame is not None:
                            yield frame
                    except Exception as e:
                         print(f"Decode error: {e}")
        else:
            print(f"WiFi connection failed: {res.status_code}")
            
    except Exception as e:
        print(f"WiFi Stream Error: {e}")

class SerialCamera:
    def __init__(self):
        self.serial_inst = None

    def open(self, port):
        try:
            self.serial_inst = serial.Serial(port, 115200, timeout=2)
            print(f"Serial {port} opened.")
            return True
        except Exception as e:
            print(f"Serial Open Error: {e}")
            return False

    def close(self):
        if self.serial_inst:
            self.serial_inst.close()
            self.serial_inst = None

    def is_open(self):
        return self.serial_inst is not None and self.serial_inst.is_open

    def send_command(self, cmd_str):
        if self.is_open():
            self.serial_inst.write(cmd_str.encode())
            print(f"Serial Command: {cmd_str.strip()}")

    def get_frame(self):
        """
        主动请求一帧图像
        """
        if not self.is_open():
            return None
            
        try:
            self.serial_inst.write(b'G\n') # 发送获取图像命令
            
            line = self.serial_inst.readline().decode('utf-8', errors='ignore').strip()
            if line.startswith("IMG:"):
                # 解析大小
                try:
                    size = int(line.split(":")[1])
                except ValueError:
                    return None

                img_data = self.serial_inst.read(size)
                
                if len(img_data) == size:
                    nparr = np.frombuffer(img_data, np.uint8)
                    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    return frame
        except Exception as e:
            print(f"Serial Frame Error: {e}")
        
        return None
