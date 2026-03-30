import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
import cv2
import threading
import requests
import serial
import serial.tools.list_ports
import numpy as np
import time
from pyzbar.pyzbar import decode, ZBarSymbol
import io
import re

# 导入 PaddleOCR
try:
    from paddleocr import PaddleOCR
    import os
    # 禁用 PaddleOCR 的模型源检查，加快启动
    os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
    
    ocr_engine = PaddleOCR(
    text_detection_model_name="PP-OCRv5_mobile_det",
    text_recognition_model_name="PP-OCRv5_mobile_rec",
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False) # 更换 PP-OCRv5_mobile 模型
except ImportError:
    ocr_engine = None
    print("PaddleOCR not installed or import failed.")

# 尝试导入 pytesseract，作为备用或遗留
try:
    import pytesseract
    # Windows下通常需要手动指定路径，请根据实际安装位置修改
    # pytesseract.pytesseract.tesseract_cmd = r"D:\Tesseract-OCR\tesseract.exe"
except ImportError:
    pytesseract = None


class CameraHostApp:
    def __init__(self, root):
        self.root = root
        self.root.title("ESP32-S3 Camera Host (Wi-Fi/Serial)")
        self.root.geometry("1000x700")

        # --- 状态变量 ---
        self.is_running = False
        self.connection_mode = tk.StringVar(value="WiFi") # "WiFi" or "Serial"
        self.serial_port_var = tk.StringVar()
        self.wifi_ip_var = tk.StringVar(value="192.168.x.x") # 替换为实际 IP
        self.current_frame = None
        self.last_code_data = ""
        self.serial_inst = None

        # --- GUI 布局 ---
        self.create_controls()
        self.create_display()

    def create_controls(self):
        control_frame = ttk.LabelFrame(self.root, text="设置与控制", padding=10)
        control_frame.pack(side=tk.LEFT, fill=tk.Y, padx=5, pady=5)

        # 连接模式选择
        ttk.Label(control_frame, text="连接方式:").pack(anchor=tk.W, pady=2)
        ttk.Radiobutton(control_frame, text="WiFi (HTTP)", variable=self.connection_mode, value="WiFi", command=self.update_ui_state).pack(anchor=tk.W)
        ttk.Radiobutton(control_frame, text="Serial (USB)", variable=self.connection_mode, value="Serial", command=self.update_ui_state).pack(anchor=tk.W)

        # WiFi 设置
        self.wifi_frame = ttk.Frame(control_frame)
        self.wifi_frame.pack(fill=tk.X, pady=10)
        ttk.Label(self.wifi_frame, text="ESP32 IP 地址:").pack(anchor=tk.W)
        ttk.Entry(self.wifi_frame, textvariable=self.wifi_ip_var).pack(fill=tk.X)

        # Serial 设置
        self.serial_frame = ttk.Frame(control_frame)
        # self.serial_frame.pack(fill=tk.X, pady=10) # 默认隐藏，根据选择显示
        ttk.Label(self.serial_frame, text="串口号:").pack(anchor=tk.W)
        self.port_combo = ttk.Combobox(self.serial_frame, textvariable=self.serial_port_var)
        self.port_combo.pack(fill=tk.X)
        self.refresh_ports()
        ttk.Button(self.serial_frame, text="刷新串口", command=self.refresh_ports).pack(fill=tk.X, pady=2)

        # 启动/停止按钮
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        self.btn_start = ttk.Button(control_frame, text="开始接收画面", command=self.toggle_stream)
        self.btn_start.pack(fill=tk.X, pady=5)

        # 灯光控制
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(control_frame, text="补光灯控制:").pack(anchor=tk.W)
        ttk.Button(control_frame, text="开灯 (ON)", command=lambda: self.control_lamp(True)).pack(fill=tk.X, pady=2)
        ttk.Button(control_frame, text="关灯 (OFF)", command=lambda: self.control_lamp(False)).pack(fill=tk.X, pady=2)

        # 识别结果显示
        ttk.Separator(control_frame, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=10)
        ttk.Label(control_frame, text="最新识别结果:").pack(anchor=tk.W)
        self.lbl_result = tk.Text(control_frame, height=5, width=25)
        self.lbl_result.pack(fill=tk.X, pady=2)

        self.update_ui_state() # 初始化 UI 状态

    def create_display(self):
        display_frame = ttk.LabelFrame(self.root, text="实时监控", padding=10)
        display_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        self.lbl_video = ttk.Label(display_frame, text="等待连接...", anchor=tk.CENTER)
        self.lbl_video.pack(fill=tk.BOTH, expand=True)

    def update_ui_state(self):
        mode = self.connection_mode.get()
        if mode == "WiFi":
            self.wifi_frame.pack(fill=tk.X, pady=10)
            self.serial_frame.pack_forget()
        else:
            self.wifi_frame.pack_forget()
            self.serial_frame.pack(fill=tk.X, pady=10)

    def refresh_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        self.port_combo['values'] = ports
        if ports:
            self.port_combo.current(0)

    def toggle_stream(self):
        if not self.is_running:
            self.is_running = True
            self.btn_start.config(text="停止接收")
            # 启动线程
            self.thread = threading.Thread(target=self.video_loop, daemon=True)
            self.thread.start()
        else:
            self.is_running = False
            self.btn_start.config(text="开始接收画面")
            if self.serial_inst:
                self.serial_inst.close()

    def control_lamp(self, state):
        mode = self.connection_mode.get()
        cmd = "on" if state else "off"
        
        try:
            if mode == "WiFi":
                ip = self.wifi_ip_var.get()
                url = f"http://{ip}/control?cmd={cmd}"
                requests.get(url, timeout=1)
                print(f"WiFi Command: {url}")
            else:
                if self.serial_inst and self.serial_inst.is_open:
                    cmd_str = "L1\n" if state else "L0\n"
                    self.serial_inst.write(cmd_str.encode())
                    print(f"Serial Command: {cmd_str.strip()}")
                else:
                    messagebox.showwarning("提示", "串口未连接，请先点击'开始接收画面'")
        except Exception as e:
            print(f"Control Error: {e}")

    def video_loop(self):
        mode = self.connection_mode.get()
        
        if mode == "WiFi":
            self.stream_wifi()
        else:
            self.stream_serial()

    def stream_wifi(self):
        ip = self.wifi_ip_var.get()
        stream_url = f"http://{ip}/stream"
        
        try:
            print(f"Connecting to {stream_url}...")
            # stream=True 允许我们逐块读取响应
            res = requests.get(stream_url, stream=True, timeout=5)
            
            if res.status_code == 200:
                print("Stream connected.")
                bytes_data = b''
                for chunk in res.iter_content(chunk_size=1024):
                    if not self.is_running: break
                    bytes_data += chunk
                    # MJPEG 流中，每帧图像以 FF D8 开头，FF D9 结尾
                    a = bytes_data.find(b'\xff\xd8')
                    b = bytes_data.find(b'\xff\xd9')
                    
                    if a != -1 and b != -1:
                        jpg = bytes_data[a:b+2]
                        bytes_data = bytes_data[b+2:]
                        
                        try:
                            # 解码图像
                            frame = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
                            if frame is not None:
                                self.process_and_show_frame(frame)
                        except Exception as e:
                            print(f"Decode error: {e}")
            else:
                self.root.after(0, lambda: messagebox.showerror("错误", f"连接失败: {res.status_code}"))
                self.is_running = False
                self.root.after(0, lambda: self.btn_start.config(text="开始接收画面"))

        except Exception as e:
            print(f"WiFi Stream Error: {e}")
            self.is_running = False
            self.root.after(0, lambda: self.btn_start.config(text="开始接收画面"))

    def stream_serial(self):
        port = self.serial_port_var.get()
        try:
            self.serial_inst = serial.Serial(port, 115200, timeout=2)
            print(f"Serial {port} opened.")
            
            while self.is_running:
                # 串口模式下，我们主动请求图片
                self.serial_inst.write(b'G\n') # 发送获取图像命令
                
                # 读取响应头
                line = self.serial_inst.readline().decode('utf-8', errors='ignore').strip()
                if line.startswith("IMG:"):
                    size = int(line.split(":")[1])
                    # 读取图像数据
                    img_data = self.serial_inst.read(size)
                    
                    if len(img_data) == size:
                        try:
                            nparr = np.frombuffer(img_data, np.uint8)
                            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                            if frame is not None:
                                self.process_and_show_frame(frame)
                        except Exception as e:
                            print(f"Serial Decode Error: {e}")
                
                # 控制刷新率，避免串口堵塞
                # time.sleep(0.05) 
                
        except Exception as e:
            print(f"Serial Error: {e}")
        finally:
            self.is_running = False
            self.root.after(0, lambda: self.btn_start.config(text="开始接收画面"))
            if self.serial_inst:
                self.serial_inst.close()

    def process_and_show_frame(self, frame):
        # 结果列表
        detected_barcodes = []
        decoded_objects = []
        potential_regions = [] # 存储形态学找到的候选区域 (box points 对)

        # =========================================================
        # 第一阶段：形态学定位 (画出完美的框) - 参考 CSDN 方案
        # =========================================================
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

            # 1.高斯平滑
            blur = cv2.GaussianBlur(gray, (5, 5), 0)

            # 2.计算梯度 (Sobel算子)，只要水平方向的梯度 (通过 dx=1, dy=0)
            # 因为条形码通常是竖条纹，水平方向变化剧烈
            gradX = cv2.Sobel(blur, ddepth=cv2.CV_32F, dx=1, dy=0, ksize=-1)
            gradY = cv2.Sobel(blur, ddepth=cv2.CV_32F, dx=0, dy=1, ksize=-1)
            
            # 减去y方向梯度，保留纯水平高频信号
            gradient = cv2.subtract(gradX, gradY)
            gradient = cv2.convertScaleAbs(gradient)

            # 3.去噪 (再次模糊)
            blurred = cv2.blur(gradient, (9, 9))
            
            # 4.二值化
            (_, thresh) = cv2.threshold(blurred, 225, 255, cv2.THRESH_BINARY) 

            # 5.闭运算 (填充条形码内部缝隙)
            # kernel宽度要大(21)，高度要小(7)，因为要连起横向的条纹
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (21, 7))
            closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel)

            # 6.腐蚀和膨胀 (去除孤立噪点，修整形状)
            closed = cv2.erode(closed, None, iterations=4)
            closed = cv2.dilate(closed, None, iterations=4)

            # 7.寻找轮廓
            cnts, _ = cv2.findContours(closed.copy(), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            
            # 过滤掉太小的轮廓
            for c in cnts:
                # 计算旋转矩形
                rect = cv2.minAreaRect(c)
                box = cv2.boxPoints(rect) 
                # box = np.int0(box) # numpy 版本兼容性问题，改用 int32
                box = np.int32(box) 

                # 面积过滤
                area = cv2.contourArea(c)
                if area > 1000: # 面积阈值，太小的噪点不要
                    potential_regions.append(box)
                    # 先画个蓝色的框，表示"疑似条形码"
                    cv2.drawContours(frame, [box], -1, (255, 0, 0), 2)

        except Exception as e:
            print(f"Morphology Error: {e}")

        # =========================================================
        # 第二阶段：zbar 解码 (获取内容)
        # =========================================================
        
        # 定义需要识别的码制
        symbols = [
            ZBarSymbol.QRCODE,
            ZBarSymbol.CODE128, 
            ZBarSymbol.CODE39,
            ZBarSymbol.EAN13,
            ZBarSymbol.EAN8,
            ZBarSymbol.UPCA,
            ZBarSymbol.UPCE,
            ZBarSymbol.I25
        ]
        
        # 之前的图像预处理流水线
        images_to_try = [gray]
        
        # 简单的自适应二值化还是有必要的，作为补充
        thresh_gauss = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 21, 5)
        images_to_try.append(thresh_gauss)

        for img in images_to_try:
            objs = decode(img, symbols=symbols)
            if objs:
                decoded_objects = objs
                break

        try:
            for obj in decoded_objects:
                code_data = obj.data.decode("utf-8")
                code_type = obj.type
                
                final_x, final_y, final_w, final_h = 0, 0, 0, 0
                box_to_draw = None
                
                # 在图像上画框
                if obj.type == 'QRCODE':
                     # 二维码通常 polygon 比较准
                     pts = np.array([obj.polygon], np.int32)
                     pts = pts.reshape((-1, 1, 2))
                     cv2.polylines(frame, [pts], True, (0, 255, 0), 3)
                     
                     x, y, w, h = obj.rect
                     final_x, final_y, final_w, final_h = x, y, w, h
                else:
                     # 一维条形码逻辑优化：
                     # ZBar 返回的 rect 可能非常扁平(扫描线)，导致视觉效果差且 OCR 区域错误。
                     # 我们尝试将 ZBar 的识别结果映射到形态学找到的"完美矩形"上。
                     
                     zbar_x, zbar_y, zbar_w, zbar_h = obj.rect
                     zbar_center = (zbar_x + zbar_w / 2.0, zbar_y + zbar_h / 2.0)
                     
                     matched_box = None
                     # 遍历所有形态学候选框，检查 ZBar 中心点是否在框内
                     for poly_box in potential_regions:
                         # pointPolygonTest: 返回正值表示在内部，负值在外部，0在边界
                         if cv2.pointPolygonTest(poly_box, zbar_center, False) >= 0:
                             matched_box = poly_box
                             break
                     
                     if matched_box is not None:
                         # 命中了形态学框！使用这个完美的框来显示和计算 OCR
                         cv2.drawContours(frame, [matched_box], -1, (0, 255, 0), 3) # 绿色表示解码成功
                         # 获取该旋转矩形的正外接矩形，用于后续 OCR 坐标计算
                         final_x, final_y, final_w, final_h = cv2.boundingRect(matched_box)
                     else:
                         # 未命中 (形态学可能漏检)，回退到 ZBar 原始框
                         # 如果高度太小 (扫描线)，手动扩展高度以便视觉更友好
                         final_x, final_y, final_w, final_h = zbar_x, zbar_y, zbar_w, zbar_h
                         if final_h < 10: 
                             final_h = 50 # 强制给一个可视高度
                             final_y = max(0, final_y - 25) # 居中扩展
                         
                         cv2.rectangle(frame, (final_x, final_y), (final_x + final_w, final_y + final_h), (0, 255, 0), 2)
                     
                     
                     # --- 新增步骤：OCR 数字校验 (针对下方文字) ---
                     # 优先使用 PaddleOCR，如果未安装则跳过
                     if ocr_engine: 
                        try:
                            # 1. 定义感兴趣区域 (ROI)：条码下方区域
                            # 经验值：假设文字区域高度约为条码高度的 0.6 倍，并且不小于 20 像素
                            roi_h = max(20, int(final_h * 0.6))
                            roi_y = final_y + final_h
                            
                            # 获取图像尺寸
                            img_h, img_w = frame.shape[:2]
                            
                            # 严格的边界检查和截取
                            # 确保 Y 轴在图像内
                            if roi_y < img_h:
                                # 计算实际结束坐标 (不超过图像底部)
                                y_end = min(roi_y + roi_h, img_h)
                                # 计算实际宽度并限制在图像内
                                x_start = max(0, final_x)
                                x_end = min(final_x + final_w, img_w)
                                
                                # 只有当区域有效且面积足够时才继续
                                if (y_end > roi_y) and (x_end > x_start):
                                    # 截取 ROI (重要：使用彩色图，防止 PaddleOCR 内部解包错误 expected 3, got 2)
                                    roi = frame[roi_y:y_end, x_start:x_end]
                                    roi_gray = gray[roi_y:y_end, x_start:x_end]
                                    
                                    # 安全检查：再次确认 roi 不为空
                                    if roi.size > 0:
                                        # 2. 模糊度检测 (Laplacian 方差，需要用灰度图)
                                        # 值越小越模糊。通常 < 100 认为模糊
                                        variance = cv2.Laplacian(roi_gray, cv2.CV_64F).var()
                                        is_blurry = variance < 50 # 阈值可调
                                        
                                        # 3. 执行 PaddleOCR
                                        # 注意：新版 PaddleOCR 推荐使用 predict 接口，ocr 接口可能报 unpack 错误
                                        ocr_text = ""
                                        try:
                                            # predict 可能返回生成器，转换为列表方便处理
                                            ocr_results = list(ocr_engine.predict(roi))
                                            
                                            if ocr_results:
                                                for res in ocr_results:
                                                    # 尝试属性反问 (PaddleX 3.0+ 风格)
                                                    if hasattr(res, 'rec_texts') and res.rec_texts:
                                                        # rec_texts 是一个列表
                                                        ocr_text += "".join([str(t) for t in res.rec_texts])
                                                    
                                                    # 尝试字典访问 (旧风格或 JSON 风格)
                                                    elif isinstance(res, dict):
                                                        if 'rec_texts' in res:
                                                            ocr_text += "".join([str(t) for t in res['rec_texts']])
                                                        elif 'res' in res: # 嵌套结构
                                                            inner = res.get('res', {})
                                                            if isinstance(inner, dict):
                                                                ocr_text += "".join([str(t) for t in inner.get('rec_texts', [])])
                                                    
                                                    # 尝试标准列表结构 (旧版 ocr 接口返回风格，以防 predict 返回这种结构)
                                                    elif isinstance(res, list):
                                                        for line in res:
                                                            if isinstance(line, list) and len(line) >= 2:
                                                                text_elem = line[1]
                                                                if isinstance(text_elem, (list, tuple)) and len(text_elem) > 0:
                                                                    ocr_text += str(text_elem[0])
                                            
                                            ocr_text = ocr_text.strip()

                                        except Exception as e_predict:
                                            print(f"PaddleOCR predict warning/error: {e_predict}")
                                            # 如果 predict 失败，尝试回退到旧接口 (仅做最后尝试)
                                            if not ocr_text:
                                                 try:
                                                     result = ocr_engine.ocr(roi)
                                                     if result and isinstance(result, list) and result[0]:
                                                         for line in result[0]:
                                                             if isinstance(line, list) and len(line) >= 2:
                                                                 ocr_text += str(line[1][0])
                                                 except:
                                                     pass

                                        # 5. 结果校验
                                        
                                        # 5. 结果校验
                                        # 修改：不再只保留数字，允许字母和符号
                                        # 仅去除空格和换行符，因为 OCR 可能会识别出额外的空格
                                        ocr_clean = re.sub(r'\s+', '', ocr_text)
                                        code_clean = re.sub(r'\s+', '', code_data)
                                        
                                        # 长度检查
                                        is_valid_len = len(code_clean) > 0
                                        
                                        # 进行比对
                                        is_match = (ocr_clean == code_clean) and is_valid_len
                                        
                                        # 设置显示颜色和文字
                                        if is_match and not is_blurry:
                                            status_color = (0, 255, 0) # 绿色: 完美
                                            status_text = "OCR: MATCH"
                                        elif is_match and is_blurry:
                                            # 如果匹配了，即使稍微模糊也算通过，但给黄色
                                            status_color = (0, 255, 255) 
                                            status_text = f"OCR: MATCH(Blur {int(variance)})"
                                        elif is_blurry:
                                            # 不匹配且模糊
                                            status_color = (0, 165, 255) # 橙色
                                            status_text = f"OCR: BLURry ({int(variance)})"
                                        else:
                                            # 清晰但不匹配
                                            status_color = (0, 0, 255) # 红色
                                            status_text = f"OCR ERR: {ocr_clean}"

                                        if is_valid_len: # 只有当条码有内容时才显示结果
                                            # 在条码下方绘制 ROI 框和结果
                                            cv2.rectangle(frame, (x_start, roi_y), (x_end, y_end), (255, 255, 0), 1) # 青色框标示文字区域
                                            cv2.putText(frame, status_text, (x_start, y_end + 20),
                                                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, status_color, 2)
                                           
                        except Exception as e:
                            print(f"OCR Process Error: {e}")

                # 显示解码数据
                text = f"{code_type}: {code_data}"
                # 尽量显示在框上方
                text_y = final_y - 10 if final_y > 20 else final_y + 20
                cv2.putText(frame, text, (final_x, text_y),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
                
                # # 在图像上显示文字
                # text = f"{code_type}: {code_data}"
                # cv2.putText(frame, text, (obj.rect.left, obj.rect.top - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2)
                
                # 更新 GUI 文本框
                if code_data != self.last_code_data:
                    self.last_code_data = code_data
                    timestamp = time.strftime("%H:%M:%S")
                    log_msg = f"[{timestamp}] {code_type}: {code_data}\n"
                    # 这里必须用 after 在主线程更新 GUI
                    self.root.after(0, lambda m=log_msg: self.lbl_result.insert(tk.END, m))
                    self.root.after(0, lambda: self.lbl_result.see(tk.END))
                    
        except Exception as e:
            print(f"Recognition Error: {e}")

        # 2. 转换为 Tkinter 格式并显示
        try:
            # OpenCV 是 BGR，Tkinter (PIL) 需要 RGB
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img_pil = Image.fromarray(frame_rgb)
            
            # 使用固定大小，保持比例
            display_w = 640
            display_h = 480
            img_pil = img_pil.resize((display_w, display_h), Image.Resampling.LANCZOS)
            
            imgtk = ImageTk.PhotoImage(image=img_pil)
            
            # 更新 Label
            self.root.after(0, lambda: self.lbl_video.config(image=imgtk))
            self.root.after(0, lambda: setattr(self.lbl_video, 'image', imgtk)) # 防止垃圾回收
            
        except Exception as e:
            print(f"Display Error: {e}")

if __name__ == "__main__":
    root = tk.Tk()
    app = CameraHostApp(root)
    root.mainloop()
